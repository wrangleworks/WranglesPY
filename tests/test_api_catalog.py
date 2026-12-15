"""Credential-free ExAPI Catalog, caller resolution and HTTP contracts."""

from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import socket
import sys
from urllib.parse import parse_qs, urlsplit

import pandas as pd
import pytest
import requests
import yaml
from jsonschema import Draft202012Validator

import wrangles
from wrangles import ai_cache, ai_config, api_config
from wrangles.api_config.catalog import main as generate


DECISIONS = "ai.decisions"
SEARCH = "search.ai_mode"
TRANSLATE = "translate"
ACTION = "run"
MICROSOFT = {"provider": "microsoft", "api": "decisions", "model": "microsoft-decision-1"}
JEV = {"provider": "typesafe", "api": "systemone", "model": "jev-1.13.0"}
AI_MODE = {"provider": "serpapi", "api": "google_ai_mode"}
DEEPL = {"provider": "deepl", "api": "translate"}
LOOKUP_EMBEDDING = {"provider": "openai", "api": "embeddings", "model": "text-embedding-3-small"}
NOTES_WRITER = {"provider": "openai", "api": "responses", "model": "gpt-6.2-sol"}
QUESTIONS = {"fit": {"type": "choose", "instructions": "Which part?",
                     "criteria": {"belt": "A belt", "pump": "A pump"}}}


def action(config, operation, caller="wranglespy"):
    return config["callers"][caller]["operations"][operation]["actions"][ACTION]


@pytest.fixture(params=["wranglespy", "wranglesxl"])
def caller(request):
    with api_config.caller_context(request.param):
        yield request.param


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    monkeypatch.delenv("WRANGLES_AI_CONFIG", raising=False)
    for key in os.environ.copy():
        if key.startswith("WRANGLES_AI_CACHE_"):
            monkeypatch.delenv(key)
    monkeypatch.setattr(wrangles.auth, "get_applied_permission_group", lambda: None)
    real_connect = socket.socket.connect

    def connect_local(sock, address):
        # The multiprocessing forkserver starts workers over a local Unix socket.
        if sock.family == getattr(socket, "AF_UNIX", None):
            return real_connect(sock, address)
        pytest.fail("Unexpected network request")

    monkeypatch.setattr(socket.socket, "connect", connect_local)
    for provider in ("TYPESAFE", "OPENROUTER", "SERPAPI"):
        monkeypatch.setenv(provider + "_API_KEY", "offline-" + provider.lower())
    ai_config.clear_cache()
    ai_cache.clear()
    yield
    ai_config.clear_cache()
    ai_cache.clear()


@pytest.fixture
def replace(tmp_path, monkeypatch):
    def install(config):
        path = tmp_path / "internal-deployment-name.yml"
        path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
        monkeypatch.setenv("WRANGLES_AI_CONFIG", str(path))
        ai_config.clear_cache()
        return path
    return install


@pytest.fixture
def network(monkeypatch):
    calls = []

    def send(session, request, **kwargs):
        url = urlsplit(request.url)
        response = requests.Response()
        response.status_code, response.encoding = 200, "utf-8"
        if request.method == "POST":
            body = json.loads(request.body)
            calls.append((url.netloc + url.path, body, request.headers["Authorization"], kwargs["timeout"]))
            response.headers["Content-Type"] = "application/json"
            answer = {"type": "choice", "choice": "belt", "confidence": 0.763,
                      "probabilities": {"belt": 0.812, "pump": 0.188}}
            response._content = json.dumps({"model": body["model"], "answers": {"fit": answer},
                                            "usage": {"input_tokens": 12}}).encode()
        else:
            assert request.method == "GET"
            params = {k: values[0] for k, values in parse_qs(url.query).items()}
            assert params.pop("api_key") == "offline-serpapi"
            calls.append((url.netloc + url.path, params))
            response.headers["Content-Type"] = "text/markdown"
            response._content = b"---\nsearch_metadata:\n  status: Success\n---\nAnswer"
        return response

    monkeypatch.setattr(requests.Session, "send", send)
    return calls


def test_translate_catalog_matches_python_and_recipe_gateway_requests(monkeypatch, caller):
    snapshot = api_config.load_snapshot()
    cell = action(api_config.export_catalog(snapshot), TRANSLATE, caller)
    schema = {"type": "object", "required": ["target_language"], "additionalProperties": False,
              "properties": {"target_language": {"type": "string"}, "source_language": {"type": "string"}}}
    assert snapshot.config["providers"]["deepl"]["apis"]["translate"]["parameter_schema"] == schema
    api_lifecycle = {"status": "active", "date_added": "2026_11_29", "date_updated": "2026_11_29"}
    assert cell == {"default_selection": DEEPL, "choices": [
        {**DEEPL, "status": "active", "lifecycle": {"api": api_lifecycle}, "defaults": {}, "parameter_schema": schema}
    ]}
    calls = []
    monkeypatch.setattr(wrangles.auth, "get_access_token", lambda: "offline-wrangles")
    monkeypatch.setattr(wrangles.config, "api_host", "https://gateway.example")

    def send(session, request, **kwargs):
        url = urlsplit(request.url)
        assert (request.method, url.netloc, url.path) == ("POST", "gateway.example", "/wrangles/translate")
        assert request.headers["Authorization"] == "Bearer offline-wrangles"
        texts = json.loads(request.body)
        calls.append(({key: values[0] for key, values in parse_qs(url.query).items()}, texts))
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps(texts).encode()
        return response

    monkeypatch.setattr(requests.Session, "send", send)
    assert wrangles.translate("HOLA", target_language="German", source_language="Spanish", case="lower") == "hola"
    assert wrangles.translate(["one", "two"], "DE") == ["one", "two"]
    recipe = {"wrangles": [{TRANSLATE: {"input": "words", "output": "result", "target_language": "German"}}]}
    frame = wrangles.recipe.run(recipe, dataframe=pd.DataFrame({"words": ["three"]}))
    assert frame["result"].tolist() == ["three"]
    query = {**DEEPL, "responseFormat": "array", "targetLanguage": "DE"}
    assert calls == [({**query, "sourceLanguage": "ES"}, ["hola"]),
                     ({**query, "sourceLanguage": "AUTO"}, ["one", "two"]),
                     ({**query, "sourceLanguage": "AUTO"}, ["three"])]


def test_translate_replacement_controls_availability_before_gateway(replace):
    config = api_config.load_snapshot().config
    del config["callers"]["wranglespy"]["operations"][TRANSLATE]
    replace(config)
    assert TRANSLATE not in api_config.export_catalog()["callers"]["wranglespy"]["operations"]
    with pytest.raises(ValueError, match="No API selection"):
        wrangles.translate("Hello", target_language="DE")


def test_translate_keeps_endpoints_and_credentials_with_the_service(replace):
    config = api_config.load_snapshot().config
    with pytest.raises(ValueError, match="Reserved"):
        wrangles.translate("Hello", target_language="DE", key_id="example")
    binding, = config["operations"][TRANSLATE]["actions"]["run"]["compatible_apis"]
    binding["key_id"] = "example"
    replace(config)
    with pytest.raises(ValueError, match="fixed key_id"):
        api_config.export_catalog()
    del binding["key_id"]
    config["providers"]["deepl"]["apis"]["translate"]["endpoint"] = "https://example.invalid"
    replace(config)
    with pytest.raises(ValueError, match="owns the DeepL endpoint"):
        wrangles.translate("Hello", target_language="DE")


def test_packaged_decision_choices_match_post_and_output(network, caller):
    catalog = api_config.export_catalog()
    assert catalog["schema_version"] == catalog["configuration"]["version"] == 5
    cell = action(catalog, DECISIONS, caller)
    assert cell["default_selection"] == JEV
    assert [c["provider"] for c in cell["choices"]] == ["typesafe", "microsoft"]
    assert cell["choices"][1]["routed_via"] == {"provider": "openrouter", "api": "decisions"}
    assert all(c["defaults"]["cache"] == {"enabled": False} for c in cell["choices"])
    direct = wrangles.ai.decisions("part", QUESTIONS)
    frame = wrangles.recipe.run({"wrangles": [{DECISIONS: {
        "input": "part", "questions": QUESTIONS, "provider": "microsoft", "decimals": 0,
    }}]}, dataframe=pd.DataFrame({"part": ["item"]}))
    assert direct["fit"] == {"choice": "belt", "confidence": 0.76, "probabilities": {"belt": 0.81, "pump": 0.19}}
    assert frame["fit_confidence"].tolist() == [1.0]
    assert frame.at[0, "fit_probabilities"] == {"belt": 1.0, "pump": 0.0}
    assert [(url, body["model"], key, timeout) for url, body, key, timeout in network] == [
        ("api.typesafe.ai/v1/systemone", JEV["model"], "Bearer offline-typesafe", 30),
        ("openrouter.ai/api/alpha/decisions", "microsoft/microsoft-decision-1", "Bearer offline-openrouter", 30),
    ]
    assert all(set(body) == {"state", "questions", "model"} for _, body, _, _ in network)
    assert all(body["questions"]["fit"]["type"] == "choice" for _, body, _, _ in network)


def test_replacement_changes_default_route_alternative_settings_and_alias_cache(replace, network):
    config = api_config.load_snapshot().config
    operation = config["operations"][DECISIONS]["actions"][ACTION]
    del operation["defaults"]["request_timeout_seconds"]
    config["providers"]["typesafe"]["apis"]["systemone"]["defaults"] = {"request_timeout_seconds": 12}
    router = config["providers"]["openrouter"]["apis"]["decisions"]
    router.update(endpoint="https://decisions.example/alpha", defaults={"request_timeout_seconds": 8})
    model = config["providers"]["microsoft"]["models"][MICROSOFT["model"]]
    model["routed_via"]["request_model"] = "Microsoft/Custom-Deployment"
    model["defaults"] = {"request_timeout_seconds": 4}
    action(config, DECISIONS).update(default_selection=MICROSOFT, defaults={"cache": {"enabled": True}, "retries": 0})
    path = replace(config)
    catalog = api_config.export_catalog()
    assert catalog["configuration"] == {"version": 5, "source": "replacement", "revision": sha256(path.read_bytes()).hexdigest()}
    assert catalog["schema_version"] == config["version"]
    assert catalog["package_version"] == version("wrangles")
    cell = action(catalog, DECISIONS)
    assert cell["default_selection"] == {**MICROSOFT, "routed_via": {"provider": "openrouter", "api": "decisions"}}
    assert [c["defaults"]["request_timeout_seconds"] for c in cell["choices"]] == [12, 4]
    choice = api_config.resolve(DECISIONS, overrides={"decimals": 0, "cache": {"enabled": False}})
    assert {k: choice.provenance[k] for k in ("selection", "request_timeout_seconds", "retries", "decimals", "cache.enabled")} == {
        "selection": "caller", "request_timeout_seconds": "model", "retries": "caller", "decimals": "explicit", "cache.enabled": "explicit",
    }
    wrangles.ai.answers("part", QUESTIONS)
    wrangles.ai.decisions("part", QUESTIONS, provider="openrouter", protocol="decisions", model="Microsoft/Custom-Deployment")
    wrangles.ai.decisions("part", QUESTIONS, provider="microsoft", model="MICROSOFT-DECISION-1")
    assert len(network) == 1
    url, body, key, timeout = network[0]
    assert (url, body["model"], key, timeout) == ("decisions.example/alpha", "Microsoft/Custom-Deployment", "Bearer offline-openrouter", 4)
    with pytest.raises(ValueError, match="Unknown model"):
        wrangles.ai.decisions("part", QUESTIONS, provider="openrouter", model="microsoft/custom-deployment")
    wrangles.ai.decisions("part", QUESTIONS, cache=False, retries=0, decimals=0)
    assert len(network) == 2


@pytest.mark.parametrize("replacement", [False, True])
def test_search_cell_matches_direct_and_recipe_get(replacement, replace, network, caller):
    if replacement:
        config = api_config.load_snapshot().config
        endpoint = config["providers"]["serpapi"]["apis"]["google_ai_mode"]
        endpoint.update(endpoint="https://search.example/custom", defaults={"parameters": {"language": "fr"}})
        action(config, SEARCH, caller)["defaults"] = {"include_raw_response": True, "default_concurrency": 1}
        replace(config)
    cell = action(api_config.export_catalog(), SEARCH, caller)
    assert cell["default_selection"] == AI_MODE
    item, = cell["choices"]
    assert "model" not in item
    assert item["defaults"].get("parameters", {}) == ({"hl": "fr"} if replacement else {})
    first = wrangles.search.ai_mode("part")
    assert ("raw_response" in first["ai_mode_metadata"]) is replacement
    recipe = {"wrangles": [{SEARCH: {"queries": "query", "id": "id", "output": ["answer", "meta"],
                                      "country": "us", "language": "de", "device": "desktop", "include_raw_response": False}}]}
    frame = wrangles.recipe.run(recipe, dataframe=pd.DataFrame({"query": ["belt"], "id": [7]}))
    assert frame.at[0, "answer"] == "Answer" and "raw_response" not in frame.at[0, "meta"]
    url = "search.example/custom" if replacement else "serpapi.com/search"
    fixed = {"engine": "google_ai_mode", "output": "md"}
    assert network == [(url, {**fixed, **item["defaults"].get("parameters", {}), "q": "part"}),
                       (url, {**fixed, "hl": "de", "gl": "us", "device": "desktop", "q": "belt"})]
    wrangles.search.ai_mode("actual", engine="google", q="discarded")
    assert network[-1][1]["engine"] == "google_ai_mode" and network[-1][1]["q"] == "actual"
    wrangles.search.ai_mode("part", language=None)
    assert "hl" not in network[-1][1]
    for invalid in ({"num": 5}, {"output": "json"}, {"caller": "wranglesxl"}, {"api_key": "wrong-place"},
                    {"request_timeout_seconds": 4}):
        with pytest.raises(ValueError):
            wrangles.search.ai_mode("unused", **invalid)
    assert len(network) == 4


def test_validation_and_offline_public_projection(replace):
    config = api_config.load_snapshot().config
    api = config["providers"]["serpapi"]["apis"]["google_ai_mode"]
    api.update(public_parameters=["hl", "device", "internal"], public_definitions=["Locale"], parameter_schema={
        "type": "object", "required": ["hl"], "additionalProperties": True,
        "$defs": {"Locale": {"type": "string", "enum": ["fr", "de"], "examples": ["private-example"]},
                  "Internal": {"const": "private-constant"}},
        "properties": {"hl": {"$ref": "#/$defs/Locale", "description": "private-description", "default": "fr"},
                       "device": {"type": "string"}, "internal": {"$ref": "#/$defs/Internal"}},
    })
    action(config, SEARCH)["parameter_schema"] = {"allOf": [
        {"properties": {"device": {"enum": ["mobile"]}}}, {"properties": {"hl": {"minLength": 2}}}]}
    replace(config)
    catalog = api_config.export_catalog()
    item, = action(catalog, SEARCH)["choices"]
    schema = item["parameter_schema"]
    assert set(schema["properties"]) == {"hl", "device"} and schema["additionalProperties"] is False
    assert schema["required"] == ["hl"] and "parameters" not in item["defaults"]
    encoded = json.dumps(catalog)
    for private in ("private-", "https://", "internal", "$ref", "$defs", "request_model", "ttl_seconds"):
        assert private not in encoded
    with pytest.raises(ValueError, match="required"):
        api_config.resolve(SEARCH)
    for params in ({"hl": False}, {"hl": "uk"}, {"hl": "fr", "device": "desktop"}):
        with pytest.raises(ValueError, match="Invalid API parameters"):
            api_config.resolve(SEARCH, parameters=params)
    params = {"language": "fr", "device": "mobile", "another_option": 0}
    resolved = api_config.resolve(SEARCH, parameters=params)
    assert resolved.parameters == {"hl": "fr", "device": "mobile", "another_option": 0}
    assert resolved.provenance["parameters.hl"] == "explicit"
    assert resolved.provenance["fixed_query.output"] == "operation"
    assert resolved.provenance["fixed_query.engine"] == "api"
    api["parameter_schema"]["properties"]["hl"] = {"$ref": "https://private.example/schema"}
    replace(config)
    with pytest.raises(ValueError, match="local JSON pointers"):
        api_config.export_catalog()


def test_partial_object_constraints_and_complete_scalar_defaults(replace):
    config = api_config.load_snapshot().config
    cell = action(config, SEARCH)
    cell["parameter_schema"] = {
        "type": "object", "not": {"required": ["hl", "device"]},
        "properties": {"gl": {"oneOf": [{"type": "string"}, {"const": "xx"}]}},
    }
    replace(config)
    assert api_config.resolve(SEARCH, parameters={"hl": "en"}).parameters == {"hl": "en"}
    with pytest.raises(ValueError, match="Invalid API parameters"):
        api_config.resolve(SEARCH, parameters={"hl": "en", "device": "mobile"})
    cell["defaults"] = {"parameters": {"gl": "xx"}}
    replace(config)
    with pytest.raises(ValueError, match="oneOf"):
        api_config.load_snapshot()


def test_complete_replacement_and_cli_revision_paths(replace, tmp_path, monkeypatch, capsys):
    config = api_config.load_snapshot().config
    del config["callers"]["wranglespy"]["operations"][SEARCH]
    replacement = replace(config)
    output = tmp_path / "catalogs"
    for args in (["--packaged"], ["--config", str(replacement)], []):
        monkeypatch.setattr(sys, "argv", ["wrangles-api-catalog", "--output-dir", str(output), *args])
        generate()
        target = Path(capsys.readouterr().out.strip())
        payload = json.loads(target.read_text(encoding="utf-8"))
        assert payload["schema_version"] == config["version"]
        assert target.name == "external_api_catalog.json"
        assert target.parent.parent == output
        assert target.parent.name == (
            f"v{payload['schema_version']}-{version('wrangles')}-"
            f"{payload['configuration']['source']}-{payload['configuration']['revision']}"
        )
        assert (SEARCH in payload["callers"]["wranglespy"]["operations"]) == (args == ["--packaged"])
    assert len(list(output.glob("*/external_api_catalog.json"))) == 2
    target.write_text("prior artifact", encoding="utf-8")
    with pytest.raises(SystemExit) as collision:
        generate()
    assert collision.value.code != 0 and target.read_text(encoding="utf-8") == "prior artifact"
    with pytest.raises(ValueError, match="No API selection"):
        wrangles.search.ai_mode("query")
    assert api_config.resolve(SEARCH, caller="wranglesxl").choice.selection() == AI_MODE


def test_cli_refreshes_packaged_catalog_and_keeps_replacements_separate(replace, tmp_path, monkeypatch, capsys):
    registry = ai_config.config_path()
    packaged = registry.with_name("external_api_catalog.json")
    config = api_config.load_snapshot().config
    del config["callers"]["wranglespy"]["operations"][SEARCH]
    replace(config)
    output = tmp_path / "review" / packaged.name

    monkeypatch.setattr(sys, "argv", ["wrangles-api-catalog", "--output", str(output)])
    generate()
    assert json.loads(output.read_bytes())["configuration"]["source"] == "replacement"
    monkeypatch.setattr(sys, "argv", ["wrangles-api-catalog", "--packaged", "--output", str(output)])
    generate()
    assert output.read_bytes() == packaged.read_bytes()
    assert capsys.readouterr().out.splitlines() == [str(output), str(output)]

    registry_copy = output.with_name(registry.name)
    registry_copy.write_bytes(registry.read_bytes())
    monkeypatch.setattr(ai_config, "_PACKAGED_CONFIG", registry_copy)
    monkeypatch.setattr(sys, "argv", ["wrangles-api-catalog", "--output", str(output)])
    with pytest.raises(SystemExit, match="2"):
        generate()
    assert packaged.read_bytes() == output.read_bytes()


def test_snapshot_cannot_be_changed_through_returned_values():
    snapshot = api_config.load_snapshot()
    assert ai_config.load() == snapshot.config
    baseline = api_config.export_catalog(snapshot)
    snapshot.config["callers"].clear()
    resolved = api_config.resolve(SEARCH, snapshot=snapshot)
    resolved.api_config["public_parameters"].clear()
    resolved.schemas[0]["properties"].clear()
    assert api_config.export_catalog(snapshot) == baseline
    assert api_config.export_catalog() == baseline
    with pytest.raises(ValueError, match="incompatible"):
        api_config.resolve(DECISIONS, provider="typesafe", model=MICROSOFT["model"])
    with pytest.raises(ValueError):
        api_config.resolve(DECISIONS, provider="microsoft", api="systemone")


def test_packaged_service_actions_have_xl_defaults():
    snapshot = api_config.load_snapshot()
    packaged = api_config.export_catalog(snapshot)["callers"]
    py_operations = packaged["wranglespy"]["operations"]
    assert set(py_operations) == {DECISIONS, SEARCH, TRANSLATE, "extract.ai", "embeddings"}
    assert all(set(operation["actions"]) == {"run"} for operation in py_operations.values())
    assert "key_id" not in json.dumps(packaged)
    xl_operations = packaged["wranglesxl"]["operations"]
    for op, name, selection in (("lookup.semantic", "edit", LOOKUP_EMBEDDING), ("notes", "summarize", NOTES_WRITER)):
        actions = xl_operations[op]["actions"]
        assert set(actions) == {name}
        assert actions[name]["default_selection"] == selection
        choice, = actions[name]["choices"]
        assert choice["model"] == selection["model"]
        resolved = api_config.resolve(op, caller="wranglesxl", action=name, snapshot=snapshot)
        assert resolved.choice.selection() == selection
    summary = xl_operations["notes"]["actions"]["summarize"]
    notes = api_config.resolve("notes", caller="wranglesxl", action="summarize", snapshot=snapshot)
    assert notes.defaults["reasoning"] == summary["choices"][0]["defaults"]["reasoning"] == {"effort": "low"}


def test_every_packaged_choice_resolves_with_its_advertised_defaults(caller):
    snapshot = api_config.load_snapshot()
    operations = api_config.export_catalog(snapshot)["callers"][caller]["operations"]
    for operation, entry in operations.items():
        for action_name, cell in entry["actions"].items():
            for choice in cell["choices"]:
                selection = {key: choice[key] for key in ("provider", "api", "model") if key in choice}
                inputs = {"target_language": "DE"} if operation == TRANSLATE else {}
                resolved = api_config.resolve(operation, action=action_name, snapshot=snapshot,
                                              parameters=inputs, **selection)
                assert resolved.choice.status == choice["status"]
                assert all(choice[key] == value for key, value in resolved.choice.selection().items())
                public = dict(choice["defaults"].get("parameters", {}), **inputs)
                for key, value in choice["defaults"].items():
                    if key == "reasoning":
                        public[key] = value["effort"]
                    elif key == "text":
                        public["verbosity"] = value["verbosity"]
                    elif key == "task":
                        public[key] = value
                if "parameter_schema" in choice:
                    Draft202012Validator(choice["parameter_schema"]).validate(public)
                assert {key: resolved.parameters[key] for key in public} == public


def test_xl_notes_validates_the_reasoning_its_catalog_advertises(replace):
    config = api_config.load_snapshot().config
    cell = config["callers"]["wranglesxl"]["operations"]["notes"]["actions"]["summarize"]
    cell["parameter_schema"] = {
        "required": ["reasoning"], "properties": {"reasoning": {"enum": ["low", "medium"]}},
    }
    replace(config)
    selection = {"caller": "wranglesxl", "action": "summarize"}
    choice, = api_config.export_catalog()["callers"]["wranglesxl"]["operations"]["notes"]["actions"]["summarize"]["choices"]
    assert choice["defaults"] == {"reasoning": {"effort": "low"}}
    assert set(choice["parameter_schema"]["properties"]) == {"reasoning"}
    for options, expected in [({}, "low"), ({"reasoning": "medium"}, "medium")]:
        resolved = api_config.resolve("notes", **selection, parameters=options)
        assert resolved.defaults["reasoning"]["effort"] == resolved.parameters["reasoning"] == expected
    with pytest.raises(ValueError, match="reasoning"):
        api_config.resolve("notes", **selection, parameters={"reasoning": "high"})

    cell["defaults"] = {"parameters": {"reasoning": "high"}}
    replace(config)
    with pytest.raises(ValueError, match="reasoning"):
        api_config.export_catalog()


def test_service_actions_export_only_verified_bindings_for_the_selected_environment(tmp_path):
    snapshot = api_config.load_snapshot()
    for environment in ("dev", "prod"):
        config = snapshot.config
        callers = config["callers"]["wranglespy"]["operations"]
        callers["lookup.semantic"] = {"actions": {"edit": {"default_selection": LOOKUP_EMBEDDING}}}
        callers["notes"] = {"actions": {"summarize": {"default_selection": NOTES_WRITER}}}
        key_id = "key_example_" + environment
        config["operations"]["lookup.semantic"]["actions"]["edit"]["compatible_apis"][0]["key_id"] = key_id
        path = tmp_path / (environment + ".yml")
        path.write_text(yaml.safe_dump(config), encoding="utf-8")
        deployed = api_config.load_snapshot(path)
        catalog = api_config.export_catalog(deployed)
        operations = catalog["callers"]["wranglespy"]["operations"]
        edited = operations["lookup.semantic"]["actions"]["edit"]
        assert edited["default_selection"] == LOOKUP_EMBEDDING
        item, = edited["choices"]
        assert item["lifecycle"]["model"]["status"] == "active"
        assert {key: value for key, value in item.items() if key != "lifecycle"} == {
            **LOOKUP_EMBEDDING, "status": "active", "defaults": {}, "key_id": key_id,
        }
        summary = operations["notes"]["actions"]["summarize"]
        assert summary["default_selection"] == NOTES_WRITER
        assert summary["choices"][0]["defaults"]["reasoning"] == {"effort": "low"}
        assert "key_id" not in summary["choices"][0]
        for view in catalog["callers"].values():
            assert view["operations"]["lookup.semantic"]["actions"]["edit"] == edited
            assert json.dumps(view).count(key_id) == 1
        assert deployed.revision == sha256(path.read_bytes()).hexdigest()
        for op, name, selection in (("lookup.semantic", "edit", LOOKUP_EMBEDDING), ("notes", "summarize", NOTES_WRITER)):
            resolved = api_config.resolve(op, action=name, snapshot=deployed)
            assert resolved.choice.selection() == selection
            assert "key_id" not in resolved.parameters and "key_id" not in resolved.defaults
        with pytest.raises(ValueError, match="Reserved"):
            api_config.resolve("lookup.semantic", action="edit", snapshot=deployed, parameters={"key_id": "overridden"})
        assert api_config.resolve(SEARCH, snapshot=deployed).parameters == {}
    assert "key_id" not in json.dumps(api_config.export_catalog(snapshot))


def test_packaged_registry_declares_provisioning_for_every_provider_binding():
    snapshot = api_config.load_snapshot()
    service = {"service": "aws_secrets_manager"}
    shared = {**service, "customer": "wrangles_secrets"}
    for operation, entry in snapshot.config["operations"].items():
        if "actions" not in entry:
            assert entry["credential_sources"] == shared, operation
            continue
        for name, policy in entry["actions"].items():
            service_only = (operation, name) in {("lookup.semantic", "edit"), ("notes", "summarize")}
            for binding in policy["compatible_apis"]:
                assert binding["credential_sources"] == (service if service_only else shared), (operation, name)
    assert "credential_sources" not in json.dumps(api_config.export_catalog(snapshot))
    assert ai_config.load() == snapshot.config


@pytest.mark.parametrize("operation", ["extract.ai", SEARCH])
@pytest.mark.parametrize("sources", [
    {}, {"service": "github_secrets"}, {"service": "wrangles_secrets"},
    {"customer": "aws_secrets_manager"}, {"service": "aws_secrets_manager", "secret_ref": "example"},
])
def test_reject_invalid_credential_sources(replace, operation, sources):
    config = api_config.load_snapshot().config
    entry = config["operations"][operation]
    binding = entry["actions"]["run"]["compatible_apis"][0]
    binding["credential_sources"] = sources
    replace(config)
    with pytest.raises(ValueError, match="credential_sources"):
        api_config.load_snapshot()


def test_service_owned_action_rejects_customer_key_without_caller_selection(replace):
    config = api_config.load_snapshot().config
    del config["callers"]["wranglesxl"]["operations"]["notes"]
    binding = config["operations"]["notes"]["actions"]["summarize"]["compatible_apis"][0]
    binding["credential_sources"]["customer"] = "wrangles_secrets"
    replace(config)
    with pytest.raises(ValueError, match="service-managed"):
        api_config.load_snapshot()


@pytest.mark.parametrize("operation", ["extract.ai", "notes"])
def test_provisioning_cannot_be_supplied_in_runtime_defaults(replace, operation):
    config = api_config.load_snapshot().config
    entry = config["operations"][operation]
    policy = entry["actions"]["summarize" if operation == "notes" else "run"]
    policy.setdefault("defaults", {}).setdefault("parameters", {})["credential_sources"] = {"service": "github_secrets"}
    replace(config)
    with pytest.raises(ValueError, match="defaults"):
        api_config.load_snapshot()


def test_fixed_key_id_requires_a_declared_service_credential(replace):
    config = api_config.load_snapshot().config
    binding = config["operations"][SEARCH]["actions"]["run"]["compatible_apis"][0]
    binding["key_id"] = "example-billing-id"
    replace(config)
    with pytest.raises(ValueError, match="fixed key_id"):
        api_config.export_catalog()
    del binding["credential_sources"]
    replace(config)
    with pytest.raises(ValueError, match="compatible_apis"):
        api_config.export_catalog()


def test_key_id_is_metadata_only_on_the_matching_transport_choice(replace, network):
    config = api_config.load_snapshot().config
    routes = config["operations"][DECISIONS]["actions"]["run"]["compatible_apis"]
    router = next(route for route in routes if route["provider"] == "openrouter")
    router["credential_sources"] = {"service": "aws_secrets_manager"}
    router["key_id"] = "example-router-billing-id"
    replace(config)
    cell = action(api_config.export_catalog(), DECISIONS)
    direct, routed = cell["choices"]
    assert "key_id" not in direct and "key_id" not in cell["default_selection"]
    assert routed["provider"] == "microsoft" and routed["key_id"] == router["key_id"]
    assert "key_id" not in routed["defaults"]
    wrangles.ai.decisions("part", QUESTIONS, provider="microsoft")
    assert set(network[0][1]) == {"state", "questions", "model"}
    with pytest.raises(ValueError, match="Reserved"):
        wrangles.search.ai_mode("part", key_id="cannot-override")
    with pytest.raises(ValueError, match="Reserved"):
        wrangles.search.ai_mode("part", credential_sources={"service": "aws_secrets_manager"})
    assert len(network) == 1


@pytest.mark.parametrize("bad_id", [None, "", 12, "not public", "sk-example", "${SECRET}",
                                    "OPENAI_API_KEY", "arn:aws:secretsmanager:example"])
def test_reject_invalid_public_key_id_even_for_unassigned_actions(replace, bad_id):
    config = api_config.load_snapshot().config
    del config["callers"]["wranglesxl"]["operations"]["lookup.semantic"]
    binding = config["operations"]["lookup.semantic"]["actions"]["edit"]["compatible_apis"][0]
    binding["key_id"] = bad_id
    replace(config)
    with pytest.raises(ValueError, match="key_id"):
        api_config.export_catalog()


def test_reject_ambiguous_and_misplaced_key_ids(replace):
    config = api_config.load_snapshot().config
    policy = config["operations"]["lookup.semantic"]["actions"]["edit"]
    binding, = policy["compatible_apis"]
    policy["compatible_apis"].append({**binding, "key_id": "key_example"})
    replace(config)
    with pytest.raises(ValueError, match="Duplicate provider/API"):
        api_config.export_catalog()
    policy["compatible_apis"].pop()
    policy["fixed_query"] = {"key_id": "key_example"}
    replace(config)
    with pytest.raises(ValueError, match="fixed query"):
        api_config.export_catalog()
    del policy["fixed_query"]
    action(config, SEARCH)["default_selection"]["key_id"] = "key_example"
    replace(config)
    with pytest.raises(ValueError, match="default_selection"):
        api_config.export_catalog()


@pytest.mark.parametrize("version", [1, 2, 3, 4, 6, None, True, 5.0])
def test_all_readers_reject_unsupported_registry_versions(replace, tmp_path, monkeypatch, version):
    config = api_config.load_snapshot().config
    config["version"] = version
    source = replace(config)
    output = tmp_path / "catalogs"
    monkeypatch.setattr(sys, "argv", ["wrangles-api-catalog", "--config", str(source), "--output-dir", str(output)])
    for reader in (ai_config.load, api_config.load_snapshot, api_config.export_catalog, generate):
        with pytest.raises(ValueError, match="unsupported version.*Expected 5"):
            reader()
    assert not output.exists()


def test_action_names_are_used_as_written():
    with pytest.raises(ValueError, match="No API selection"):
        api_config.resolve(DECISIONS, action="wrangle.execute")


@pytest.mark.parametrize(("operation", "old", "invalid"), [
    (DECISIONS, "run", "wrangle.execute"), (SEARCH, "run", "fly"),
    ("lookup.semantic", "edit", "index.build"), ("notes", "summarize", "edit"),
])
def test_rejects_unsupported_action_names(replace, operation, old, invalid):
    config = api_config.load_snapshot().config
    actions = config["operations"][operation]["actions"]
    actions[invalid] = actions.pop(old)
    replace(config)
    with pytest.raises(ValueError, match="actions"):
        api_config.load_snapshot()


def test_omitted_decision_action_is_unavailable_without_disabling_search(replace):
    config = api_config.load_snapshot().config
    config["callers"]["wranglespy"]["operations"][DECISIONS]["actions"].clear()
    replace(config)
    assert set(api_config.export_catalog()["callers"]["wranglespy"]["operations"]) == {SEARCH, TRANSLATE, "extract.ai", "embeddings"}
    assert api_config.resolve(SEARCH).choice.selection() == AI_MODE
    with pytest.raises(ValueError, match="No API selection"):
        api_config.resolve("ai.answers")


@pytest.mark.parametrize("change", ["route", "engine", "output", "selection", "setting", "unsupported_caller"])
def test_invalid_registry_fails_before_execution(change, replace):
    config = api_config.load_snapshot().config
    if change == "route":
        config["providers"]["microsoft"]["models"][MICROSOFT["model"]]["routed_via"]["api"] = "systemone"
    elif change == "engine":
        config["providers"]["serpapi"]["apis"]["google_ai_mode"]["fixed_query"]["engine"] = "google"
    elif change == "output":
        config["operations"][SEARCH]["actions"][ACTION]["fixed_query"] = {"output": "json"}
    elif change == "selection":
        del action(config, DECISIONS)["default_selection"]["model"]
    elif change == "setting":
        action(config, SEARCH)["defaults"] = {"retries": 2}
    else:
        config["callers"]["unknown"] = config["callers"]["wranglespy"]
    replace(config)
    with pytest.raises(ValueError):
        api_config.export_catalog()

def test_extraction_and_embedding_choices_have_separate_public_views(replace):
    config = api_config.load_snapshot().config
    models = config["providers"]["openai"]["models"]
    models["gpt-6-sol"]["defaults"]["reasoning"]["summary"] = "private-summary"
    models["gpt-6-sol"]["parameter_schema"] = {
        "type": "object", "description": "private-description",
        "$defs": {"internal": {"const": "private-value"}},
        "properties": {**models["gpt-6-sol"]["parameter_schema"]["properties"],
                       "internal": {"$ref": "#/$defs/internal", "examples": ["private-example"]}},
    }
    models["gpt-6-luna-2026-11-01"] = {"date_added": "2026_12_01", "date_updated": "2026_12_02", "status": "deprecated", "defaults": {"text": {"verbosity": "high"}}}
    models["retired-language-model"] = {"date_added": "2026_12_01", "date_updated": "2026_12_02", "status": "retired", "apis": ["responses"]}
    replace(config)
    snapshot = api_config.load_snapshot()
    catalog = api_config.export_catalog(snapshot)
    assert catalog["configuration"]["version"] == catalog["schema_version"] == 5
    serialized = json.dumps(catalog)
    for private in ("private-", "ttl_seconds", "instructions", "api.openai.com", "$ref", "credential_sources"):
        assert private not in serialized
    for caller, actions in (("wranglespy", ("run",)), ("wranglesxl", ("run", "edit"))):
        operations = catalog["callers"][caller]["operations"]
        assert set(operations["extract.ai"]["actions"]) == set(actions)
        for name in actions:
            cell = operations["extract.ai"]["actions"][name]
            assert cell["default_selection"] == {"provider": "openai", "api": "responses", "model": "gpt-6-luna"}
            options = {c["model"]: c for c in cell["choices"] if c["api"] == "responses"}
            assert all(c["api"] == "responses" for c in cell["choices"])
            assert {"gpt-4o", "gpt-4o-mini", "retired-language-model"}.isdisjoint(options)
            if caller == "wranglesxl":
                assert set(options) == {"gpt-6-luna", "gpt-6.1-terra"}
                for item in options.values():
                    assert item["parameter_schema"]["properties"]["reasoning"] == {"type": "string", "enum": ["none", "low"]}
                assert cell["saved_model_replacements"] == {"gpt-6-sol": "gpt-6.1-terra"}
            else:
                assert options["gpt-6-sol"]["status"] == options["gpt-5.4-mini"]["status"] == "deprecated"
                assert options["gpt-6-sol"]["parameter_schema"]["properties"]["reasoning"]["enum"] == [
                    "none", "low", "medium", "high", "xhigh", "max",
                ]
                assert options["gpt-6-luna-2026-11-01"]["defaults"]["text"] == {"verbosity": "high"}
            assert all("embedding" not in model for model in options)
        embeddings = operations["embeddings"]["actions"]["run"]
        assert embeddings["default_selection"]["model"] == "text-embedding-3-small"
        choices = {choice["model"]: choice for choice in embeddings["choices"]}
        assert set(choices) == {"text-embedding-3-small", "text-embedding-3-large", "jina-embeddings-v3", "jina-embeddings-v5-omni-small"}
        jina = choices["jina-embeddings-v5-omni-small"]
        assert jina["defaults"]["task"] == "text-matching"
        assert jina["parameter_schema"]["properties"]["task"]["enum"] == [
            "retrieval.query", "retrieval.passage", "text-matching", "clustering", "classification",
        ]
    for wrong in ("text-embedding-3-large", "jina-embeddings-v5-omni-small"):
        with pytest.raises(ValueError, match="incompatible"):
            api_config.resolve("extract.ai", model=wrong)


def test_saved_and_explicit_model_and_reasoning_provenance():
    saved = {"model": "gpt-6-sol", "reasoning": {"effort": "low"}}
    inherited = api_config.resolve("extract.ai", saved=saved)
    assert inherited.choice.model == "gpt-6-sol"
    assert inherited.provenance["model"] == inherited.provenance["reasoning.effort"] == "saved"
    explicit = api_config.resolve("extract.ai", model="gpt-6-luna", saved=saved,
                                  overrides={"reasoning": {"effort": "none"}, "store": False, "retries": 0})
    assert explicit.provenance["model"] == explicit.provenance["reasoning.effort"] == "explicit"
    assert explicit.defaults["store"] is False and explicit.defaults["retries"] == 0
    assert saved == {"model": "gpt-6-sol", "reasoning": {"effort": "low"}}
    assert api_config.resolve("extract.ai").provenance["model"] == "caller"
    nested = api_config.resolve("extract.ai", saved=saved, overrides={"reasoning": {"summary": "auto"}})
    assert nested.defaults["reasoning"] == {"effort": "low", "summary": "auto"}
    assert nested.provenance["reasoning.effort"] == "saved"


@pytest.mark.parametrize("group,name", [("apis", "responses"), ("models", "gpt-6-luna")])
@pytest.mark.parametrize("field,value", [
    ("date_added", 20261201), ("date_added", "2026_02_30"), ("date_updated", "2025_12_01"),
    ("date_updated", "2026-12-02"),
])
def test_lifecycle_dates_must_be_quoted_calendar_dates_in_order(replace, group, name, field, value):
    config = ai_config.load()
    config["providers"]["openai"][group][name][field] = value
    replace(config)
    with pytest.raises(ValueError, match=field):
        api_config.load_snapshot()


def test_retiring_an_api_removes_its_action_without_disabling_other_operations(replace):
    config = ai_config.load()
    config["providers"]["deepl"]["apis"]["translate"]["status"] = "retired"
    replace(config)
    catalog = api_config.export_catalog()
    assert TRANSLATE not in catalog["callers"]["wranglespy"]["operations"]
    assert action(catalog, SEARCH)["choices"]
    with pytest.raises(ValueError, match="deepl/translate is retired"):
        wrangles.translate("Hello", target_language="DE")


def test_deprecated_api_and_model_warn_once_for_a_batched_decision(replace, network, caplog):
    config = ai_config.load()
    provider = config["providers"]["typesafe"]
    provider["apis"]["systemone"]["status"] = provider["models"][JEV["model"]]["status"] = "deprecated"
    replace(config)
    choice = action(api_config.export_catalog(), DECISIONS)["choices"][0]
    assert choice["status"] == choice["lifecycle"]["api"]["status"] == choice["lifecycle"]["model"]["status"] == "deprecated"
    wrangles.ai.decisions(["one", "two"], QUESTIONS, cache=False)
    assert len(network) == 2
    warnings = [record.message for record in caplog.records if "deprecated status" in record.message]
    assert len(warnings) == 1
    assert JEV["model"] in warnings[0] and "typesafe/systemone" in warnings[0]


def test_xl_saved_sol_must_migrate_to_terra_when_edited():
    saved = {"model": " GpT-6-Sol ", "reasoning": {"effort": "high"}}
    def select(action, **options):
        return api_config.resolve("extract.ai", caller="wranglesxl", action=action, **options)
    run = select("run", saved=saved)
    assert (run.choice.model, run.defaults["reasoning"]["effort"]) == ("gpt-6-sol", "high")
    for action_name in ("run", "edit"):
        with pytest.raises(ValueError, match="unavailable"):
            select(action_name, model="gpt-6-sol")
        for model in ("gpt-6-luna", "gpt-6.1-terra"):
            with pytest.raises(ValueError, match="reasoning"):
                select(action_name, model=model, overrides={"reasoning": {"effort": "high"}})
    for proposed in (None, "gpt-6-sol", "gpt-6-luna"):
        with pytest.raises(ValueError, match="Select gpt-6.1-terra"):
            select("edit", saved=saved, model=proposed)
    edited = select("edit", saved=saved, model="GPT-6.1-TERRA", overrides={"reasoning": {"effort": "low"}})
    assert edited.choice.model == "gpt-6.1-terra"


def test_packaged_py_models_expose_lifecycle_dates_efforts_and_replacements():
    options = {item["model"]: item for item in action(api_config.export_catalog(), "extract.ai")["choices"]}
    for old, new in (("gpt-6-sol", "gpt-6.2-sol"), ("gpt-6-astra", "gpt-6.2-astra")):
        assert options[old]["lifecycle"]["model"]["replacement"] == new
        assert options[old]["status"] == "deprecated"
        item = options[new]
        assert item["lifecycle"]["model"] == {"status": "active", "date_added": "2026_12_02", "date_updated": "2026_12_02"}
        assert item["defaults"]["reasoning"] == {"effort": "low"}
        assert item["parameter_schema"]["properties"]["reasoning"]["enum"] == ["low", "medium", "high", "xhigh", "max"]


def test_pruning_a_retired_entry_keeps_its_id_blocked(replace):
    config = ai_config.load()
    del config["providers"]["openai"]["models"]["gpt-4o-mini"]
    replace(config)
    assert "gpt-4o-mini" not in json.dumps(api_config.export_catalog())
    with pytest.raises(ValueError, match="Unknown model 'gpt-4o-mini'"):
        api_config.resolve("extract.ai", saved={"model": "gpt-4o-mini"})


def test_missing_extraction_action_is_unavailable_in_its_caller_context(replace):
    config = api_config.load_snapshot().config
    del config["callers"]["wranglesxl"]["operations"]["extract.ai"]["actions"]["run"]
    replace(config)
    with api_config.caller_context("wranglesxl"):
        with pytest.raises(ValueError, match="wranglesxl/extract.ai/run"):
            api_config.resolve("extract.ai")
        assert api_config.resolve("extract.ai", action="edit").choice.model == "gpt-6-luna"
    assert api_config.resolve("extract.ai").choice.model == "gpt-6-luna"


def worker_model(registry_file, operation):
    snapshot = api_config.load_snapshot(registry_file)
    return api_config.resolve(operation, snapshot=snapshot).choice.model


@pytest.mark.parametrize(("wrangle", "options"), [
    ("batch", {"threads": 1, "batch_size": 1}),
    ("concurrent", {"max_concurrency": 1}),
])
def test_process_wrangles_use_the_originating_callers_model(tmp_path, wrangle, options):
    config = api_config.load_snapshot().config
    xl_run = config["callers"]["wranglesxl"]["operations"]["extract.ai"]["actions"]["run"]
    xl_run["default_selection"]["model"] = "gpt-6.1-terra"
    registry = tmp_path / "registry.yml"
    registry.write_text(yaml.safe_dump(config), encoding="utf-8")
    step = {"custom.worker_model": {"registry_file": str(registry), "operation": "extract.ai", "output": "model"}}
    recipe = {"wrangles": [{wrangle: {**options, "use_multiprocessing": True, "wrangles": [step]}}]}

    with api_config.caller_context("wranglesxl"):
        result = wrangles.recipe.run(recipe, dataframe=pd.DataFrame({"row": [1, 2]}), functions=worker_model,
                                     variables={"applied_permission_group": None, "caller": "wranglespy"})
    assert result["model"].tolist() == ["gpt-6.1-terra", "gpt-6.1-terra"]
    assert worker_model(registry, "extract.ai") == "gpt-6-luna"


@pytest.mark.parametrize(("connector", "use_processes"), [("concurrent", True), ("matrix", True), ("matrix", False)])
def test_connector_workers_honor_missing_xl_action(connector, use_processes, replace):
    config = api_config.load_snapshot().config
    del config["callers"]["wranglesxl"]["operations"][DECISIONS]
    registry = replace(config)
    step = {"custom.worker_model": {"registry_file": str(registry), "operation": DECISIONS}}
    run = getattr(wrangles.connectors, connector).run
    variables = {"applied_permission_group": [None] if connector == "matrix" else None}

    assert api_config.resolve(DECISIONS).choice.model == JEV["model"]
    with api_config.caller_context("wranglesxl"), pytest.raises(ValueError, match=r"wranglesxl/ai\.decisions/run"):
        run(run=[step], max_concurrency=1, use_multiprocessing=use_processes,
            functions=worker_model, variables=variables)


def test_model_schema_references_are_validated_locally_and_private_choices_stay_private(replace):
    config = api_config.load_snapshot().config
    model = config["providers"]["openai"]["models"]["gpt-6-sol"]
    model["parameter_schema"] = {
        "$defs": {"efforts": {"enum": ["none", "low", "high"], "description": "private source"},
                  "internalVerbosity": {"enum": ["low", "medium"]}},
        "properties": {"reasoning": {"allOf": [{"$ref": "#/$defs/efforts"}, {"not": {"const": "high"}}]},
                       "verbosity": {"$ref": "#/$defs/internalVerbosity"}},
    }
    config["providers"]["openai"]["apis"]["responses"]["public_definitions"] = ["efforts"]
    replace(config)
    assert ai_config.model_supported_values("gpt-6-sol")["reasoning.effort"] == ["none", "low"]
    choice = next(c for c in action(api_config.export_catalog(), "extract.ai")["choices"]
                  if c["api"] == "responses" and c["model"] == "gpt-6-sol")
    assert "reasoning" in choice["parameter_schema"]["properties"]
    assert "verbosity" not in choice["parameter_schema"]["properties"]
    assert "text" not in choice["defaults"]
    assert not any(name in json.dumps(choice) for name in ("private source", "$ref", "internalVerbosity"))


def test_closed_model_schema_honors_named_and_pattern_properties(replace):
    config = api_config.load_snapshot().config
    model = config["providers"]["openai"]["models"]["gpt-6-sol"]
    model["parameter_schema"] = {
        "properties": {"reasoning": {"enum": ["none", "high"]}},
        "patternProperties": {"^reason": {"not": {"const": "high"}}, "^verb": {"const": "low"}},
        "additionalProperties": False,
    }
    replace(config)
    assert ai_config.model_supported_values("gpt-6-sol") == {
        "reasoning.effort": ["none"], "text.verbosity": ["low"], "task": [],
    }


def test_dated_selection_uses_its_only_compatible_protocol(replace):
    config = api_config.load_snapshot().config
    openai = config["providers"]["openai"]
    openai["apis"]["chat_completions"]["status"] = "active"
    openai["models"]["gpt-4o"]["apis"] = ["chat_completions"]
    openai["models"]["gpt-4o-2024-08-06"] = {
        "date_added": "2026_12_01", "date_updated": "2026_12_02", "status": "deprecated",
    }
    replace(config)
    result = api_config.resolve("extract.ai", saved={"model": "gpt-4o-2024-08-06"})
    assert result.choice.api == "chat_completions" and result.choice.status == "deprecated"
    assert result.defaults["temperature"] == 0.2
    with pytest.raises(ValueError, match="incompatible"):
        api_config.resolve("extract.ai", model="gpt-4o-2024-08-06", api="responses")
