"""External API Registry schema and the provider interfaces supported by each action."""

from datetime import date

from jsonschema import Draft202012Validator


CURRENT_SCHEMA_VERSION = 5

_NAME = {"type": "string", "minLength": 1, "pattern": r"^\S+$"}
_NAMES = {"type": "array", "uniqueItems": True, "items": _NAME}
_EXTRACTION_APIS = {("openai", "responses"), ("openai", "chat_completions")}

INTERFACES = {
    "extract.ai": {"run": _EXTRACTION_APIS, "edit": _EXTRACTION_APIS},
    "embeddings": {"run": {("openai", "embeddings"), ("jina", "embeddings")}},
    "ai.decisions": {"run": {("typesafe", "systemone"), ("openrouter", "decisions")}},
    "search.ai_mode": {"run": {("serpapi", "google_ai_mode")}},
    "translate": {"run": {("deepl", "translate")}},
    "lookup.semantic": {"edit": {("openai", "embeddings")}},
    "notes": {"summarize": {("openai", "responses")}},
}


def _mapping(values):
    return {"type": "object", "propertyNames": _NAME, "additionalProperties": values}


def _object(properties, required=(), *, extras=False):
    return {"type": "object", "properties": properties, "required": list(required),
            "additionalProperties": extras}


_ROUTE = _object({"provider": _NAME, "api": _NAME}, ("provider", "api"))
# Reject misplaced billing and provisioning metadata even in an unselected binding.
_NO_BINDING_METADATA = {"key_id": False, "credential_sources": False}
_DEFAULTS = _object({**_NO_BINDING_METADATA, "parameters": _object(_NO_BINDING_METADATA, extras=True)}, extras=True)
_SELECTION = _object({"provider": _NAME, "api": _NAME, "model": _NAME, "routed_via": _ROUTE},
                     ("provider", "api"))
# Billing IDs are opaque public identifiers. Reject secret-key prefixes, templates,
# whitespace and secret-store paths before exporting the ExAPI Catalog.
_KEY_ID = {"type": "string", "minLength": 1, "pattern": "^[A-Za-z0-9]",
           "not": {"pattern": r"[^A-Za-z0-9._-]|^[sS][kK]-|^[A-Z0-9_]*(?:API_KEY|AUTH_KEY|TOKEN|SECRET)$"}}
_CREDENTIAL_SOURCES = {
    **_object({"customer": {"const": "wrangles_secrets"}, "service": {"const": "aws_secrets_manager"}}),
    "minProperties": 1,
}


def _registry_schema():
    binding = _object({**_ROUTE["properties"], "key_id": _KEY_ID, "models": {**_NAMES, "minItems": 1},
                       "credential_sources": _CREDENTIAL_SOURCES}, ("provider", "api", "credential_sources"))
    model_operation = _object({
        "provider": _NAME, "protocol": _NAME, "requires_model": {"type": "boolean"},
        "credential_sources": _CREDENTIAL_SOURCES, "defaults": _DEFAULTS,
    }, ("provider", "protocol", "credential_sources"))
    settings = {"defaults": _DEFAULTS, "parameter_schema": {"type": "object"}}
    date = {"type": "string", "pattern": "^[0-9]{4}_[0-9]{2}_[0-9]{2}$"}
    lifecycle = {"status": {"enum": ["active", "deprecated", "retired"]}, "date_added": date, "date_updated": date}
    api = _object({
        **lifecycle, "replacement": _NAME, **settings, "endpoint": _NAME, "fixed_query": _mapping({"type": "string"}),
        "public_parameters": _NAMES, "public_definitions": _NAMES,
    }, ("endpoint", *lifecycle))
    model = _object({
        **settings, **_NO_BINDING_METADATA, "protocol_defaults": _mapping(_DEFAULTS), "apis": _NAMES,
        **lifecycle, "replacement": _NAME,
        "routed_via": _object({"provider": _NAME, "api": _NAME, "request_model": _NAME},
                              ("provider", "api", "request_model")),
    }, lifecycle, extras=True)
    cell = _object({**settings, "default_selection": _SELECTION, "models": {**_NAMES, "minItems": 1},
                    "saved_model_replacements": _mapping(_NAME)}, ("default_selection",))
    policy = _object({**settings, "compatible_apis": {"type": "array", "minItems": 1,
                      "uniqueItems": True, "items": binding}, "fixed_query": _mapping({"type": "string"})},
                     ("compatible_apis",))

    def operations(value, *, extras=False):
        return _object({
            name: _object({"actions": _object(dict.fromkeys(names, value))}, ("actions",))
            for name, names in INTERFACES.items()
        }, extras=extras)

    return _object({
        "version": {"const": CURRENT_SCHEMA_VERSION},
        "providers": _mapping(_object({"apis": _mapping(api), "models": _mapping(model),
                                       "documentation": _mapping(_NAME)})),
        "operations": operations(policy, extras=model_operation),
        "callers": _object(dict.fromkeys(("wranglespy", "wranglesxl"),
                           _object({"operations": operations(cell)}, ("operations",)))),
    }, ("version", "providers", "operations", "callers"))


_VALIDATOR = Draft202012Validator(_registry_schema())


def validate_structure(config):
    error = next(_VALIDATOR.iter_errors(config), None)
    if error:
        location = ".".join(map(str, error.absolute_path)) or "configuration"
        raise ValueError(f"Invalid ExAPI Registry at {location} ({error.validator}).")
    for provider, policy in config["providers"].items():
        for group in ("apis", "models"):
            for name, entry in policy.get(group, {}).items():
                for field in ("date_added", "date_updated"):
                    try:
                        date.fromisoformat(entry[field].replace("_", "-"))
                    except ValueError:
                        raise ValueError(f"Invalid calendar date at {provider}.{group}.{name}.{field}.") from None
                if entry["date_updated"] < entry["date_added"]:
                    raise ValueError(f"{provider}.{group}.{name}.date_updated precedes date_added.")
                target = entry.get("replacement")
                if target is not None and (target == name or target not in policy[group]):
                    raise ValueError(f"{provider}.{group}.{name}.replacement must name another registered {group[:-1]}.")
