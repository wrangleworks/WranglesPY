"""Read the External API Registry and resolve model defaults for Python wrangles."""
import copy as _copy
import functools as _functools
import hashlib as _hashlib
import logging as _logging
import os as _os
import re as _re
import sys as _sys
from pathlib import Path as _Path

import yaml as _yaml


_PACKAGED_CONFIG = _Path(__file__).resolve().parents[1] / "external_api_config" / "external_api_registry.yml"
_CONFIG_ENV = "WRANGLES_AI_CONFIG"
_STATUSES = {"active", "deprecated", "retired"}


def _merge(base: dict, override: dict) -> dict:
    result = _copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = _copy.deepcopy(value)
    return result


def _copy_registry(value):
    """Expand YAML anchors in the editable copy so changing one entry is local."""
    if isinstance(value, dict):
        return {key: _copy_registry(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_copy_registry(item) for item in value]
    return value


def _object(value, location: str) -> dict:
    if not isinstance(value, dict) or any(not isinstance(key, str) or not key.strip() for key in value):
        raise ValueError(f"{location} must be an object with non-empty string keys.")
    return value


def _string(value, location: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{location} must be a non-empty string.")
    return value


def _validate_defaults(defaults: dict, supported: dict, location: str) -> None:
    for path, allowed in supported.items():
        value = defaults
        for key in path.split("."):
            if not isinstance(value, dict):
                raise ValueError(f"{location}.{path} requires nested objects.")
            if key not in value:
                break
            value = value[key]
        else:
            if value not in allowed or type(value) not in {type(item) for item in allowed}:
                raise ValueError(f"{location}.{path} must be one of {allowed!r}.")


def _validate_settings(settings: dict, location: str) -> None:
    """Check shared runtime setting types without restricting provider options."""
    _object(settings, location)
    for key in ("reasoning", "text", "cache", "prompt", "parameters"):
        if key in settings:
            _object(settings[key], f"{location}.{key}")
    for key in ("strict", "recipe_strict", "store"):
        if key in settings and not isinstance(settings[key], bool):
            raise ValueError(f"{location}.{key} must be true or false.")
    for key, minimum in (("default_concurrency", 1), ("batch_size", 1), ("retries", 0)):
        if key in settings and (type(settings[key]) is not int or settings[key] < minimum):
            raise ValueError(f"{location}.{key} must be an integer >= {minimum}.")
    if "request_timeout_seconds" in settings:
        value = settings["request_timeout_seconds"]
        if type(value) not in {int, float} or not 0 < value <= _sys.float_info.max:
            raise ValueError(f"{location}.request_timeout_seconds must be a positive finite number.")
    cache = settings.get("cache", {})
    for key in ("enabled", "single_flight"):
        if key in cache and not isinstance(cache[key], bool):
            raise ValueError(f"{location}.cache.{key} must be true or false.")
    for key in ("max_entries", "max_value_bytes", "log_every"):
        if key in cache and (type(cache[key]) is not int or cache[key] < 0):
            raise ValueError(f"{location}.cache.{key} must be a non-negative integer.")
    if "ttl_seconds" in cache:
        value = cache["ttl_seconds"]
        if type(value) not in {int, float} or not 0 <= value <= _sys.float_info.max:
            raise ValueError(f"{location}.cache.ttl_seconds must be a non-negative finite number.")


def _provider_models(config, provider):
    """Index models by the ID accepted by their owner or routing provider."""
    models = dict(config["providers"].get(provider, {}).get("models", {}))
    for owner in config["providers"].values():
        for entry in owner.get("models", {}).values():
            route = entry.get("routed_via")
            if route and route["provider"] == provider:
                wire = route["request_model"]
                if wire in models:
                    raise ValueError(f"Duplicate request model {wire!r} for provider {provider!r}.")
                models[wire] = entry
    return models


def _model_entry(config: dict, provider: str, model: str) -> dict:
    models = _provider_models(config, provider)
    name = model.strip().lower()
    if provider == "google":
        # The Gemini SDK accepts both spellings for the same model. Normalize
        # ExAPI Registry lookup only; preserve the caller's model in the request.
        name = name.removeprefix("models/")
        models = {key.removeprefix("models/"): value for key, value in models.items()}
    if name not in models:
        return {}
    base = _re.sub(r"-\d{4}-\d{2}-\d{2}$", "", name)
    return _merge(models.get(base, {}), models.get(name, {}))


def _model_policy(config: dict, provider: str, model: str, protocol: str = None) -> dict:
    entry = _model_entry(config, provider, model)
    return _merge(entry.get("defaults", {}), entry.get("protocol_defaults", {}).get(protocol, {}))


def _require_api(apis, provider, api):
    if api not in apis:
        raise ValueError(f"Unknown API {provider}/{api} in the ExAPI Registry.")
    if apis[api]["status"] == "retired":
        replacement = apis[api].get("replacement")
        hint = f" Use {provider}/{replacement}." if replacement else ""
        raise ValueError(f"API {provider}/{api} is retired.{hint}")


def _resolve_model_operation(config: dict, operation: str, model=None, provider=None, protocol=None, role=None) -> dict:
    operation_policy = config["operations"].get(operation)
    if operation_policy is None:
        raise ValueError(f"No AI operation {operation!r} is configured.")
    if "actions" in operation_policy:
        raise ValueError(f"Use wrangles.api_config.resolve for {operation!r} and its action.")
    provider = provider if provider is not None else operation_policy["provider"]
    provider = _string(provider, "provider").strip().lower()
    provider_policy = config["providers"].get(provider)
    if provider_policy is None:
        raise ValueError(f"No AI provider {provider!r} is configured.")
    if model is None:
        if operation_policy.get("requires_model", False):
            raise ValueError(f"AI operation {operation!r} requires an explicit model.")
        wanted = role if role is not None else operation
        _string(wanted, "role")
        if wanted in {"global", "test"} and operation != "generate.ai":
            raise ValueError(f"Role {wanted!r} cannot select a model for {operation!r}.")
        models = _provider_models(config, provider)
        matches = [name for name, entry in models.items()
                   if wanted in entry.get("default_for", [])]
        # A global language-model default must never replace an embedding or
        # provider-specific retrieval model.
        if not matches and role is None and operation == "generate.ai":
            matches = [name for name, entry in models.items()
                       if "global" in entry.get("default_for", [])]
        if not matches:
            raise ValueError(f"No default model for {wanted!r} is configured for provider {provider!r}; specify model explicitly.")
        if len(matches) > 1:
            raise ValueError(f"Multiple default models for {wanted!r} are available through {provider!r}.")
        model = matches[0]
    model = _string(model, "model").strip()
    entry = _model_entry(config, provider, model)
    if not entry:
        raise ValueError(f"Unknown model {model!r} for provider {provider!r} in the ExAPI Registry.")
    if entry["status"] == "retired":
        replacement = entry.get("replacement")
        hint = f" Use {replacement}." if replacement else ""
        raise ValueError(f"Model {provider}/{model} is retired.{hint}")
    route = entry.get("routed_via", {})
    transport = route.get("provider", provider)
    apis = config["providers"][transport].get("apis", {})
    if protocol is None:
        protocol = route.get("api", operation_policy["protocol"])
        if provider != operation_policy["provider"] and protocol not in apis and len(apis) == 1:
            protocol = next(iter(apis))
    _string(protocol, "protocol")
    _require_api(apis, transport, protocol)
    if (route and protocol != route["api"]) or ("apis" in entry and protocol not in entry["apis"]):
        raise ValueError(f"Model {model!r} is incompatible with {transport}/{protocol}.")
    defaults = _merge(entry.get("defaults", {}), entry.get("protocol_defaults", {}).get(protocol, {}))
    policy = _merge(defaults, operation_policy.get("defaults", {}))
    policy.update(model=route.get("request_model", model), provider=transport, protocol=protocol,
                  endpoints={name: api["endpoint"] for name, api in apis.items()})
    return policy


def _validate_model_policies(config: dict) -> None:
    from .api_config.parameters import model_enums
    providers = _object(config.get("providers"), "providers")
    operations = _object(config.get("operations"), "operations")
    for provider, policy in providers.items():
        assigned_roles = {}
        if provider != provider.strip().lower():
            raise ValueError("Provider names must be lowercase without surrounding whitespace.")
        _object(policy, f"providers.{provider}")
        models = policy.get("models", {})
        google_model_names = set()
        for name, entry in models.items():
            location = f"providers.{provider}.models.{name}"
            _object(entry, location)
            if name != name.strip().lower():
                raise ValueError(f"{location} model names must be lowercase without surrounding whitespace.")
            if provider == "google":
                google_name = name.removeprefix("models/")
                if google_name in google_model_names:
                    raise ValueError(f"Duplicate Google model aliases for {google_name!r}; configure only one spelling.")
                google_model_names.add(google_name)
            if not isinstance(entry.get("status"), str) or entry["status"] not in _STATUSES:
                raise ValueError(f"{location}.status must be active, deprecated, or retired.")
            if "application" in entry:
                raise ValueError(f"{location}.application has been renamed to applications; use a list of strings.")
            applications = entry.get("applications", [])
            if (not isinstance(applications, list)
                    or any(not isinstance(value, str) or not value.strip() for value in applications)):
                raise ValueError(f"{location}.applications must be a list of non-empty strings.")
            roles = entry.get("default_for", [])
            if not isinstance(roles, list) or any(not isinstance(role, str) or not role.strip() for role in roles):
                raise ValueError(f"{location}.default_for must be a list of non-empty roles.")
            if roles and entry["status"] == "retired":
                raise ValueError(f"{location}: {entry['status']} models cannot hold default roles.")
            for role in roles:
                if role not in {"global", "test"} and role not in operations:
                    raise ValueError(f"{location}: unknown default role {role!r}.")
                if "actions" in operations.get(role, {}):
                    raise ValueError(f"{location}: {role} selects its default model through the caller default_selection.")
                if role in assigned_roles:
                    raise ValueError(f"Duplicate default role {role!r}: {assigned_roles[role]} and {location}.")
                assigned_roles[role] = location
            defaults = _object(entry.get("defaults", {}), f"{location}.defaults")
            _validate_settings(defaults, f"{location}.defaults")
            _object(entry.get("supported_values", {}), f"{location}.supported_values")
            supported = model_enums(entry)
            for path, values in supported.items():
                if (any(not key for key in path.split(".")) or not isinstance(values, list)
                        or any(type(value) not in {str, int, float} for value in values)):
                    raise ValueError(f"{location}.supported_values.{path} must be a list of enum values, not boolean flags.")
                if len(values) != len({(type(value), value) for value in values}):
                    raise ValueError(f"{location}.supported_values.{path} contains duplicate values.")
            protocol_defaults = _object(entry.get("protocol_defaults", {}), f"{location}.protocol_defaults")
            _validate_defaults(defaults, supported, location + ".defaults")
            for protocol, overrides in protocol_defaults.items():
                _validate_settings(overrides, f"{location}.protocol_defaults.{protocol}")
                _validate_defaults(_merge(defaults, overrides), supported, f"{location}.protocol_defaults.{protocol}")
    # Validate the effective snapshot as well as raw entries: a dated model can
    # inherit allowed values and must not override them with invalid defaults.
    for provider, policy in providers.items():
        for model in policy.get("models", {}):
            entry = _model_entry(config, provider, model)
            defaults = entry.get("defaults", {})
            supported = model_enums(entry)
            location = f"providers.{provider}.models.{model}"
            _validate_defaults(defaults, supported, location + ".defaults")
            for protocol, overrides in entry.get("protocol_defaults", {}).items():
                _validate_defaults(_merge(defaults, overrides), supported, f"{location}.protocol_defaults.{protocol}")
    for operation, policy in operations.items():
        if "actions" in policy:
            continue
        location = f"operations.{operation}"
        _object(policy, location)
        provider = _string(policy.get("provider"), location + ".provider")
        _string(policy.get("protocol"), location + ".protocol")
        if "requires_model" in policy and not isinstance(policy["requires_model"], bool):
            raise ValueError(f"{location}.requires_model must be true or false.")
        _validate_settings(policy.get("defaults", {}), location + ".defaults")
        if provider not in providers:
            raise ValueError(f"{location}.provider references an unconfigured provider {provider!r}.")
        apis = providers[provider].get("apis", {})
        if apis.get(policy["protocol"], {}).get("status") == "retired":
            # A retired interface disables this operation without invalidating other callers.
            continue
        # Generic task adapters can require a caller-supplied model because a
        # single default cannot serve their different tasks. Validate any
        # cataloged models without inventing a default selection for them.
        models = providers[provider].get("models", {}) if policy.get("requires_model", False) else [None]
        for model in models:
            if model is not None and models[model]["status"] == "retired":
                continue
            resolved = _resolve_model_operation(config, operation, model=model)
            supported = model_enums(_model_entry(config, resolved["provider"], resolved["model"]))
            _validate_defaults(resolved, supported, location + ".defaults")


@_functools.lru_cache(maxsize=4)
def _read_config(path: str) -> tuple:
    config_path = _Path(path)
    try:
        content = config_path.read_bytes()
        config = _yaml.safe_load(content.decode("utf-8"))
    except OSError as exc:
        raise ValueError(f"Unable to read ExAPI Registry '{config_path}': {exc}") from exc
    except _yaml.YAMLError as exc:
        raise ValueError(f"ExAPI Registry '{config_path}' is not valid YAML: {exc}") from exc
    _object(config, f"ExAPI Registry '{config_path}'")
    from .api_config.structure import CURRENT_SCHEMA_VERSION
    from .api_config.resolver import validate_config

    version = config.get("version")
    if type(version) is not int or version != CURRENT_SCHEMA_VERSION:
        raise ValueError(f"ExAPI Registry '{config_path}' has unsupported version {version!r}. "
                         f"Expected {CURRENT_SCHEMA_VERSION}.")
    validate_config(config)
    return config, _hashlib.sha256(content).hexdigest()


def config_path() -> _Path:
    """Return the active configuration path."""
    override = _os.getenv(_CONFIG_ENV)
    return _Path(override) if override else _PACKAGED_CONFIG


def _config():
    return _read_config(str(config_path().resolve()))[0]


def load() -> dict:
    """Return a defensive copy of the active ExAPI Registry."""
    return _copy_registry(_config())


def resolve(operation: str, model: str = None, provider: str = None,
            protocol: str = None, role: str = None, *, overrides=None) -> dict:
    """Resolve one operation without changing explicit per-call selections.

    Action-based operations select the caller's provider, API and model.
    Operations using model roles resolve explicit models first, then the role.
    """
    if operation in {"ai.answers", "ai.decisions", "extract.ai", "embeddings"}:
        if role is not None:
            raise ValueError(f"Role {role!r} cannot select a model for {operation!r}.")
        from . import api_config
        result = api_config.resolve(operation, model=model, provider=provider, api=protocol, overrides=overrides)
        chosen = result.choice
        return {**result.defaults, "model": chosen.request_model, "provider": chosen.transport,
                "protocol": chosen.api, "endpoints": {chosen.api: result.endpoint}}
    return _resolve_model_operation(_config(), operation, model, provider, protocol, role)


def extract_ai() -> dict:
    """Return the flat extract.ai policy accepted by existing callers."""
    return resolve("extract.ai")


def model_defaults(model: str, provider: str = "openai", protocol: str = None) -> dict:
    """Return defaults for an explicit model, including dated snapshots."""
    return _model_policy(_config(), provider, model, protocol)


def model_supported_values(model: str, provider: str = "openai") -> dict:
    """Return declared enums for a model, including dated snapshots."""
    from .api_config.parameters import model_enums
    return model_enums(_model_entry(_config(), provider, model))


def model_supports_verbosity(model: str, verbosity: str) -> bool:
    """Check one Responses verbosity value against the model's Registry schema."""
    from .api_config.parameters import has_verbosity_policy, parameter_validator
    schema = _model_entry(_config(), "openai", model or "").get("parameter_schema", {})
    return has_verbosity_policy(model, schema) and parameter_validator(schema, partial=True).is_valid(
        {"verbosity": verbosity}
    )


def warn_if_deprecated(model: str, provider: str = "openai", *, api: str = None) -> None:
    """Report lifecycle once at the call boundary, before batching or retries."""
    config = _config()
    provider = provider.strip().lower()
    entry = _model_entry(config, provider, model) if model else {}
    route = config["providers"][provider].get("apis", {}).get(api, {})
    _warn_deprecated(provider, api, model, route, entry)


def _warn_deprecated(provider, api, model, api_entry, model_entry, saved_replacement=None):
    notices = []
    for name, entry in ((f"API {provider}/{api}", api_entry), (f"model {provider}/{model}", model_entry)):
        if entry.get("status") == "deprecated":
            replacement = saved_replacement if entry is model_entry and saved_replacement else entry.get("replacement")
            hint = f" Use {replacement} for edits." if replacement else ""
            notices.append(f"{name} has deprecated status in the ExAPI Registry.{hint}")
    if notices:
        _logging.warning("%s Continuing execution.", " ".join(notices))


def model_capabilities(model: str) -> dict:
    """Derive Responses API capabilities from declared model values."""
    supported = model_supported_values(model or "")
    flags = {}
    if "reasoning.effort" in supported:
        flags["reasoning"] = bool(supported["reasoning.effort"])
        flags["reasoning_none"] = "none" in supported["reasoning.effort"]
    if "text.verbosity" in supported:
        flags["low_verbosity"] = "low" in supported["text.verbosity"]
    return flags


def clear_cache() -> None:
    """Reload configuration files on the next call after editing a policy."""
    _read_config.cache_clear()
