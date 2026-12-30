"""
Utility connector that allows running
other write connectors concurrently.
"""
import pandas as _pd
import wrangles as _wrangles
import concurrent.futures as _futures
import contextvars as _contextvars
import multiprocessing as _multiprocessing
import types as _types
from typing import Union as _Union

from ..api_config.resolver import _current_caller, _set_caller


_schema = {}


def _create_executor(max_workers, use_multiprocessing):
    # Each pool belongs to one recipe or connector invocation. Its workers
    # receive the originating caller before they start any nested work.
    worker_options = {
        "max_workers": max_workers,
        "initializer": _set_caller,
        "initargs": (_current_caller(),),
    }
    if not use_multiprocessing:
        return _futures.ThreadPoolExecutor(**worker_options)

    methods = _multiprocessing.get_all_start_methods()
    method = _multiprocessing.get_start_method(allow_none=True) or methods[0]
    # A threaded recipe host can hold locks across a direct fork. Select a safe
    # context for this pool without changing the application's start method.
    if method == "fork":
        method = "forkserver" if "forkserver" in methods else "spawn"
    return _futures.ProcessPoolExecutor(
        mp_context=_multiprocessing.get_context(method), **worker_options,
    )


def run(
    run: list,
    max_concurrency: int = 10,
    variables: dict = None,
    functions: _Union[_types.FunctionType, list] = [],
    use_multiprocessing: bool = False
):
    """
    Run multiple actions concurrently.

    :param run: List of actions to run concurrently
    :param max_concurrency: The maximum number to execute in parallel. If there are more than this, the rest will be queued.
    :param variables: Variables to pass to any downstream recipes
    :param functions: Custom functions to pass to any downstream recipes
    :param use_multiprocessing: Use multiprocessing instead of threading. Default is False.
    """
    if variables is None:
        variables = {}
    with _create_executor(max_concurrency, use_multiprocessing) as executor:
        futures = []
        for run_definition in run:
            if use_multiprocessing:
                future = executor.submit(
                    _wrangles.recipe.run,
                    recipe={'run': {"on_start": [run_definition]}},
                    variables=variables,
                    functions=functions
                )
            else:
                future = executor.submit(
                    _contextvars.copy_context().run,
                    _wrangles.recipe.run,
                    {'run': {"on_start": [run_definition]}},
                    variables,
                    None,
                    functions
                )
            futures.append(future)
        
        # Wait for all futures to complete
        for future in futures:
            future.result()

_schema['run'] = """
type: object
description: >-
  The concurrent connector lets you run multiple actions
  simultaneously rather than sequentially
required:
  - run
properties:
  run:
    type: array
    description: Actions to run concurrently
    minItems: 1
    items:
      - $ref: "#/$defs/run/items"
  max_concurrency:
    type: integer
    description: >-
      The maximum number to execute in parallel. If there are
      more than this, the rest will be queued.
    minimum: 1
"""

def read(
    read: list,
    max_concurrency: int = 10,
    use_multiprocessing: bool = False,
    functions: _Union[_types.FunctionType, list, dict] = {},
    variables: dict = None
):
    """
    Run multiple reads simulatenously.

    :param read: List of read connectors to run concurrently
    :param max_concurrency: The maximum number to execute in parallel. If there are more than this, the rest will be queued.
    :param use_multiprocessing: Use multiprocessing instead of threading. Default is False.
    :param functions: Custom functions to make available downstream.
    :param variables: Variables to make available downstream.
    """
    if variables is None:
      variables = {}
    with _create_executor(max_concurrency, use_multiprocessing) as executor:
        recipes = [{'read': [read_definition]} for read_definition in read]
        if use_multiprocessing:
            dfs = list(executor.map(
                _wrangles.recipe.run,
                recipes,
                [variables for _ in read],
                [None for _ in read],
                [functions for _ in read]
            ))
        else:
            futures = [
                executor.submit(
                    _contextvars.copy_context().run,
                    _wrangles.recipe.run,
                    recipe,
                    variables,
                    None,
                    functions
                )
                for recipe in recipes
            ]
            dfs = [future.result() for future in futures]

    return dfs

_schema['read'] = """
type: object
description: >-
  The concurrent connector lets you read multiple sources
  simultaneously rather than sequentially.
  If the outputs of the reads are not otherwise aggregated,
  they will be merged together via a union.
required:
  - read
properties:
  read:
    type: array
    description: Reads to be run concurrently
    minItems: 1
    items:
      - $ref: "#/$defs/read/items"
  max_concurrency:
    type: integer
    description: >-
      The maximum number to execute in parallel. If there are
      more than this, the rest will be queued.
    minimum: 1
"""

def write(
    df: _pd.DataFrame,
    write: list,
    max_concurrency: int = 10,
    variables: dict = None,
    functions: _Union[_types.FunctionType, list] = [],
    use_multiprocessing: bool = False
):
    """
    Run multiple write connectors concurrently.

    :param df: Dataframe to write
    :param write: List of write connectors to run concurrently
    :param max_concurrency: The maximum number to execute in parallel. If there are more than this, the rest will be queued.
    :param variables: Variables to pass to any downstream recipes
    :param functions: Custom functions to pass to any downstream recipes
    :param use_multiprocessing: Use multiprocessing instead of threading. Default is False.
    """
    if variables is None:
        variables = {}
    with _create_executor(max_concurrency, use_multiprocessing) as executor:
        futures = []
        for write_definition in write:
            if use_multiprocessing:
                future = executor.submit(
                    _wrangles.recipe.run,
                    recipe={'write': [write_definition]},
                    dataframe=df.copy(),
                    variables=variables,
                    functions=functions
                )
            else:
                future = executor.submit(
                    _contextvars.copy_context().run,
                    _wrangles.recipe.run,
                    {'write': [write_definition]},
                    variables,
                    df.copy(),
                    functions
                )
            futures.append(future)
        
        # Wait for all futures to complete
        for future in futures:
            future.result()

_schema['write'] = """
type: object
description: >-
  The concurrent connector lets you run multiple write connectors
  in parallel rather than sequentially
required:
  - write
properties:
  write:
    type: array
    description: Writes to run concurrently
    minItems: 1
    items:
      - $ref: "#/$defs/write/items"
  max_concurrency:
    type: integer
    description: >-
      The maximum number to execute in parallel. If there are
      more than this, the rest will be queued.
    minimum: 1
"""
