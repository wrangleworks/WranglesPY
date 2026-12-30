"""Offline Draft 2020-12 parameter validation and public schema projection."""

from copy import deepcopy
import re

from jsonschema import Draft202012Validator, validators
from jsonschema.exceptions import SchemaError, ValidationError
from referencing import Registry


# These names belong to authentication, transport, the operation, or run context.
# They may never arrive through free-form provider parameters or a public schema.
BINDING_METADATA = frozenset({"key_id", "credential_sources"})
RESERVED = BINDING_METADATA | frozenset({
    "api_key", "apikey", "authorization", "headers", "auth", "credentials", "token",
    "caller", "context", "metadata", "correlation_id", "provider", "model", "routed_via",
    "client", "client_config", "endpoint", "url", "prompt", "instructions",
    "threads", "timeout", "retries", "cache", "include_raw_response", "search_mode",
    "access_token", "api_token", "password", "secret", "client_secret", "api", "protocol",
    "state", "questions", "engine", "q", "output", "decimals", "request_model",
    "default_concurrency", "request_timeout_seconds", "cache_ttl",
})


def _reference(schema, ref):
    if not isinstance(ref, str) or not ref.startswith("#/"):
        raise ValueError("API parameter schema references must be local JSON pointers.")
    node = schema
    try:
        for part in ref[2:].split("/"):
            key = part.replace("~1", "/").replace("~0", "~")
            node = node[int(key)] if isinstance(node, list) else node[key]
    except (KeyError, IndexError, TypeError, ValueError):
        raise ValueError("Unresolved local API parameter schema reference.") from None
    return node


MODEL_PARAMETERS = {"reasoning": "reasoning.effort", "verbosity": "text.verbosity", "task": "task"}
EMBEDDING_FIELDS = {
    "openai": ("dimensions", "user"),
    "jina": ("task", "dimensions", "normalized", "truncate", "late_chunking"),
}
JINA_TASKS = {"retrieval.query", "retrieval.passage", "text-matching", "classification", "separation"}


def embedding_parameters(provider, model, settings, parameters, supported):
    """Build the provider options shared by schema validation and every request batch."""
    options = dict(parameters)
    options.update({key: settings[key] for key in EMBEDDING_FIELDS[provider] if key in settings})
    if provider == "jina":
        options.pop("encoding_format", None)
        if "task" in options:
            tasks = supported.get("task", sorted(JINA_TASKS))
            if options["task"] not in tasks:
                raise ValueError(f"task must be one of {tasks} for model '{model}'. Got '{options['task']}'")
    else:
        options.pop("task", None)
        if options.setdefault("encoding_format", "base64") not in ("base64", "float"):
            raise ValueError("OpenAI embeddings encoding_format must be 'base64' or 'float'.")
    return options


def _property_schema(schema, name):
    """Additional properties apply only when neither a name nor a pattern matches."""
    if isinstance(schema, bool):
        return schema
    properties = schema.get("properties", {})
    matching_rules = [
        rule for pattern, rule in schema.get("patternProperties", {}).items() if re.search(pattern, name)
    ]
    if not matching_rules:
        return properties.get(name, schema.get("additionalProperties", True))
    if name in properties:
        matching_rules.insert(0, properties[name])
    return {"allOf": matching_rules}


def _enum_candidates(node, root, seen):
    """Find a finite domain. The JSON Schema validator intersects its constraints."""
    if node is False:
        return []
    if node is True:
        return None
    if "enum" in node:
        return node["enum"]
    if "const" in node:
        return [node["const"]]
    if "$ref" in node and node["$ref"] not in seen:
        ref = node["$ref"]
        values = _enum_candidates(_reference(root, ref), root, seen | {ref})
        if values is not None:
            return values
    for clause in node.get("allOf", []):
        values = _enum_candidates(clause, root, seen)
        if values is not None:
            return values
    for keyword in ("anyOf", "oneOf"):
        if keyword in node:
            branches = [_enum_candidates(clause, root, seen) for clause in node[keyword]]
            if all(values is not None for values in branches):
                return [value for values in branches for value in values]
    return None


def model_enums(entry):
    """Provide the declared model choices used by the inference and embedding adapters."""
    values = dict(entry.get("supported_values", {}))
    schema = entry.get("parameter_schema", {})
    clauses = list(_clauses(schema))
    for parameter, path in MODEL_PARAMETERS.items():
        if path in values:
            raise ValueError(f"Declare {parameter} in the model parameter_schema.")
        constraints = [_property_schema(clause, parameter) for clause in clauses]
        node = constraints[0] if len(constraints) == 1 else {"allOf": constraints}
        candidates = _enum_candidates(node, schema, set())
        if candidates is not None:
            if any(not isinstance(item, str) or not item.strip() for item in candidates):
                raise ValueError(f"Model parameter {parameter} must declare non-empty string choices.")
            validator = Draft202012Validator(schema, registry=Registry()).evolve(schema=node)
            values[path] = [item for item in dict.fromkeys(candidates) if validator.is_valid(item)]
    return values


def has_verbosity_policy(model, schema):
    """Identify models with a verbosity rule or a GPT-5 fallback. Each value still needs validation."""
    if (model or "").strip().lower().startswith("gpt-5"):
        return True
    return any(
        (isinstance(clause, dict) and "verbosity" in clause.get("properties", {}))
        or _property_schema(clause, "verbosity") is not True
        for clause in _clauses(schema)
    )


def extraction_model_schema(schema, *, responses=False):
    """Keep API-owned fields available to cross-field constraints on model tuning."""
    if isinstance(schema, bool):
        return schema
    result = dict(schema)
    if "reasoning" in schema.get("properties", {}) or "additionalProperties" in schema:
        properties = {**schema.get("properties", {}), "reasoning": True}
        if responses and "additionalProperties" in schema:
            # Closed model-tuning schemas inherit API storage policy unless they declare their own.
            properties.setdefault("store", True)
        result["properties"] = properties
    if "allOf" in schema:
        result["allOf"] = [extraction_model_schema(part, responses=responses) for part in schema["allOf"]]
    return result


def check_schema(schema):
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError:
        raise ValueError("Invalid Draft 2020-12 API parameter schema.") from None
    if schema.get("$schema", Draft202012Validator.META_SCHEMA["$id"]) != Draft202012Validator.META_SCHEMA["$id"]:
        raise ValueError("API parameter schemas must use Draft 2020-12.")
    # A local reference is always relative to this schema. Disallow identifiers
    # that rebase a reference and dynamic references in this offline pilot.
    def check(node):
        if isinstance(node, list):
            for item in node:
                check(item)
        elif isinstance(node, dict):
            if "$id" in node or "$dynamicRef" in node:
                raise ValueError("API parameter schemas support local static references only.")
            if "$ref" in node:
                _reference(schema, node["$ref"])
            for item in node.values():
                check(item)
    check(schema)


def _optional(validator, constraint, value, schema):
    return ()


def _partial_one_of(validator, branches, value, schema):
    # A mapping can acquire more fields. A scalar has its final value.
    keyword = "anyOf" if isinstance(value, dict) else "oneOf"
    yield from Draft202012Validator.VALIDATORS[keyword](validator, branches, value, schema)


def _partial_not(validator, excluded, value, schema):
    if isinstance(value, dict):
        if isinstance(excluded, dict) and set(excluded) == {"required"} and set(excluded["required"]) <= value.keys():
            yield ValidationError("Forbidden combination of fields.")
        return
    yield from Draft202012Validator.VALIDATORS["not"](validator, excluded, value, schema)


def _partial_if(validator, condition, value, schema):
    # Additional fields can change which branch applies to an object.
    if not isinstance(value, dict):
        yield from Draft202012Validator.VALIDATORS["if"](validator, condition, value, schema)


_DefaultsValidator = validators.extend(Draft202012Validator, {
    "required": _optional, "dependentRequired": _optional, "minProperties": _optional,
    "oneOf": _partial_one_of, "not": _partial_not, "if": _partial_if,
})


def parameter_validator(schema, *, partial=False):
    return (_DefaultsValidator if partial else Draft202012Validator)(schema, registry=Registry())


def allows_parameter_default(schema, values, *, partial):
    """Evaluate the tuning rule even when a Catalog choice still needs request inputs."""
    errors = parameter_validator(schema).iter_errors(values)
    # Keep conditional, enum and prohibition checks. Only a missing input may
    # be supplied later, and the complete invocation must satisfy every rule.
    return all(partial and error.validator in {"required", "dependentRequired", "minProperties"} for error in errors)


def validate_parameters(schema, values, *, partial=False):
    for error in parameter_validator(schema, partial=partial).iter_errors(values):
        path = ".".join(str(part) for part in error.absolute_path) or "parameters"
        raise ValueError(f"Invalid API parameters at {path} ({error.validator}).")


_SCALAR_CONSTRAINTS = {
    "type", "enum", "const", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
    "multipleOf", "pattern", "minLength", "maxLength",
}
_ANNOTATIONS = {"title", "description", "examples", "default", "$comment", "$schema", "$defs",
                "readOnly", "writeOnly", "deprecated"}


def _public_property(node, schema, allowed_defs, seen):
    """Inline opted-in local definitions. Omit fields we cannot safely describe."""
    if isinstance(node, bool):
        return node
    if node.get("writeOnly") or set(node) - _SCALAR_CONSTRAINTS - _ANNOTATIONS - {"$ref", "allOf", "anyOf", "oneOf", "not"}:
        return None
    if any(isinstance(value, (list, dict)) for value in [node.get("const"), *node.get("enum", [])]):
        return None
    result = {k: deepcopy(v) for k, v in node.items() if k in _SCALAR_CONSTRAINTS}
    if "$ref" in node:
        ref = node["$ref"]
        if ref in seen or ref not in allowed_defs:
            return None
        part = _public_property(_reference(schema, ref), schema, allowed_defs, seen | {ref})
        if part is None:
            return None
        result.setdefault("allOf", []).append(part)
    for key in ("allOf", "anyOf", "oneOf", "not"):
        if key in node:
            parts = [_public_property(part, schema, allowed_defs, seen)
                     for part in ([node[key]] if key == "not" else node[key])]
            if any(part is None for part in parts):
                return None
            if key == "not":
                result[key] = parts[0]
            else:
                result.setdefault(key, []).extend(parts)
    return result


def _clauses(schema):
    """Object constraints in an allOf also apply to every complete request."""
    if isinstance(schema, bool):
        yield schema
        return
    yield {key: value for key, value in schema.items() if key != "allOf"}
    for member in schema.get("allOf", []):
        yield from _clauses(member)


def public_schema(layers, public_names, public_defs):
    properties = {}
    required = set()
    clauses = [(root, clause) for root in layers for clause in _clauses(root)]
    for name in public_names:
        if name.lower() in RESERVED:
            raise ValueError("Reserved API parameters cannot be exported.")
        parts = []
        for root, schema in clauses:
            if schema is True:
                continue
            # A cross-property constraint cannot be projected onto one public
            # field independently. Keep it private rather than widen the schema.
            if schema is False or set(schema) - {"type", "properties", "required", "additionalProperties"} - _ANNOTATIONS:
                parts = []
                break
            value = _property_schema(schema, name)
            part = _public_property(value, root, public_defs, set())
            if part is None:
                parts = []
                break
            if part is not True:
                parts.append(part)
            if name in schema.get("required", []):
                required.add(name)
        if len(parts) > 1 and all(
            isinstance(part, dict) and set(part) == {"type", "enum"} and part["type"] == "string" for part in parts
        ):
            values = [v for v in parts[0]["enum"] if all(v in part["enum"] for part in parts[1:])]
            properties[name] = {"type": "string", "enum": values} if values else False
        elif parts:
            properties[name] = parts[0] if len(parts) == 1 else {"allOf": parts}
    result = {"type": "object", "properties": properties, "additionalProperties": False}
    if required.intersection(properties):
        result["required"] = sorted(required.intersection(properties))
    return result
