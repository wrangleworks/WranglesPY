"""Resolve a caller's selection against one validated file snapshot."""

from copy import deepcopy
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from urllib.parse import urlsplit

from .. import ai_config, openai_responses
from .parameters import (
    BINDING_METADATA, EMBEDDING_FIELDS, RESERVED, allows_parameter_default, check_schema, embedding_parameters,
    extraction_model_schema, has_verbosity_policy, model_enums, validate_parameters,
)
from .structure import INTERFACES, validate_structure


class _Default(Enum):
    INHERIT = "inherit"


INHERIT = _Default.INHERIT
_CALLER = ContextVar("wrangles_api_caller", default="wranglespy")
ACTION = "run"
DECISIONS = "ai.decisions"
EXTRACT = "extract.ai"
EMBEDDINGS = "embeddings"
NOTES = "notes"
EXTRACTION_CONTROLS = {"strict", "store", "default_concurrency", "request_timeout_seconds", "retries",
                       "cache", "reasoning", "reasoning_effort", "text", "web_search"}
RESERVED_PARAMETERS = {
    EXTRACT: RESERVED | {"input", "messages", "prompt_cache_key", "parameters", "recipe_strict"},
    EMBEDDINGS: RESERVED | {"input", "batch_size", "precision", "parameters"},
}
SEARCH = "search.ai_mode"
TRANSLATE = "translate"
TRANSLATE_PARAMETERS = {"source_language", "target_language"}
SERVICE_ACTIONS = {("lookup.semantic", "edit"), (NOTES, "summarize")}
CONTROLS = {
    DECISIONS: {"default_concurrency", "request_timeout_seconds", "retries", "cache", "decimals"},
    SEARCH: {"default_concurrency", "include_raw_response"},
    TRANSLATE: set(),
}


@dataclass(frozen=True)
class Snapshot:
    _config: dict
    source: str
    revision: str

    @property
    def version(self):
        return self._config["version"]

    @property
    def config(self):
        """A copy for inspection or authoring a new replacement file."""
        return ai_config._copy_registry(self._config)


@dataclass
class Choice:
    provider: str
    api: str
    transport: str
    model: str | None = None
    request_model: str | None = None
    model_status: str | None = None
    api_status: str = "active"

    @property
    def status(self):
        for status in ("retired", "deprecated"):
            if status in (self.api_status, self.model_status):
                return status
        return "active"

    def matches_model(self, value):
        """Registry names are lowercase. A routed request ID keeps its provider's spelling."""
        return value is not None and (self.model == value.lower() or self.request_model == value)

    def selection(self):
        result = {"provider": self.provider, "api": self.api}
        if self.model is not None:
            result["model"] = self.model
        if self.provider != self.transport:
            result["routed_via"] = {"provider": self.transport, "api": self.api}
        return result


@dataclass
class Resolution:
    choice: Choice
    endpoint: str
    fixed_query: dict
    defaults: dict
    parameters: dict
    provenance: dict
    schemas: list
    api_config: dict
    supported_values: dict
    model_config: dict
    saved_model_replacement: str | None = None

    def warn_if_deprecated(self):
        choice = self.choice
        ai_config._warn_deprecated(choice.transport, choice.api, choice.request_model, self.api_config,
                                   self.model_config, self.saved_model_replacement)


def load_snapshot(path=None):
    path = Path(path if path is not None else ai_config.config_path()).resolve()
    config, digest = ai_config._read_config(str(path))
    packaged = path == ai_config._PACKAGED_CONFIG.resolve()
    return Snapshot(config, "packaged" if packaged else "replacement", digest)


def _current_caller():
    return _CALLER.get()


def _set_caller(caller):
    return _CALLER.set(ai_config._string(caller, "caller"))


@contextmanager
def caller_context(caller):
    """Carry the originating application's selection through a hosted Python run."""
    token = _set_caller(caller)
    try:
        yield
    finally:
        _CALLER.reset(token)


def _members(config, operation, caller, action):
    if operation not in config["operations"]:
        raise ValueError(f"No AI operation {operation!r} is configured.")
    try:
        cell = config["callers"][caller]["operations"][operation]["actions"][action]
        policy = config["operations"][operation]["actions"][action]
    except KeyError:
        raise ValueError(f"No API selection for {caller}/{operation}/{action}.") from None
    return cell, policy


def choices(config, operation, policy, action=ACTION):
    result = []
    supported = INTERFACES[operation][action]
    seen = set()
    for reference in policy["compatible_apis"]:
        transport, api = reference["provider"], reference["api"]
        if operation == TRANSLATE and "key_id" in reference:
            raise ValueError("Hosted Translate may use a customer credential and cannot declare a fixed key_id.")
        if "customer" in reference["credential_sources"]:
            if (operation, action) in SERVICE_ACTIONS:
                raise ValueError(f"{operation}/{action} requires service-managed credential_sources.")
            if "key_id" in reference:
                raise ValueError("A fixed key_id cannot identify a customer-managed credential.")
        if (transport, api) in seen:
            raise ValueError(f"Duplicate provider/API binding for {operation}: {transport}/{api}.")
        seen.add((transport, api))
        if (transport, api) not in supported:
            raise ValueError(f"Unsupported {operation} interface {transport}/{api}.")
        if api not in config["providers"].get(transport, {}).get("apis", {}):
            raise ValueError(f"Missing API interface {transport}/{api}.")
        api_status = config["providers"][transport]["apis"][api]["status"]
        if operation in (SEARCH, TRANSLATE):
            if "models" in reference:
                raise ValueError(f"{operation} does not select a model.")
            result.append(Choice(transport, api, transport, api_status=api_status))
            continue
        eligible = set(reference.get("models", ()))
        route_choices = []
        for owner, provider in config["providers"].items():
            for model in provider.get("models", {}):
                if eligible and model not in eligible:
                    continue
                entry = ai_config._model_entry(config, owner, model)
                route = entry.get("routed_via", {})
                if (route.get("provider"), route.get("api")) == (transport, api):
                    route_choices.append(Choice(owner, api, transport, model, route["request_model"], entry["status"], api_status))
                if owner == transport and api in entry.get("apis", []):
                    route_choices.append(Choice(owner, api, owner, model, model, entry["status"], api_status))
        if eligible.difference(c.model for c in route_choices):
            raise ValueError(f"Unknown model in binding for {operation}/{action}: {transport}/{api}.")
        result.extend(route_choices)
    return result


def _default(options, selection):
    matches = [choice for choice in options if choice.model == selection.get("model")
               and all(choice.selection().get(k) == value for k, value in selection.items())]
    if len(matches) != 1:
        raise ValueError("default_selection must identify one available API choice.")
    return matches[0]


def caller_choices(options, cell):
    models = cell.get("models")
    return [c for c in options if c.status != "retired" and (models is None or c.model in models)]


def _select(config, options, selection, operation, provider, model, api):
    default = _default(options, selection)
    if provider is not None:
        provider = ai_config._string(provider, "provider").strip().lower()
    if model is not None:
        model = ai_config._string(model, "model").strip()
    if provider is None and model is None and api is None:
        return default
    candidates = [c for c in options if provider is None or provider in (c.provider, c.transport)]
    if provider is not None and not candidates:
        raise ValueError(f"No AI provider {provider!r} for this operation; specify model explicitly on a configured route.")
    if api is not None:
        candidates = [c for c in candidates if c.api == api]
        if not candidates:
            raise ValueError(f"Unknown or incompatible API {api!r} for {operation}.")
        if all(c.api_status == "retired" for c in candidates):
            route = candidates[0].transport
            ai_config._require_api(config["providers"][route]["apis"], route, api)
    if model is not None:
        matches = [c for c in candidates if c.matches_model(model)]
        if matches:
            candidates = matches
        else:
            if any(ai_config._model_entry(config, owner, model) for owner in config["providers"]):
                raise ValueError(f"The selected model is incompatible with this provider/API for {operation}.")
            raise ValueError(f"Unknown model {model!r} for {operation} in the ExAPI Registry.")
    if api is None and any(c.status != "retired" for c in candidates):
        candidates = [c for c in candidates if c.status != "retired"]
    if default in candidates:
        return default
    if operation == EMBEDDINGS and model is None:
        raise ValueError(f"No default model for {provider!r} is configured for this caller; specify model explicitly.")
    if operation == EXTRACT:
        # Changing just the protocol keeps the caller's model. Changing just
        # the model keeps its preferred protocol whenever that binding exists.
        preferred = [c for c in candidates if c.api == default.api or (model is None and c.model == default.model)]
        if len(preferred) == 1:
            return preferred[0]
    if len(candidates) != 1:
        raise ValueError(f"No unique {operation} choice for this provider/API; specify model explicitly.")
    return candidates[0]


def _apply(result, values, provenance, source, prefix=""):
    for key, value in values.items():
        path = prefix + key
        if isinstance(value, dict):
            if not isinstance(result.get(key), dict):
                result[key] = {}
            _apply(result[key], value, provenance, source, path + ".")
        else:
            result[key] = deepcopy(value)
        provenance[path] = source


def _model_parameter_defaults(operation, parameters, provider):
    """Translate provider-facing scalar tuning to the adapters' named settings."""
    if operation not in (EXTRACT, EMBEDDINGS, NOTES) or not parameters:
        return {}
    values = dict(ai_config._object(parameters, "parameters"))
    if operation == EMBEDDINGS:
        return {key: values[key] for key in EMBEDDING_FIELDS[provider] if key in values}
    if operation == NOTES:
        values = {key: value for key, value in values.items() if key == "reasoning"}
    if isinstance(values.get("reasoning"), str):
        values["reasoning"] = {"effort": values["reasoning"]}
    if operation == EXTRACT and "verbosity" in values:
        values["text"] = {**values.get("text", {}), "verbosity": values.pop("verbosity")}
    return values


def _extraction_options(api, options):
    """Use the selected API's wire names before applying precedence and schema rules."""
    if api == "responses" and options:
        return openai_responses.sanitize_request_params(options)
    return options


def _check_parameter_names(parameters, location="API parameters", reserved=RESERVED):
    if reserved.intersection(key.lower() for key in parameters):
        raise ValueError(f"Reserved runtime, authentication or structural field in {location}.")


def _extraction_parameters(choice, model, settings, params, provenance, schemas, *, partial):
    """Validate the effective wire tuning, after default, saved and explicit settings are merged."""
    effort = ai_config._string(settings["reasoning"]["effort"], "reasoning.effort")
    values = {**params, "reasoning": effort}
    if choice.api == "responses":
        values["store"] = settings["store"]
    else:
        values.pop("store", None)
    values.pop("verbosity", None)
    text = settings.get("text", {})
    if choice.api == "responses":
        if "format" in text:
            raise ValueError("extract.ai controls text.format; define the structured schema with output.")
        # The Registry validates verbosity by its scalar name and other text options in their wire shape.
        text_options = {key: value for key, value in text.items() if key != "verbosity"}
        if text_options or "text" in params:
            values["text"] = text_options
    if "verbosity" not in text:
        return values
    value = text["verbosity"]
    if value is not None or provenance["text.verbosity"] != "explicit":
        ai_config._string(value, "text.verbosity")
        candidate = {**values, "verbosity": value}
        if has_verbosity_policy(choice.model, model.get("parameter_schema", {})) and all(
            allows_parameter_default(schema, candidate, partial=partial) for schema in schemas
        ):
            return candidate
    del text["verbosity"]
    del provenance["text.verbosity"]
    provenance.pop("parameters.verbosity", None)
    if not text:
        del settings["text"]
        del provenance["text"]
    return values


def _effective(config, operation, choice, cell, policy, overrides, parameters, partial, saved=None, *, allow_saved_effort=False):
    provider = config["providers"][choice.transport]
    api = provider["apis"][choice.api]
    model = ai_config._model_entry(config, choice.provider, choice.model) if choice.model else {}
    settings, provenance, schemas, validation_schemas = {}, {}, [], []
    caller_schema_index = None
    supported = model_enums(model)
    parameters = ai_config._object(parameters, "parameters")
    if operation == EXTRACT:
        overrides = dict(overrides)
        parameters = dict(parameters)
        web_search = overrides.pop("web_search", False)
        legacy_effort = parameters.pop("reasoning_effort", overrides.pop("reasoning_effort", None))
        if legacy_effort is not None and "reasoning" not in overrides and "reasoning" not in parameters:
            overrides["reasoning"] = {"effort": legacy_effort}
        # These are the extraction adapter's existing defaults for omitted settings.
        fallback = {"reasoning": {"effort": "none"}, "strict": True, "store": True,
                    "default_concurrency": 32, "request_timeout_seconds": 12, "retries": 1,
                    "cache": {"enabled": True}}
        if choice.api == "responses":
            fallback["text"] = {"verbosity": "low"}
        _apply(settings, fallback, provenance, "runtime")
    for source, layer in (("api", api), ("model", model), ("operation", policy), ("caller", cell)):
        values = layer.get("defaults", {})
        if source == "model":
            values = ai_config._merge(values, model.get("protocol_defaults", {}).get(choice.api, {}))
        if "parameters" in values and operation in (EXTRACT, EMBEDDINGS, NOTES):
            values = ai_config._merge(_model_parameter_defaults(operation, values["parameters"], choice.transport), values)
        if operation == EXTRACT:
            declared = values.get("parameters", {})
            _check_parameter_names(declared, "defaults.parameters", RESERVED_PARAMETERS[EXTRACT])
            if "reasoning_effort" in declared and "reasoning" not in values:
                values = {**values, "reasoning": {"effort": declared["reasoning_effort"]}}
            # Explicitly declared provider options are open-ended. Only legacy flat defaults use the allowlist.
            options = {key: value for key, value in declared.items() if key not in EXTRACTION_CONTROLS}
            options.update(openai_responses.request_defaults(values, protocol=choice.api))
            values = {**values, "parameters": _extraction_options(choice.api, options)}
        if choice.transport == "serpapi" and "parameters" in values:
            from ..search._ai_mode import request_parameters
            values = {**values, "parameters": request_parameters(
                ai_config._object(values["parameters"], "defaults.parameters"), keep_omissions=True)}
        _apply(settings, values, provenance, source)
        if "parameter_schema" in layer:
            schema = layer["parameter_schema"]
            schemas.append(schema)
            if operation == EXTRACT and source == "caller":
                caller_schema_index = len(validation_schemas)
            if operation == EXTRACT and source == "model":
                schema = extraction_model_schema(schema, responses=choice.api == "responses")
            validation_schemas.append(schema)
    if saved and "reasoning" in saved:
        _apply(settings, {"reasoning": saved["reasoning"]}, provenance, "saved")
    if operation == EXTRACT:
        parameters = _extraction_options(choice.api, parameters)
        # Only named tuning also belongs in the adapter's runtime settings.
        tuning = {k: v for k, v in parameters.items() if k in ("reasoning", "verbosity", "text", "store")}
    else:
        tuning = parameters
    _apply(settings, _model_parameter_defaults(operation, tuning, choice.transport), provenance, "explicit")
    _apply(settings, overrides, provenance, "explicit")
    params = ai_config._object(settings.pop("parameters", {}), "defaults.parameters")
    if choice.transport == "deepl" and params:
        raise ValueError("Translate languages are request kwargs and cannot be ExAPI Registry defaults.")
    if choice.transport == "serpapi":
        from ..search._ai_mode import request_parameters
        _apply(params, request_parameters(parameters, keep_omissions=True), provenance, "explicit", "parameters.")
        params = request_parameters(params)
        # The adapter supplies the query and engine.
        for key in ("engine", "q"):
            params.pop(key, None)
    elif (choice.transport, choice.api) in INTERFACES[DECISIONS][ACTION]:
        if parameters or params:
            raise ValueError("Decision requests accept state, questions and the selected model only.")
    else:
        if operation in (EXTRACT, EMBEDDINGS):
            # A supplied provider option replaces the entire configured value, including objects.
            params = {key: value for key, value in params.items() if key not in parameters}
        _apply(params, parameters, provenance, "explicit", "parameters.")
    if BINDING_METADATA.intersection(key.lower() for key in settings):
        raise ValueError("key_id and credential_sources belong on the provider/API binding, outside defaults.")
    _check_parameter_names(params, reserved=RESERVED_PARAMETERS.get(operation, RESERVED))
    if choice.transport == "deepl" and params.keys() - TRANSLATE_PARAMETERS:
        raise ValueError("Translate supports source_language and target_language only.")
    ai_config._validate_settings(settings, "resolved defaults")
    if operation == EXTRACT:
        if web_search and choice.api == "responses":
            openai_responses.enable_web_search(params)
        # A run may keep a saved effort outside the editor's list. Explicit efforts and edits use the full caller schema.
        if allow_saved_effort and provenance.get("reasoning.effort") == "saved" and caller_schema_index is not None:
            validation_schemas[caller_schema_index] = extraction_model_schema(validation_schemas[caller_schema_index])
        params = _extraction_parameters(choice, model, settings, params, provenance, validation_schemas, partial=partial)
    elif operation == EMBEDDINGS:
        params = embedding_parameters(choice.transport, choice.request_model, settings, params, supported)
    elif operation == NOTES and "reasoning" in settings:
        params["reasoning"] = ai_config._string(settings["reasoning"].get("effort"), "reasoning.effort")
    for schema in validation_schemas:
        validate_parameters(schema, params, partial=partial)
    if operation == EMBEDDINGS and "task" in settings:
        ai_config._string(settings["task"], "task")
    if settings.get("cache", {}).get("ttl_seconds") == 0:
        raise ValueError("cache_ttl must be a positive number of seconds.")
    if "decimals" in settings and (type(settings["decimals"]) is not int or settings["decimals"] < 0):
        raise ValueError("decimals must be a non-negative integer.")
    if "include_raw_response" in settings and type(settings["include_raw_response"]) is not bool:
        raise ValueError("include_raw_response must be true or false.")
    fixed = {**api.get("fixed_query", {}), **policy.get("fixed_query", {})}
    provenance["endpoint"] = "api"
    for key in fixed:
        provenance[f"fixed_query.{key}"] = "operation" if key in policy.get("fixed_query", {}) else "api"
    if choice.request_model:
        provenance["request_model"] = "routed_via" if choice.provider != choice.transport else "model"
    return Resolution(
        choice, api["endpoint"], fixed, settings, params, provenance, deepcopy(schemas), deepcopy(api),
        deepcopy(supported), deepcopy(model),
    )


def resolve(operation, *, caller=None, action=ACTION, provider=None, api=None,
            model=None, overrides=None, parameters=None, snapshot=None, saved=None):
    """Resolve one invocation. Provider parameters and Wrangles controls stay separate."""
    operation = DECISIONS if operation == "ai.answers" else operation
    snap = snapshot if snapshot is not None else load_snapshot()
    config = snap._config
    if caller is None:
        caller = _current_caller()
    cell, policy = _members(config, operation, caller, action)
    controls = EXTRACTION_CONTROLS if operation == EXTRACT else CONTROLS.get(operation, ())
    if set(overrides or {}).difference(controls):
        raise ValueError(f"Unsupported Wrangles override for {operation}.")
    saved = ai_config._object(saved if saved is not None else {}, "saved")
    if saved and (operation != EXTRACT or saved.keys() - {"model", "reasoning"}):
        raise ValueError("Saved extraction settings accept model and reasoning only.")
    options = choices(config, operation, policy, action)
    saved_model = ai_config._string(saved["model"], "saved.model").strip() if "model" in saved else None
    selected_model = model if model is not None else saved_model
    choice = _select(config, options, cell["default_selection"], operation, provider, selected_model, api)
    ai_config._require_api(config["providers"][choice.transport]["apis"], choice.transport, choice.api)
    if choice.model_status == "retired":
        replacement = ai_config._model_entry(config, choice.provider, choice.model).get("replacement")
        hint = f" Use {replacement}." if replacement else ""
        raise ValueError(f"Model {choice.provider}/{choice.model} is retired.{hint}")
    replacements = cell.get("saved_model_replacements", {})
    previous = next((c.model for c in options if c.model in replacements and c.matches_model(saved_model)), None)
    replacement = replacements.get(previous)
    if action == "edit" and replacement and choice.model != replacement:
        raise ValueError(f"Select {replacement} to save changes to an extraction using {previous}.")
    saved_run = action == "run" and replacement and choice.model == previous
    if not saved_run and choice not in caller_choices(options, cell):
        raise ValueError(f"Model {choice.model!r} is unavailable for {caller}/{operation}/{action}.")
    resolved = _effective(config, operation, choice, cell, policy, overrides or {}, parameters or {}, False,
                          saved, allow_saved_effort=action == "run")
    resolved.saved_model_replacement = replacement if saved_run else None
    model_source = "explicit" if model is not None else "saved" if selected_model is not None else "caller"
    if choice.model is not None:
        resolved.provenance["model"] = model_source
    resolved.provenance["selection"] = "explicit" if provider is not None or api is not None else model_source
    return resolved


def checked_endpoint(url, provider):
    try:
        parts = urlsplit(url)
        valid = parts.scheme == "https" and parts.hostname and not (parts.username or parts.password or parts.fragment)
    except (ValueError, TypeError):
        valid = False
    if not valid:
        raise ValueError(f"The {provider} endpoint must be an HTTPS URL without embedded credentials or fragments.")
    return url


def validate_config(config):
    validate_structure(config)
    for name, provider in config["providers"].items():
        for api_name, api in provider.get("apis", {}).items():
            checked_endpoint(api["endpoint"], name)
            if BINDING_METADATA.intersection(key.lower() for key in api.get("fixed_query", {})):
                raise ValueError("key_id and credential_sources cannot be fixed query parameters.")
            if name == "serpapi" and api.get("fixed_query", {}).get("engine") != api_name:
                raise ValueError("Each SerpAPI API must fix its own engine identifier.")
            if (name, api_name) == ("deepl", "translate") and (
                api["endpoint"] != "https://api.deepl.com/v2/translate" or api.get("fixed_query")
                or set(api.get("public_parameters", ())) - TRANSLATE_PARAMETERS
            ):
                raise ValueError("Wrangles-Translate owns the DeepL endpoint and supports only language parameters.")
            if (name, api_name) in INTERFACES[DECISIONS][ACTION] and (api.get("public_parameters") or api.get("fixed_query")):
                raise ValueError("The Decisions adapter has no public provider parameters or fixed query.")
            if "parameter_schema" in api:
                check_schema(api["parameter_schema"])
            if not set(api.get("public_parameters", ())).issubset(api.get("parameter_schema", {}).get("properties", {})):
                raise ValueError("public_parameters must refer to declared API properties.")
            if RESERVED.intersection(key.lower() for key in api.get("public_parameters", ())):
                raise ValueError("Reserved API parameters cannot be public.")
        for model in provider.get("models", {}).values():
            route = model.get("routed_via")
            if route and model.get("apis"):
                raise ValueError("A routed model must identify its API through routed_via.")
            if route and route["api"] not in config["providers"].get(route["provider"], {}).get("apis", {}):
                raise ValueError("routed_via must identify a configured provider API.")
            if set(model.get("apis", ())) - set(provider.get("apis", ())):
                raise ValueError("Model references an unknown direct API.")
            if "parameter_schema" in model:
                check_schema(model["parameter_schema"])
    ai_config._validate_model_policies(config)
    for operation, definition in config["operations"].items():
        if operation in INTERFACES:
            for action, policy in definition["actions"].items():
                if not choices(config, operation, policy, action):
                    raise ValueError(f"No provider choices for {operation}/{action}.")
                if BINDING_METADATA.intersection(key.lower() for key in policy.get("fixed_query", {})):
                    raise ValueError("key_id and credential_sources cannot be fixed query parameters.")
                if "parameter_schema" in policy:
                    check_schema(policy["parameter_schema"])
    for caller, settings in config["callers"].items():
        for operation, definition in settings["operations"].items():
            for action in definition["actions"]:
                cell, policy = _members(config, operation, caller, action)
                options = choices(config, operation, policy, action)
                visible = caller_choices(options, cell)
                _default(visible or options, cell["default_selection"])
                model_ids = {c.model for c in options}
                if set(cell.get("models", ())) - model_ids:
                    raise ValueError(f"Unknown caller model for {caller}/{operation}/{action}.")
                for source, target in cell.get("saved_model_replacements", {}).items():
                    if (operation != EXTRACT or not any(c.model == source and c.status == "deprecated" for c in options)
                            or not any(c.model == target and c.status == "active" for c in visible)):
                        raise ValueError(f"Invalid saved model replacement {source!r} to {target!r}.")
                for layer in (policy, cell):
                    if "parameter_schema" in layer:
                        check_schema(layer["parameter_schema"])
                if operation == DECISIONS and policy.get("fixed_query"):
                    raise ValueError("The Decisions adapter does not accept fixed query fields.")
                if operation == TRANSLATE and policy.get("fixed_query"):
                    raise ValueError("Translate does not accept fixed query fields.")
                for choice in visible:
                    resolution = _effective(config, operation, choice, cell, policy, {}, {}, True)
                    if operation not in CONTROLS:
                        continue
                    required = CONTROLS[operation]
                    if resolution.defaults.keys() - required:
                        raise ValueError(f"Unsupported runtime defaults for {operation}.")
                    if required - resolution.defaults.keys() or (operation == DECISIONS and
                            "enabled" not in resolution.defaults["cache"]):
                        raise ValueError(f"Incomplete runtime defaults for {operation}.")
                    if operation == SEARCH and resolution.fixed_query != {"engine": "google_ai_mode", "output": "md"}:
                        raise ValueError("search.ai_mode requires engine=google_ai_mode and output=md.")
