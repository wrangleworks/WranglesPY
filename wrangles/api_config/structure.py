"""Versioned Registry schemas and the provider interfaces supported by each action."""

from jsonschema import Draft202012Validator


_NAME = {"type": "string", "minLength": 1, "pattern": r"^\S+$"}
_NAMES = {"type": "array", "uniqueItems": True, "items": _NAME}

INTERFACES = {
    "ai.decisions": {"run": {("typesafe", "systemone"), ("openrouter", "decisions")}},
    "search.ai_mode": {"run": {("serpapi", "google_ai_mode")}},
    "lookup.semantic": {"edit": {("openai", "embeddings")}},
    "notes": {"summarize": {("openai", "responses")}},
}


def _mapping(values):
    return {"type": "object", "propertyNames": _NAME, "additionalProperties": values}


def _object(properties, required=(), *, extras=False):
    return {"type": "object", "properties": properties, "required": list(required),
            "additionalProperties": extras}


_ROUTE = _object({"provider": _NAME, "api": _NAME}, ("provider", "api"))
_SETTINGS = {"defaults": {"type": "object"}, "parameter_schema": {"type": "object"}}
_API = _object({
    **_SETTINGS, "endpoint": _NAME, "fixed_query": _mapping({"type": "string"}),
    "public_parameters": _NAMES, "public_definitions": _NAMES,
}, ("endpoint",))
_MODEL = _object({
    **_SETTINGS, "apis": _NAMES,
    "status": {"enum": ["active", "deprecated", "retired"]},
    "routed_via": _object({"provider": _NAME, "api": _NAME, "request_model": _NAME},
                          ("provider", "api", "request_model")),
}, ("status",), extras=True)
_SELECTION = _object({"provider": _NAME, "api": _NAME, "model": _NAME, "routed_via": _ROUTE},
                     ("provider", "api"))
_CELL = _object({**_SETTINGS, "default_selection": _SELECTION}, ("default_selection",))
# Billing IDs are opaque public identifiers. Reject secret-key prefixes, templates,
# whitespace and secret-store paths before a Registry can be exported.
_KEY_ID = {"type": "string", "minLength": 1, "pattern": "^[A-Za-z0-9]",
           "not": {"pattern": r"[^A-Za-z0-9._-]|^[sS][kK]-|^[A-Z0-9_]*(?:API_KEY|AUTH_KEY|TOKEN|SECRET)$"}}


def _registry_schema(version):
    if version == 3:
        actions = {"ai.decisions": ("wrangle.execute",), "search.ai_mode": ("wrangle.execute",)}
        binding = _ROUTE
    else:
        actions = INTERFACES
        binding = _object({**_ROUTE["properties"], "key_id": _KEY_ID}, ("provider", "api"))
    policy = _object({**_SETTINGS, "compatible_apis": {"type": "array", "minItems": 1,
                      "uniqueItems": True, "items": binding}, "fixed_query": _mapping({"type": "string"})},
                     ("compatible_apis",))

    def operations(value, *, legacy=False):
        return _object({
            name: _object({"actions": _object(dict.fromkeys(names, value))}, ("actions",))
            for name, names in actions.items()
        }, extras=legacy)

    return _object({
        "version": {"const": version},
        "providers": _mapping(_object({"apis": _mapping(_API), "models": _mapping(_MODEL)}, extras=True)),
        "operations": operations(policy, legacy=True),
        "callers": _object({"wranglespy": _object({"operations": operations(_CELL)}, ("operations",))}),
    }, ("version", "providers", "operations", "callers"))


_SCHEMAS = {version: Draft202012Validator(_registry_schema(version)) for version in (3, 4)}
CURRENT_SCHEMA_VERSION = max(_SCHEMAS)


def validate_structure(config):
    error = next(_SCHEMAS[config["version"]].iter_errors(config), None)
    if error:
        location = ".".join(map(str, error.absolute_path)) or "configuration"
        raise ValueError(f"Invalid API configuration at {location} ({error.validator}).")
