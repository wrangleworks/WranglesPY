"""Generate the External API Catalog from the External API Registry used at runtime."""

import argparse
import json
import os
from importlib.metadata import version
from pathlib import Path
from tempfile import NamedTemporaryFile

from .. import ai_config
from .parameters import public_schema
from .resolver import EMBEDDINGS, EXTRACT, NOTES, _effective, _members, _default, caller_choices, choices, load_snapshot


_CATALOG_FILENAME = "external_api_catalog.json"


def _public_choice(config, operation, choice, cell, policy):
    resolved = _effective(config, operation, choice, cell, policy, {}, {}, True)
    item = choice.selection()
    for binding in policy["compatible_apis"]:
        if (binding["provider"], binding["api"]) == (choice.transport, choice.api):
            if "key_id" in binding:
                item["key_id"] = binding["key_id"]
            break
    item["status"] = choice.status
    lifecycle = {"api": resolved.api_config}
    if choice.model:
        lifecycle["model"] = resolved.model_config
    item["lifecycle"] = {kind: {key: record[key] for key in ("status", "date_added", "date_updated", "replacement") if key in record}
                         for kind, record in lifecycle.items()}
    item["defaults"] = {key: resolved.defaults[key] for key in (
        "decimals", "default_concurrency", "request_timeout_seconds", "retries", "include_raw_response"
    ) if key in resolved.defaults}
    if "enabled" in resolved.defaults.get("cache", {}):
        item["defaults"]["cache"] = {"enabled": resolved.defaults["cache"]["enabled"]}
    api = resolved.api_config
    public_fields = {}
    if resolved.schemas:
        public_defs = {"#/$defs/" + name for name in api.get("public_definitions", [])}
        names = api.get("public_parameters", [])
        if operation == EXTRACT:
            names = [name for name in names if name in ("reasoning", "verbosity")]
        elif operation == EMBEDDINGS:
            names = [name for name in names if name == "task"]
        elif operation == NOTES:
            names = [name for name in names if name == "reasoning"]
        schema = public_schema(resolved.schemas, names, public_defs)
        item["parameter_schema"] = schema
        public_fields = schema["properties"]
        values = {key: value for key, value in resolved.parameters.items()
                  if key in schema["properties"] and type(value) in (str, bool, int, float)}
        if values and operation not in (EXTRACT, EMBEDDINGS, NOTES):
            item["defaults"]["parameters"] = values
    if operation == EXTRACT:
        item["defaults"]["strict"] = resolved.defaults["strict"]
        if choice.api == "responses":
            item["defaults"]["store"] = resolved.defaults["store"]
        if "reasoning" in public_fields:
            item["defaults"]["reasoning"] = {"effort": resolved.defaults["reasoning"]["effort"]}
        verbosity = resolved.defaults.get("text", {}).get("verbosity")
        if "verbosity" in public_fields and verbosity is not None:
            item["defaults"]["text"] = {"verbosity": verbosity}
    if operation == NOTES and "reasoning" in public_fields and "reasoning" in resolved.defaults:
        item["defaults"]["reasoning"] = {"effort": resolved.defaults["reasoning"]["effort"]}
    if operation == EMBEDDINGS and "task" in public_fields and "task" in resolved.defaults:
        item["defaults"]["task"] = resolved.defaults["task"]
    return item


def export_catalog(snapshot=None):
    """Build the ExAPI Catalog. Omit private transport and schema metadata."""
    snap = snapshot if snapshot is not None else load_snapshot()
    config = snap._config
    callers = {}
    for name, settings in config["callers"].items():
        operations = {}
        callers[name] = {"operations": operations}
        for operation, definition in settings["operations"].items():
            if not definition["actions"]:
                continue
            actions = {}
            for action in definition["actions"]:
                cell, policy = _members(config, operation, name, action)
                options = caller_choices(choices(config, operation, policy, action), cell)
                if not options:
                    continue
                entry = {"choices": [_public_choice(config, operation, option, cell, policy) for option in options]}
                if cell.get("saved_model_replacements"):
                    entry["saved_model_replacements"] = dict(cell["saved_model_replacements"])
                entry["default_selection"] = _default(options, cell["default_selection"]).selection()
                actions[action] = entry
            if actions:
                operations[operation] = {"actions": actions}
    return {"schema_version": snap.version, "package_version": version("wrangles"),
            "configuration": {"source": snap.source, "version": snap.version, "revision": snap.revision},
            "callers": callers}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--config", type=Path, help="Export this complete replacement configuration")
    source.add_argument("--packaged", action="store_true", help="Use the packaged configuration, ignoring the environment")
    destination = parser.add_mutually_exclusive_group()
    destination.add_argument("--output", type=Path, metavar="FILE", help="Write or refresh a JSON file (default: stdout)")
    destination.add_argument("--output-dir", type=Path, help="Keep immutable catalogs in revision-specific subdirectories")
    args = parser.parse_args()
    snap = load_snapshot(ai_config._PACKAGED_CONFIG if args.packaged else args.config)
    catalog = export_catalog(snap)
    contents = json.dumps(catalog, indent=2, sort_keys=True, allow_nan=False) + "\n"
    if args.output is None and args.output_dir is None:
        print(contents, end="")
        return
    if args.output is not None:
        target = args.output
        if target.suffix.lower() != ".json":
            parser.error("--output must name a JSON file")
        if snap.source != "packaged" and target.resolve() == ai_config._PACKAGED_CONFIG.with_name(_CATALOG_FILENAME):
            parser.error("Use --packaged to refresh the packaged External API Catalog")
    else:
        revision_dir = f"v{catalog['schema_version']}-{catalog['package_version']}-{snap.source}-{snap.revision}"
        target = args.output_dir / revision_dir / _CATALOG_FILENAME
    target.parent.mkdir(parents=True, exist_ok=True)
    data = contents.encode("utf-8")
    temp = NamedTemporaryFile(dir=target.parent, delete=False)
    path = Path(temp.name)
    try:
        with temp:
            temp.write(data)
        if args.output is not None:
            os.replace(path, target)
        else:
            try:
                os.link(path, target)
            except FileExistsError:
                if target.read_bytes() != data:
                    parser.exit(1, "A different ExAPI Catalog already exists for this package and configuration revision.\n")
    finally:
        path.unlink(missing_ok=True)
    print(target)
