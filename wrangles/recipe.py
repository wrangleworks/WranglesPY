"""
Create and execute Wrangling recipes
"""
import yaml as _yaml
import json as _json
import logging as _logging
from typing import Union as _Union
import types as _types
import typing as _typing
import os as _os
import inspect as _inspect
import importlib.machinery as _importlib_machinery
import importlib.util as _importlib_util
import sys as _sys
import threading as _threading
import uuid as _uuid
import re as _re
import warnings as _warnings
import concurrent.futures as _futures
import contextvars as _contextvars
import time as _time
import pandas as _pandas
import requests as _requests
from . import recipe_wrangles as _recipe_wrangles
from . import connectors as _connectors
from . import data as _data
from . import auth as _auth
from .config import (
    reserved_word_replacements as _reserved_word_replacements,
    where_overwrite_output as _where_overwrite_output,
    where_not_implemented as _where_not_implemented
)
from .utils import (
    evaluate_conditional as _evaluate_conditional,
    get_nested_function as _get_nested_function,
    validate_function_args as _validate_function_args,
    add_special_parameters as _add_special_parameters,
    wildcard_expansion as _wildcard_expansion,
    wildcard_expansion_dict as _wildcard_expansion_dict,
    delayed_variable_interpretation as _delayed_variable_interpretation,
    replace_templated_values as _replace_templated_values
)
try:
    from yaml import CSafeDumper as _YAMLDumper
except ImportError:
    from yaml import SafeDumper as _YAMLDumper

_logging.getLogger().setLevel(_logging.INFO)

_CUSTOM_MODULE_USERS = {}
_CUSTOM_MODULE_USERS_LOCK = _threading.Lock()


def _retain_custom_modules(custom_modules):
    with _CUSTOM_MODULE_USERS_LOCK:
        for _, custom_module in custom_modules:
            _CUSTOM_MODULE_USERS[custom_module] = (
                _CUSTOM_MODULE_USERS.get(custom_module, 0) + 1
            )


def _release_custom_modules(custom_modules):
    with _CUSTOM_MODULE_USERS_LOCK:
        for module_name, custom_module in custom_modules:
            users = _CUSTOM_MODULE_USERS.get(custom_module, 0) - 1
            if users > 0:
                _CUSTOM_MODULE_USERS[custom_module] = users
            else:
                _CUSTOM_MODULE_USERS.pop(custom_module, None)
                if _sys.modules.get(module_name) is custom_module:
                    _sys.modules.pop(module_name, None)


class _FreshSourceFileLoader(_importlib_machinery.SourceFileLoader):
    def get_code(self, fullname):
        # Always compile the current source instead of reusing timestamp-based bytecode.
        source_path = self.get_filename(fullname)
        return self.source_to_code(
            self.get_data(source_path),
            source_path
        )


# Recipe source, logging attribution, and nesting state.
# Context variables isolate simultaneous recipe.run() calls. Each run creates
# a new dictionary so nested recipes can update their own source without
# mutating the parent run's context. The context is copied into the worker
# thread below, where recipe wrangles and any nested runs execute.
_RECIPE_RUN_CONTEXT = _contextvars.ContextVar(
    'wrangles_recipe_run_context',
    default=None
)


# Suppress pandas performance warnings
# this appears in some instances during the recipe execution when generating new columns.
# There does not appear to be low performance, despite the warning,
# but will also investigate if there is a better long term solution
_warnings.simplefilter(action='ignore', category=_pandas.errors.PerformanceWarning)


def _load_recipe(
    recipe: str,
    variables: dict = None,
    functions: _Union[_types.FunctionType, list, dict, str, _os.PathLike] = []
) -> dict:
    """
    Load yaml recipe file + replace any placeholder variables

    :param recipe: YAML recipe or name of a YAML file to be parsed
    :param variables: (Optional) dictionary of custom variables to override placeholders in the YAML file
    :param functions: (Optional) function, list of functions or a file of functions.

    :return: YAML Recipe converted to a dictionary
    """
    if variables is None:
        variables = {}

    user_variable_keys = set(variables.keys())

    if "applied_permission_group" not in variables:
        variables["applied_permission_group"] = _auth.get_applied_permission_group()

    # Accept path-like objects (e.g. pathlib.Path) by converting to str
    if isinstance(recipe, _os.PathLike):
        recipe = str(recipe)

    if isinstance(recipe, str) and "\n" not in recipe:
        _logging.info(f": Reading Recipe :: {recipe}")
    
    # Load the recipe from the various supported formats
    if not isinstance(recipe, str):
        try:
            # If user passes in a pre-parsed recipe, convert back to YAML
            recipe = _yaml.dump(recipe, sort_keys=False, Dumper=_YAMLDumper, allow_unicode=True)
        except:
            raise ValueError('Recipe passed in as an invalid type')

    # Dict to store functions stored within a model
    model_functions = {}

    # Whether recipe_string was fetched from an independently addressable
    # source (a URL, a model_id, or a file path) rather than being an inline
    # string/dict built by a wrangle at runtime (e.g. rename's inner
    # wrangles). Fetched sources have their own real, navigable line numbers
    # and should always be tracked for error line lookups - even when this
    # is a nested recipe.run() call (e.g. a model_id that itself points to
    # another recipe) - unlike synthetic inline recipes, which should defer
    # to whatever recipe text the outer call was already tracking.
    _is_external_source = False
    source_recipe_name = None

    # If the recipe to read is from "https://" or "http://"
    if 'https://' == recipe[:8] or 'http://' == recipe[:7]:
        response = _requests.get(recipe)
        if str(response.status_code)[0] != '2':
            raise ValueError(f'Error getting recipe from url: {response.url}\nReason: {response.reason}-{response.status_code}')
        recipe_string = response.text
        _is_external_source = True

    # If recipe matches xxxxxxxx-xxxx-xxxx, it's probably a model
    elif _re.match(r"^[a-z0-9]{8}-[a-z0-9]{4}-[a-z0-9]{4}$", recipe.split(':')[0].strip()):
        model_id = recipe.split(':')[0].strip()
        version_id = recipe.split(':')[1].strip() if ':' in recipe else None

        metadata = _data.model(model_id)
        source_recipe_name = metadata.get('name')
        # If model_id format is correct but no mode_id exists
        if metadata.get('message', None) == 'error':
            raise ValueError('Incorrect model_id.\nmodel_id may be wrong or does not exists')

        metadata_applied_permission_group = _auth.extract_applied_permission_group(metadata)
        if metadata_applied_permission_group is not None:
            if "applied_permission_group" not in user_variable_keys:
                variables["applied_permission_group"] = metadata_applied_permission_group

        # Using model_id in wrong function
        purpose = metadata['purpose']
        if purpose != 'recipe':
            raise ValueError(
                f'Using {purpose} model_id {model_id} in a recipe wrangle.'
            )

        if version_id == 'production':
            version_id = metadata.get('production_version_id')
            if version_id:
                _logging.info(f": 'production' version specified, using production version {version_id}")
            else:
                _logging.info(": No production version exists, defaulting to latest version")

        elif 'production_version_id' in metadata.keys() and version_id is None:
            version_id = metadata['production_version_id']
            _logging.info(f": No version specified, defaulting to production version {version_id}")
        
        if version_id == 'latest':
            version_id = None
            _logging.info(f": 'latest' version specified, using the most recent version")

        model_contents = _data.model_content(model_id, version_id)
        recipe_string = model_contents['recipe']
        _is_external_source = True
        model_functions = model_contents.get('functions', {})
        if model_functions:
            spec = _importlib_util.spec_from_loader('custom_functions', loader=None)
            module = _importlib_util.module_from_spec(spec)
            exec(model_functions, module.__dict__)

            model_functions = [
                getattr(module, method)
                for method in dir(module)
                if not method.startswith('_')
            ]
            model_functions = {
                x.__name__: x
                for x in model_functions
                if _inspect.isfunction(x)
            }
        else:
            model_functions = {}

    # If recipe is a single line, it's probably a file path
    elif "\n" in recipe:
        recipe_string = recipe

    # Otherwise it's a recipe
    else:
        # Read the recipe
        try:
            with open(recipe, "r", encoding='utf-8') as f:
                recipe_string = f.read()
            _is_external_source = True
            source_recipe_name = _os.path.basename(recipe)
        except:
            raise RuntimeError(
                f'Error reading recipe: "{recipe}". ' \
                + 'The recipe should be a YAML file using utf-8 encoding.'
            )

    # Load the custom functions from the supported formats
    # If user has passed in a single function, convert to a list
    if callable(functions): functions = [functions]

    if isinstance(functions, _os.PathLike):
        functions = str(functions)

    # If the user has specified a file of custom function, import those
    if isinstance(functions, str):
        functions_path = _os.path.abspath(functions)
        module_name = f"_wrangles_custom_{_uuid.uuid4().hex}"
        spec = _importlib_util.spec_from_file_location(
            module_name,
            functions_path,
            loader=_FreshSourceFileLoader(module_name, functions_path)
        )
        if spec is None or spec.loader is None:
            raise RuntimeError(
                f'Error reading custom functions file: "{functions}".'
            )

        custom_module = _importlib_util.module_from_spec(spec)
        _sys.modules[module_name] = custom_module
        load_context = _RECIPE_RUN_CONTEXT.get()
        custom_module_entry = (module_name, custom_module)
        if load_context is not None:
            load_context.setdefault('custom_modules', []).append(
                custom_module_entry
            )
            _retain_custom_modules([custom_module_entry])
        module_loaded = False
        try:
            spec.loader.exec_module(custom_module)
            module_loaded = True
        except FileNotFoundError as exc:
            if exc.filename and _os.path.abspath(exc.filename) == functions_path:
                raise RuntimeError(
                    f'Custom functions file not found: "{functions}".'
                ) from None
            raise
        finally:
            if not module_loaded:
                if load_context is not None:
                    load_context['custom_modules'].remove(custom_module_entry)
                    _release_custom_modules([custom_module_entry])
                elif _sys.modules.get(module_name) is custom_module:
                    _sys.modules.pop(module_name, None)
        functions = [
            getattr(custom_module, method)
            for method in dir(custom_module)
            if not method.startswith('_')
        ]
        # getting only the functions
        functions = [
            x
            for x in functions
            if _inspect.isfunction(x)
        ]

    # Convert custom functions from a list to a dict using the name as a key
    if isinstance(functions, list):
        functions = {
            custom_function.__name__: custom_function
            for custom_function in functions
        }

    # Merge user input functions and any from remote model
    functions = {**model_functions, **functions}

    # Also add environment variables to list of placeholder variables
    for env_key, env_val in _os.environ.items():
        if env_key not in variables.keys():
            variables[env_key] = env_val

    # Interpret any variables defined by a custom function
    for k, v in variables.items():
        if isinstance(v, str) and v.lower().startswith("custom."):
            func = _get_nested_function(v, None, functions)
            fn_argspec = _inspect.getfullargspec(func)
            args = {}

            # Full variables dict required
            if "variables" in fn_argspec.args:
                args["variables"] = variables

            if fn_argspec.varkw:
                # Pass all variables if function has **kwargs
                args = {**args, **variables}
            else:
                # Add any named args
                for x in fn_argspec.args:
                    if x in variables.keys():
                        args[x] = variables[x]
            
            _validate_function_args(func, args, v)

            variables[k] = func(**args)

    recipe_object = _yaml.safe_load(recipe_string)

    # Add variables to variables
    variables['recipe_variables'] = {
        key: value
        for key, value in variables.items()
        if key != 'recipe_variables'
    }

    # Keep a copy of the raw recipe string for line lookups.
    #
    # Always do this for the outermost recipe.run() call, and also for any
    # nested call whose recipe came from an independently addressable source
    # (a URL, model_id, or file path) - e.g. a model_id that itself points to
    # another recipe. That fetched recipe has its own real, navigable lines,
    # so errors inside it should be attributed there.
    #
    # For nested calls built from an inline dict/string (e.g. rename's inner
    # wrangles, or a hardcoded template a wrangle runs internally), skip the
    # update - that "recipe" is a synthetic fragment with no line numbers
    # meaningful to the user, so keep pointing at whatever recipe text the
    # outer call was already tracking.
    run_context = _RECIPE_RUN_CONTEXT.get()
    if run_context is not None and (run_context['depth'] <= 1 or _is_external_source):
        run_context['recipe_string'] = recipe_string
    if run_context is not None:
        supplied_name = variables.get('recipe_name')
        if not isinstance(supplied_name, str):
            supplied_name = None
        # Meta-wrangles forward the caller's variables unchanged. A saved child
        # keeps its own title when an anonymous fragment forwards the older label.
        changed_name = (
            'recipe_name' in user_variable_keys
            and supplied_name != run_context.get('recipe_name_variable')
        )
        if (
            source_recipe_name
            or changed_name
            or run_context['depth'] <= 1
            or _is_external_source
        ):
            run_context['recipe_name'] = source_recipe_name or supplied_name
        run_context['recipe_name_variable'] = supplied_name
        # XL supplies user_email; local runners normally supply WRANGLES_USER.
        # These labels are diagnostic attribution, never authorization claims.
        for candidate in (variables.get('WRANGLES_USER'), variables.get('user_email')):
            if isinstance(candidate, str) and candidate.strip() and candidate != 'Missing':
                run_context['wrangles_user'] = candidate
                break

    # Check if there are any templated valued to update
    recipe_object = _replace_templated_values(recipe_object, variables)

    return recipe_object, functions


def _find_item_line(item_name: str, occurrence_index: int = 1) -> int:
    """Best-effort: find the 1-based line number of the Nth occurrence of
    an item defined as "- item_name:" in the last loaded recipe string.
    Returns None if not found.
    """
    run_context = _RECIPE_RUN_CONTEXT.get()
    recipe_string = run_context.get('recipe_string') if run_context else None
    if not recipe_string:
        return None
    try:
        # Use [ \t]* rather than \s* around the dash/name/colon so a blank
        # line immediately before the match can't be swallowed into it -
        # \s* matches newlines too, which would anchor the match (and its
        # line number) to the preceding blank line instead of the real one.
        pattern = _re.compile(r"^[ \t]*-[ \t]*" + _re.escape(item_name) + r"[ \t]*:", _re.MULTILINE)
        matches = list(pattern.finditer(recipe_string))
        if not matches:
            return None
        if len(matches) == 1:
            # Only one occurrence in the recipe - use it regardless of the
            # requested index, since the index may not align with a global count
            m = matches[0]
        elif occurrence_index < 1 or occurrence_index > len(matches):
            # Requested occurrence is out of range - fall back to the last match
            m = matches[-1]
        else:
            m = matches[occurrence_index - 1]
        # line numbers are 1-based
        return recipe_string[:m.start()].count('\n') + 1
    except Exception:
        return None


def _wrap_and_raise(section: str, name: str, index: int, original_exception: Exception):
    # If this exception was already enhanced by a nested recipe.run() call
    # (e.g. an inner wrangle used by rename's `wrangles:`), propagate it as-is
    # instead of wrapping it again - otherwise the message and line number
    # would be duplicated and the real (inner) line number would be buried.
    # Tracked via an attribute (rather than sniffing the message text) since
    # intermediate code sometimes reformats the message (e.g. rename always
    # re-raises as RuntimeError) independently of whether it was already
    # enhanced.
    if getattr(original_exception, '_wrangles_error_wrapped', False):
        raise original_exception

    line = None
    try:
        # For wrangles, we may have an index
        if section.upper() == 'WRANGLE' and index is not None:
            line = _find_item_line(name, index)
        else:
            # Best-effort: find first occurrence
            line = _find_item_line(name, 1)
    except Exception:
        line = None

    # Build enhanced message but keep original exception class so tests expecting
    # original exceptions continue to work. The exception type name isn't
    # included here - Python already prefixes it automatically when the
    # exception is displayed (e.g. "KeyError: convert.case (line 10) - ...").
    orig_msg = f"{original_exception}"
    header = name or ""
    if line is not None:
        header += f" (line {line})"

    enhanced = " - ".join([p for p in [header, orig_msg] if p])

    # Re-raise same exception type with enhanced message
    wrapped_exception = original_exception.__class__(enhanced)
    wrapped_exception._wrangles_error_wrapped = True
    raise wrapped_exception.with_traceback(original_exception.__traceback__) from None


def _run_actions(
    recipe: _Union[dict, list],
    functions: dict = None,
    variables: dict = None,
    error: Exception = None
) -> None:
    """
    Run any actions defined in the recipe

    :param recipe: Run section of the recipe
    :param functions: (Optional) A dictionary of named custom functions passed in by the user
    :param variables: (Optional) A dictionary of variables to pass to the recipe
    :param error: (Optional) If the action is triggered by an exception, this contains the error object
    """
    if functions is None:
        functions = {}
    if variables is None:
        variables = {}
    # Ensure recipe object is a list
    if not isinstance(recipe, list):
        recipe = [recipe]

    for action in recipe:
        if not isinstance(action, dict):
            if isinstance(action, str):
                # Add empty params
                action = {action: {}}
            else:
                raise ValueError('The run section of the recipe is not correctly structured')

        for action_type, params in action.items():
            try:
                # If the action is conditional, check if it should be run
                if (
                    "if" in params and
                    not _evaluate_conditional(params["if"], variables)
                ):
                    continue
                
                common_params = {}
                # Add to common_params dict and remove from params
                for key in ['if']:
                    if key in params.keys():
                        common_params[key] = params.pop(key)

                func = _get_nested_function(action_type, _connectors, functions, 'run')
                if action_type == "matrix":
                    params['variables'] = {**variables, **params['variables']} if 'variables' in params else variables

                args = _add_special_parameters(params, func, functions, variables, error, common_params)

                _validate_function_args(func, args, action_type)

                # Execute the function
                func(**args)
            except Exception as e:
                # Wrap with enhanced error information
                _wrap_and_raise('ACTION', action_type, None, e)

def _read_data(
    recipe: _Union[dict, list],
    functions: dict = None,
    variables: dict = None,
    input_dataframe: _pandas.DataFrame = None,
    _composite_source: bool = False
) -> _pandas.DataFrame:
    """
    Import data from requested datasources as defined by the recipe

    :param recipe: Read section of a recipe
    :param functions: (Optional) A dictionary of named custom functions passed in by the user
    :return: Dataframe of imported data
    """
    if functions is None:
        functions = {}
    if variables is None:
        variables = {}
    # Ensure recipe is a list
    if not isinstance(recipe, list):
        recipe = [recipe]
    
    results = []
    # A list of reads is also combined by the recipe runner.
    _composite_source = _composite_source or len(recipe) > 1
    for read in recipe:
        if not isinstance(read, dict):
            if isinstance(read, str):
                # Add empty params
                read = {read: {}}
            else:
                raise ValueError('The read section of the recipe is not correctly structured')
            
        for read_type, read_params in read.items():
            try:
                # If the action is conditional, check if it should be run
                if (
                    "if" in read_params and
                    not _evaluate_conditional(read_params["if"], variables)
                ):
                    return None

                # Divide parameters into general and specific to that type of read
                params_general = ['columns', 'not_columns', 'where', 'where_params', 'order_by', 'if']
                params_specific = {
                    key: read_params[key]
                    for key in read_params
                    if key not in params_general
                }
                params_general = {
                    key: read_params[key]
                    for key in params_general
                    if key in read_params
                }

                # Reference the recipe execution input dataframe
                if read_type == "input":
                    df = input_dataframe
                    if _composite_source and (df is None or df.empty):
                        raise ValueError(
                            "Selected input data is missing or empty in a composed read. "
                            "Supply data rows for every declared input source."
                        )
                elif read_type in ('grid.selected_data', 'excel.selected_data'):
                    func = _get_nested_function(read_type, _connectors, functions, 'read')
                    df = func(input_dataframe, **params_specific)
                # Allow blended imports
                elif read_type in ['join', 'concatenate', 'union']:
                    dfs = []
                    # Recursively call sub-reads
                    for source in params_specific['sources']:
                        result = _read_data(
                            source, functions, variables, input_dataframe,
                            _composite_source=True
                        )
                        if result is None:
                            # Skip if None returned
                            # e.g. in the case of a false if condition
                            continue

                        if isinstance(result, list):
                            dfs.extend(result)
                        else:
                            dfs.append(result)

                    params_specific.pop('sources')

                    if read_type == 'join':
                        df = _pandas.merge(dfs[0], dfs[1], **params_specific)
                    elif read_type == 'union':
                        df = _pandas.concat(dfs, **params_specific)
                    elif read_type == 'concatenate':
                        params_specific['axis'] = 1
                        df = _pandas.concat(dfs, **params_specific)
                    df = df.reset_index(drop=True)
                else:
                    # Get the requested function from the connectors module or user defined functions
                    func = _get_nested_function(read_type, _connectors, functions, 'read')

                    args = _add_special_parameters(
                        params_specific,
                        func,
                        functions,
                        variables,
                        common_params=params_general
                    )

                    _validate_function_args(func, args, read_type)

                    # Execute the function
                    df = func(**args)

                if isinstance(df, _pandas.DataFrame):
                    # Response is a single dataframe, filter appropriately
                    filtered = _filter_dataframe(df, **params_general)
                    if (
                        filtered.empty and
                        (read_type in ('grid.selected_data', 'excel.selected_data') or
                         (read_type == 'input' and _composite_source))
                    ):
                        raise ValueError(
                            "Selected input data is empty after filtering. "
                            "Supply data rows for every declared input source."
                        )
                    results.append(filtered)
                elif isinstance(df, list) and all([isinstance(x, _pandas.DataFrame) for x in df]):
                    # Response is a list of dataframes, filter each appropriately
                    results.extend([_filter_dataframe(x, **params_general) for x in df])
                else:
                    raise RuntimeError(f"Function {read_type} did not return a dataframe")

            except Exception as e:
                # Wrap with enhanced error information
                _wrap_and_raise('READ', read_type, None, e)
    if len(results) == 1:
        return results[0]
    else:
        return results

_NAMED_AI_WRANGLES = {"ai.choose", "ai.score", "ai.true_false", "ai.decisions", "ai.answers"}


def _declared_output_columns(wrangle: str, params: dict):
    """Return declared destinations, including named AI answer columns.

    None means the wrangle does not declare outputs. Keep ordinary wrangles'
    existing output interpretation while sharing AI discovery with concurrent.
    """
    if wrangle in _NAMED_AI_WRANGLES:
        kind = wrangle.split(".", 1)[1]
        return _recipe_wrangles.ai._output_columns(
            params.get("questions"), kind=None if kind in {"decisions", "answers"} else kind,
        )
    if "output" not in params:
        return None
    output = params["output"]
    if isinstance(output, list):
        return [name for column in output
                for name in (column.values() if isinstance(column, dict) else [column])]
    if isinstance(output, dict):
        return list(output.keys())
    return [output]


def _execute_wrangles(
    df: _pandas.DataFrame,
    wrangles_list: list,
    functions: dict = None,
    variables: dict = None
) -> _pandas.DataFrame:
    """
    Execute a list of Wrangles on a dataframe

    :param df: Dateframe that the Wrangles will be run against
    :param wrangles_list: List of Wrangles + their definitions to be executed
    :param functions: (Optional) A dictionary of named custom functions passed in by the user
    :param variables: (Optional) A dictionary of variables to pass to the recipe
    :return: Pandas Dataframe of the Wrangled data
    """
    # remove empty-named columns before executing wrangles - these can cause issues with some wrangles and are unlikely to be intentional
    if any(col == "" for col in df.columns):
        df = df.loc[:, df.columns != ""]

    if variables is None:
        variables = {}
    if functions is None:
        functions = {}

    # Ensure wrangles are defined as a list
    if not isinstance(wrangles_list, list):
        wrangles_list = [wrangles_list]

    for i, step in enumerate(wrangles_list, 1):  # Start from 1 for user-friendly numbering  
        # Ensure step is a dictionary
        if not isinstance(step, dict):
            if isinstance(step, str):
                # Default to be empty parameters
                step = {step: {}}
            else:
                raise ValueError('The wrangles section of the recipe is not correctly structured')

        for wrangle, params in step.items():
            try:
                if params is None: params = {}
                # Replace any conflicting reserved words with a safe alternative
                wrangle = _reserved_word_replacements.get(wrangle, wrangle)

                original_params = params.copy()
                original_columns = set(df.columns)

                # Used to store parameters common to all wrangles - e.g where
                common_params = {}

                # If the action is conditional, check if it should be run
                # before column validation or wildcard expansion so that
                # wrangles can be skipped when their input columns don't exist
                if (
                    "if" in params and
                    not _evaluate_conditional(
                        params["if"],
                        {
                            **variables,
                            **{
                                "row_count": len(df),
                                "column_count": len(df.columns),
                                "columns": df.columns.tolist(),
                                "df": df
                            }
                        }
                    )
                ):
                    _logging.info(f": Wrangling :: {wrangle} skipped due to not passing the if statement.")
                    continue

                # Python commands defer interpolation, but input must resolve
                # before column validation and wildcard expansion.
                if wrangle == 'python' and 'input' in params:
                    params['input'] = _replace_templated_values(
                        params['input'],
                        _delayed_variable_interpretation(df, variables)
                    )

                # Blacklist of Wrangles not to allow wildcards for
                original_input = params.get('input') # Save for later reference
                if (
                    'input' in params and 
                    wrangle not in [
                        'ai.agent',
                        'ai.skill',
                        'math',
                        'maths',
                        'merge.key_value_pairs',
                        'split.text',
                        'split.list',
                        'structure.split_text',
                        'structure.split_list',
                        'select.element',
                        'rename'
                    ]
                ):
                    # Expand out any wildcards or regex in column names
                    params['input'] = _wildcard_expansion(
                        all_columns=df.columns.tolist(),
                        selected_columns=params['input']
                    )

                # Filter dataframe if a where clause is present
                if 'where' in params.keys():
                    if wrangle in _where_not_implemented:
                        raise NotImplementedError(f"where parameter is not implemented for {wrangle}")

                    # Save original so we can merge back later
                    df_original = df.copy()
                    
                    # Save original index, filter data, then restore index
                    df = _filter_dataframe(
                        df,
                        where = params.get('where'),
                        where_params= params.get('where_params', None),
                        preserve_index=True
                    )

                    # If where filters out all rows, skip actually executing the
                    # wrangle (some wrangles error when given no rows), but if it
                    # explicitly declares output columns, still add them (empty)
                    # so the dataframe structure stays consistent with runs where
                    # at least one row matches - otherwise batching with where can
                    # produce inconsistent columns between batches
                    if len(df) == 0:
                        output_columns = _declared_output_columns(wrangle, params)
                        if output_columns is not None:
                            for col in output_columns:
                                # Wildcard outputs (e.g. 'Col*') are expanded into
                                # concrete column names based on the actual data,
                                # which can't be determined with no rows to work
                                # with - skip adding those, only add named columns
                                if wrangle not in _NAMED_AI_WRANGLES and '*' in str(col):
                                    continue
                                if col not in df_original.columns:
                                    df_original[col] = ''

                        df = df_original
                        continue

                # Add to common_params dict and remove from params
                for key in ['where', 'where_params', 'if']:
                    if key in params.keys():
                        common_params[key] = params.pop(key)

                _logging.debug(f": Wrangling :: {wrangle} :: Starting")
                _wrangle_start_time = _time.perf_counter()

                if wrangle.split('.')[0] == 'pandas':
                    # Execute a pandas method
                    # TODO: disallow any hidden methods
                    # TODO: remove parameters, allow selecting in/out columns
                    try:
                        df[params['output']] = getattr(df[params['input']], wrangle.split('.')[1])(**params.get('parameters', {}))
                    except:
                        df = getattr(df, wrangle.split('.')[1])(**params.get('parameters', {}))

                elif wrangle.split('.')[0] == 'custom':
                    # For backwards compatibility 
                    # if user provided a single input and it is unchanged by the wildcard expansion,
                    # restore it to be a scalar rather than a list
                    if (
                        not isinstance(original_input, list) and
                        isinstance(params.get('input'), list) and
                        len(params.get('input', [])) == 1 and 
                        params['input'][0] == original_input
                    ):

                        params['input'] = original_input

                    # Get the requested function from the user defined functions
                    func = _get_nested_function(wrangle, None, functions)

                    # Get user's function arguments
                    fn_argspec = _inspect.getfullargspec(func)

                    # If function's arguments contain df, pass them the whole dataframe
                    if 'df' in fn_argspec.args:
                        args = _add_special_parameters(
                            params,
                            func,
                            functions,
                            variables,
                            common_params=common_params
                        )
                        # Validate with a placeholder for df
                        _validate_function_args(func, {"df": None, **args}, wrangle)

                        df = func(df=df, **args)

                        if not isinstance(df, _pandas.DataFrame):
                            raise RuntimeError(f"Function {wrangle} did not return a dataframe")

                    # Otherwise, do a row-wise apply
                    else:
                        # Use a temp copy of dataframe as not to affect original
                        df_temp = df

                        if 'output' not in params:
                            raise ValueError(f'Must set 1 or more output columns')

                        # If user specifies an input, reduce dataframe down as required
                        if 'input' in params:
                            df_temp = df_temp[
                                _wildcard_expansion(
                                    all_columns=df.columns.tolist(),
                                    selected_columns=params['input']
                                )
                            ]

                        # If the user hasn't explicitly requested input or output
                        # then remove them so they will not be included in kwargs
                        params_temp = params.copy()
                        for special_parameter in ['input', 'output']:
                            if special_parameter in params_temp and special_parameter not in fn_argspec.args:
                                params_temp.pop(special_parameter)

                        # If the user's custom function does not have kwargs available
                        # then we need to remove any unmatched function arguments
                        # from the parameters or the columns
                        if not fn_argspec.varkw:
                            params_temp2 = params_temp.copy()
                            for param in params_temp2.keys():
                                if param not in fn_argspec.args:
                                    params_temp.pop(param)

                            cols = df_temp.columns.to_list()
                            cols_renamed = [col.replace(' ', '_') for col in cols]

                            # Create a dictionary of columns with spaces and their replacement
                            # with an underscore. Used in df_temp.rename
                            colDict = {
                                col: col.replace(' ', '_') for col in cols
                                if (' ' in col and col.replace(' ', '_') in fn_argspec.args)
                            }

                            df_temp = df_temp.rename(columns=colDict)
                            cols_renamed = [col for col in cols_renamed if col in fn_argspec.args]

                            # If the user explicitly mapped column(s) via input, but none
                            # of them match a parameter name by exact name equality, fall
                            # back to binding them positionally to the function's
                            # remaining unfilled parameters, in the function's declared
                            # order. Without this, input's value is silently dropped and
                            # the function is called with that parameter missing entirely.
                            # Only applies when input is explicit: without it, the full
                            # dataframe is in play and there's no user intent to bind it
                            # to the function's arguments.
                            if not cols_renamed and 'input' in params:
                                remaining_args = [
                                    arg for arg in fn_argspec.args
                                    if arg not in params_temp
                                ]
                                input_cols = df_temp.columns.tolist()
                                if input_cols and len(input_cols) <= len(remaining_args):
                                    positional_map = dict(zip(remaining_args, input_cols))
                                    df_temp = df_temp.rename(
                                        columns={col: arg for arg, col in positional_map.items()}
                                    )
                                    cols_renamed = list(positional_map.keys())
                                elif input_cols and remaining_args and len(input_cols) > len(remaining_args):
                                    # Only ambiguous - and worth a clear error - when the
                                    # function still needs values and there are too many
                                    # candidate columns to know which ones to use. If the
                                    # function needs nothing further (remaining_args is
                                    # empty), extra columns are simply irrelevant to it.
                                    raise ValueError(
                                        f"{wrangle} accepts at most {len(remaining_args)} "
                                        f"unfilled parameter(s) ({', '.join(remaining_args)}) "
                                        f"but {len(input_cols)} column(s) were provided: "
                                        f"{', '.join(input_cols)}"
                                    )

                            # Ensure we don't remove all columns
                            # if user hasn't specified any
                            if cols_renamed:
                                df_temp = df_temp[cols_renamed]

                        # If user specifies multiple outputs, expand any list output
                        # across the columns else return as a single column
                        if isinstance(params['output'], list) and len(params['output']) > 1:
                            result_type = 'expand'
                        else:
                            result_type = 'reduce'

                        # If the custom functions has kwargs or a parameter
                        # matching a column name, execute including those
                        if fn_argspec.varkw or cols_renamed:
                            df[params['output']] = df_temp.apply(
                                lambda x: func(**{**x, **params_temp}),
                                axis=1,
                                result_type=result_type
                            )
                        else:
                            df[params['output']] = df_temp.apply(
                                lambda _: func(**params_temp),
                                axis=1,
                                result_type=result_type
                            )

                else:
                    # Get the requested function from the recipe_wrangles module
                    func = _get_nested_function(wrangle, _recipe_wrangles, None)

                    # Add any special params if requested by the function
                    params = _add_special_parameters(
                        params,
                        func,
                        functions,
                        variables,
                        common_params=common_params
                    )
                    # Validate with a placeholder for df
                    _validate_function_args(func, {"df": None, **params}, wrangle)

                    # Add functions for rename due to special syntax
                    if wrangle == "rename" and "functions" not in params:
                        params["functions"] = functions

                    if wrangle in ["python", "log"]:
                        params['variables'] = variables

                    if wrangle == "matrix":
                        params['variables'] = {**variables, **params['variables']} if 'variables' in params else variables

                    # Execute the function
                    df = func(df=df, **params)

                # If the user specified a where, we need to merge this back to the original dataframe
                # Certain wrangles (e.g. transpose, select.group_by) manipulate the structure of the 
                # dataframe and do not make sense to merge back to the original
                if 'where' in original_params and wrangle not in _where_overwrite_output:

                    # Wrangle explictly defined the output
                    output_columns = _declared_output_columns(wrangle, params)
                    if output_columns is not None:
                        # Expand the columns if using any wildcards
                        if wrangle not in _NAMED_AI_WRANGLES:
                            output_columns = _wildcard_expansion(df.columns, output_columns)

                        df = df[output_columns]

                    # Wrangle appears to have overwritten the input column(s)
                    elif list(df.columns) == list(df_original.columns) and 'input' in list(params.keys()):
                        # Ensure input is a list if not already
                        if not isinstance(params['input'], list):
                            params['input'] = [params['input']]

                        df = df[params['input']]

                    # Wrangle added columns
                    elif len([col for col in list(df.columns) if col not in list(df_original.columns)]) > 0:
                        df = df[[
                            col
                            for col in list(df.columns)
                            if col not in list(df_original.columns)
                        ]]

                    else:
                        # Not clear what changed - overwrite everything
                        pass
                    
                    # Merge back to original dataframe
                    df = _pandas.merge(
                        df_original,
                        df,
                        left_index=True,
                        right_index=True,
                        how='left',
                        suffixes=('_x',None)
                    )

                    # Combine any duplicated columns and drop the _x columns
                    for col in df.columns:
                        if str(col).endswith('_x'):
                            df[col[:-2]] = df[col[:-2]].combine_first(df[col])

                    df = df.drop([col for col in df.columns if str(col).endswith('_x')], axis=1)

                    # Ensure the column order follows the original dataframe
                    df = df[
                        [x for x in df_original.columns if x in df.columns]
                        +
                        [x for x in df.columns if x not in df_original.columns]
                    ]

                with _pandas.option_context('future.no_silent_downcasting', True):
                    # Clean up NaN's
                    df = df.fillna('')
                    # Run a second pass of df.fillna() in order to fill NaT's (not picked up before) with zeros
                    # Could also use _pandas.api.types.is_datetime64_any_dtype(df) as a check
                    df = df.fillna('0')
                    if wrangle != 'log':  
                        # Determine what columns were actually produced for logging  
                        if wrangle in _NAMED_AI_WRANGLES:
                            output_columns = _declared_output_columns(wrangle, params)
                        elif 'output' in params:
                            if isinstance(params['output'], list):  
                                # Handle mixed list types (strings and dicts)  
                                output_columns = []  
                                for item in params['output']:  
                                    if isinstance(item, dict):  
                                        # Extract just the column names from dicts  
                                        output_columns.extend(list(item.keys()))  
                                    elif isinstance(item, str):  
                                        # Handle wildcard expansion for single-item lists  
                                        if '*' in item and len(params['output']) == 1:  
                                            try:  
                                                expanded = _wildcard_expansion(df.columns, [item])  
                                                output_columns.extend(expanded)  
                                            except KeyError:  
                                                # Handle case where wildcard matches no columns  
                                                output_columns.append(f"No matches for {item}")  
                                        else:  
                                            output_columns.append(item)  
                                    else:  
                                        output_columns.append(item)  
                            elif isinstance(params['output'], dict):  
                                # Direct dict format  
                                output_columns = list(params['output'].keys())  
                            elif isinstance(params['output'], str):  
                                if '*' in params['output']:  
                                    # Expand wildcard to actual columns  
                                    try:  
                                        output_columns = _wildcard_expansion(df.columns, [params['output']])  
                                    except KeyError:  
                                        # Handle case where wildcard matches no columns  
                                        output_columns = [f"No matches for {params['output']}"]  
                                else:  
                                    output_columns = [params['output']]  
                            else:  
                                output_columns = [params['output']]  
                        else:  
                            # Dynamic output - find new columns  
                            new_columns = set(df.columns) - original_columns  
                            if new_columns:  
                                output_columns = list(new_columns)  
                            else:  
                                output_columns = original_columns  
                        
                        # Convert all items to strings for display  
                        input_display = params.get('input', 'None')  
                        if isinstance(input_display, list):  
                            input_display = ', '.join(str(x) for x in input_display)  
                            
                        output_display = ', '.join(str(col) for col in output_columns)
                        _wrangle_elapsed = _time.perf_counter() - _wrangle_start_time
                        _logging.info(f": Wrangling :: {wrangle} :: {input_display} >> {output_display} :: {_wrangle_elapsed:.3f}s Completed")

            except Exception as e:
                # Wrap with enhanced error information and include wrangle index
                _wrap_and_raise('WRANGLE', wrangle, i, e)

    return df


def _filter_dataframe(
    df: _pandas.DataFrame,
    columns: list = None,
    not_columns: list = None,
    where: str = None,
    where_params: _Union[list, dict] = None,
    order_by: str = None,
    preserve_index: bool = False,
    **_
) -> _pandas.DataFrame:
    """
    Filter a DataFrame

    :param df: Input DataFrame
    :param columns: List of columns to include
    :param not_columns: List of columns to exclude
    :param where: SQL where criteria to filter based on
    :param where_params: List of parameters to pass to execute method. \
        The syntax used to pass parameters is database driver dependent.
    :param order_by: SQL order by criteria to sort based on
    :param preserve_index: Whether the maintain the index after filtering or reset to the default order
    """

    if where or order_by:
        sql = (
            f"""
            SELECT *
            FROM df
            {("WHERE " + where if where else "")}
            {("ORDER BY " + order_by if order_by else "")}
            ;
            """
        )
        # Use SQL to get the indexes of filtered rows and
        # only pass those through the dataframe
        df = df.loc[
            _recipe_wrangles.sql(
                df,
                sql,
                where_params,
                preserve_index=True,
                preserve_data_types=False
            ).index.to_list()
        ]
        if not preserve_index:
            df = df.reset_index(drop=True)

    # Reduce to user chosen columns
    if columns:
        columns = _wildcard_expansion(df.columns.tolist(), columns)
        df = df[columns]

    # Remove any columns specified by the user. Missing names are ignored so
    # not_columns behaves like a no-op for absent fields instead of raising.
    if not_columns:
        if isinstance(not_columns, (str, int)):
            not_columns = [not_columns]
        else:
            not_columns = list(not_columns)

        valid_not_columns = []
        for column in not_columns:
            if column is None:
                continue

            # Negative selectors are valid even when they don't match any current
            # columns, because they are meant to remove matching columns if present.
            if isinstance(column, str) and column.startswith('-'):
                valid_not_columns.append(column)
                continue

            try:
                _wildcard_expansion(df.columns.tolist(), [column])
            except KeyError:
                continue

            valid_not_columns.append(column)

        if valid_not_columns:
            not_columns = _wildcard_expansion(df.columns.tolist(), valid_not_columns)
            # List comprehension is used below to preserve order of columns
            remaining_columns = [column for column in list(df.columns) if column not in not_columns]
            df = df[remaining_columns]

    return df


def _write_data(
    df: _pandas.DataFrame,
    recipe: dict,
    functions: dict = None,
    variables: dict = None
) -> _pandas.DataFrame:
    """
    Export data to the requested targets as defined by the recipe

    :param df: Dataframe to be exported
    :param recipe: write section of a recipe
    :param functions: (Optional) A dictionary of named custom functions passed in by the user
    :param variables: (Optional) A dictionary of variables passed to the recipe
    :return: Dataframe, a subset if the 'dataframe' write type is set with specific columns
    """
    if variables is None:
        variables = {}
    if functions is None:
        functions = {}
    # Initialize returned df as df to start
    df_return = df

    # Ensure writes are defined as a list
    if not isinstance(recipe, list):
        recipe = [recipe]

    # Loop through all exports, get type and execute appropriate export
    for export in recipe:
        if not isinstance(export, dict):
            if isinstance(export, str):
                # Add empty params
                export = {export: {}}
            else:
                raise ValueError('The write section of the recipe is not correctly structured')

        for export_type, params in export.items():
            try:
                # Filter the dataframe as requested before passing
                # to the desired write function
                df_temp = _filter_dataframe(df, **params)

                # If the action is conditional, check if it should be run
                if (
                    "if" in params and
                    not _evaluate_conditional(
                        params["if"],
                        {
                            **variables,
                            **{
                                "row_count": len(df_temp),
                                "column_count": len(df_temp.columns),
                                "columns": df_temp.columns.tolist(),
                                "df": df_temp
                            }
                        }
                    )
                ):
                    continue

                # Separate any parameters that are commmon to all write functions
                common_params = {}
                for key in ['columns', 'not_columns', 'where', 'where_params', 'order_by', 'if']:
                    if key in params:
                        common_params[key] = params.pop(key)

                if export_type == 'dataframe':
                    # Define the dataframe that is returned
                    df_return = df_temp
                else:
                    # Get the appropriate function to use
                    func = _get_nested_function(export_type, _connectors, functions, 'write')
                    if export_type == "matrix":
                        params['variables'] = {**variables, **params['variables']} if 'variables' in params else variables

                    args = _add_special_parameters(
                        params,
                        func,
                        functions,
                        variables,
                        common_params=common_params
                    )

                    # Validate with a placeholder for df
                    _validate_function_args(func, {"df": None, **args}, export_type)

                    # Execute the function
                    func(df_temp, **args)
            except Exception as e:
                # Wrap with enhanced error information
                _wrap_and_raise('WRITE', export_type, None, e)
    return df_return


def _run_thread(
    recipe: str,
    variables: dict = None,
    dataframe: _pandas.DataFrame = None,
    functions: _Union[_types.FunctionType, list, dict, str] = None
) -> _pandas.DataFrame:
    """
    Execute a Wrangles Recipe. Recipes are written in YAML and allow 
    a set of steps to be run in an automated sequence.
    Read, wrangle, then write your data.

    >>> wrangles.recipe.run('recipe.wrgl.yml')
    
    :param recipe: YAML recipe or path to a YAML file containing the recipe
    :param variables: (Optional) A dictionary of custom variables to \
        override placeholders in the recipe. Variables can be indicated \
        as ${MY_VARIABLE}. Variables can also be overwritten by Environment Variables.
    :param dataframe: (Optional) Pass in a pandas dataframe, instead of defining \
        a read section within the YAML
    :param functions: (Optional) A function, list of functions or file path \
        that can be called as part of the recipe. Functions can be referenced \
        as custom.function_name

    :return: The result dataframe. The dataframe can be defined using \
        write: - dataframe in the recipe.
    """
    if variables is None:
        variables = {}
    
    # Parse recipe and custom functions from the various
    # supported sources such as files, url, model id
    # Run any actions required before the main recipe runs
    if 'on_start' in recipe.get('run', {}).keys():
        _run_actions(recipe['run']['on_start'], functions, variables)

    # Get requested data
    if 'read' in recipe.keys():
        # Execute requested data imports
        df = _read_data(recipe['read'], functions, variables, dataframe)

        # If no data is returned, initialize an empty dataframe
        if df is None:
            df = _pandas.DataFrame()

        # If multiple dataframes are returned, union them
        if isinstance(df, list) and all([isinstance(x, _pandas.DataFrame) for x in df]):
            df = _pandas.concat(df, ignore_index=True)

        if not isinstance(df, _pandas.DataFrame):
            raise RuntimeError("Read did not return a valid dataframe")

    elif dataframe is not None:
        # User has passed in a pre-created dataframe
        df = dataframe
    else:
        # User hasn't provided anything - initialize empty dataframe
        df = _pandas.DataFrame()

    # Execute any Wrangles required (allow single or plural)
    if 'wrangles' in recipe.keys():
        df = _execute_wrangles(df, recipe['wrangles'], functions, variables)
    elif 'wrangle' in recipe.keys():
        df = _execute_wrangles(df, recipe['wrangle'], functions, variables)

    # Execute requested data exports
    if 'write' in recipe.keys():
        df = _write_data(df, recipe['write'], functions, variables)

    # Run any actions required after the main recipe finishes
    if 'on_success' in recipe.get('run', {}).keys():
        _run_actions(recipe['run']['on_success'], functions, variables)

    return df


def run(
    recipe: str,
    variables: dict = None,
    dataframe: _pandas.DataFrame = None,
    functions: _Union[_types.FunctionType, list, dict, str, _os.PathLike] = [],
    timeout: float = None
) -> _pandas.DataFrame:
    """
    Execute a Wrangles Recipe. Recipes are written in YAML and allow 
    a set of steps to be run in an automated sequence.
    Read, wrangle, then write your data.

    >>> wrangles.recipe.run('recipe.wrgl.yml')
    
    :param recipe: YAML recipe or path to a YAML file containing the recipe
    :param variables: (Optional) A dictionary of custom variables to override placeholders in the recipe. Variables can be indicated as ${MY_VARIABLE}. Variables can also be overwritten by Environment Variables.
    :param dataframe: (Optional) Pass in a pandas dataframe, instead of defining a read section within the YAML
    :param functions: (Optional) A function or list of functions that can be called as part of the recipe. Functions can be referenced as custom.function_name
    :param timeout: (Optional) Set a timeout for the recipe in seconds. If not provided, the time is unlimited.

    :return: The result dataframe. The dataframe can be defined using \
        write: - dataframe in the recipe.
    """
    if variables is None:
        variables = {}
    variables = variables.copy()

    parent_context = _RECIPE_RUN_CONTEXT.get()
    run_context = {
        'depth': (parent_context.get('depth', 0) if parent_context else 0) + 1,
        'recipe_string': parent_context.get('recipe_string') if parent_context else None,
        'recipe_name': parent_context.get('recipe_name') if parent_context else None,
        'recipe_name_variable': parent_context.get('recipe_name_variable') if parent_context else None,
        'wrangles_user': parent_context.get('wrangles_user') if parent_context else None,
        'custom_modules': [],
    }
    if parent_context is not None:
        inherited_custom_modules = list(
            parent_context.get('custom_modules', [])
        )
        run_context['custom_modules'] = inherited_custom_modules
        _retain_custom_modules(inherited_custom_modules)

    context_token = _RECIPE_RUN_CONTEXT.set(run_context)
    future = None

    def cleanup_custom_modules():
        _release_custom_modules(reversed(run_context['custom_modules']))

    try:
        # Parse recipe
        recipe, functions = _load_recipe(
            recipe,
            variables,
            functions or {}
        )

        with _futures.ThreadPoolExecutor(max_workers=1) as executor:
            try:
                worker_context = _contextvars.copy_context()
                future = executor.submit(
                    worker_context.run,
                    _run_thread,
                    recipe,
                    variables,
                    dataframe,
                    functions
                )
                return future.result(timeout)

            except _futures.TimeoutError as e:
                try:
                    executor._threads.clear()
                    # Run any actions requested if the recipe fails
                    if 'on_failure' in recipe.get('run', {}).keys():
                        _run_actions(recipe['run']['on_failure'], functions, variables, e)
                except:
                    pass
                raise TimeoutError(f"Recipe timed out. Limit: {timeout}s")

            except Exception as e:
                try:
                    # Run any actions requested if the recipe fails
                    if 'on_failure' in recipe.get('run', {}).keys():
                        _run_actions(recipe['run']['on_failure'], functions, variables, e)
                except:
                    pass
                raise
    finally:
        if future is not None and not future.done():
            future.add_done_callback(lambda _: cleanup_custom_modules())
        else:
            cleanup_custom_modules()
        _RECIPE_RUN_CONTEXT.reset(context_token)
