"""Offline configuration contracts; no provider requests or credentials."""
import copy

import pytest
import yaml

from wrangles import ai_config


@pytest.fixture(autouse=True)
def isolate_config(monkeypatch):
    monkeypatch.delenv("WRANGLES_AI_CONFIG", raising=False)
    ai_config.clear_cache()
    yield
    ai_config.clear_cache()


def use_config(config, monkeypatch, tmp_path):
    path = tmp_path / "ai.yml"
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    monkeypatch.setenv("WRANGLES_AI_CONFIG", str(path))
    ai_config.clear_cache()
    return path


def test_packaged_operation_defaults_and_model_lifecycle():
    config = ai_config.load()
    assert config["version"] == 5
    luna = config["providers"]["openai"]["models"]["gpt-6-luna"]
    assert luna["status"] == "active"
    assert luna["parameter_schema"]["properties"]["reasoning"]["enum"] == ["none", "low", "medium", "high", "xhigh", "max"]
    extraction = ai_config.resolve("extract.ai")
    generation = ai_config.resolve("generate.ai")
    assert extraction["model"] == "gpt-6-luna"
    assert generation["model"] == ai_config.resolve("generate.ai", role="test")["model"] == "gpt-6.1-terra"
    global_default = ai_config.resolve("generate.ai", role="global")
    assert (global_default["model"], global_default["reasoning"]) == ("gpt-6.2-sol", {"effort": "low"})
    assert extraction["reasoning"] == {"effort": "none"}
    assert generation["reasoning"] == {"effort": "none"}
    assert generation["strict"] is True
    assert generation["recipe_strict"] is False
    assert extraction["request_timeout_seconds"] == 12
    assert extraction["cache"]["ttl_seconds"] == 3600
    assert ai_config.resolve("embeddings")["model"] == "text-embedding-3-small"
    retrieval = ai_config.resolve("search.retrieve_link_content")
    assert retrieval["model"] == "gemini-3.5-flash"
    assert retrieval["thinking_level"] == "minimal"
    assert retrieval["request_timeout_seconds"] == 10
    assert retrieval["retries"] == 0
    for operation, definition in config["operations"].items():
        if "actions" in definition:
            continue
        explicit_model = "facebook/bart-large-cnn" if config["operations"][operation].get("requires_model") else None
        assert ai_config.resolve(operation, model=explicit_model)["retries"] == (0 if operation == "search.retrieve_link_content" else 1)
    assert config["providers"]["anthropic"]["models"] == {}


@pytest.mark.parametrize("operation", ["ai.choose", "ai.score", "ai.true_false", "ai.answers"])
def test_openrouter_defaults_are_provider_local_and_cache_stays_off(operation):
    policy = ai_config.resolve(operation, provider="openrouter")
    assert policy["model"] == "microsoft/microsoft-decision-1"
    assert policy["protocol"] == "decisions"
    assert policy["endpoints"] == {"decisions": "https://openrouter.ai/api/alpha/decisions"}
    assert policy["cache"]["enabled"] is False
    assert ai_config.resolve(operation)["provider"] == "typesafe"
    assert ai_config.resolve(operation)["model"] == "jev-1.13.0"


def test_routed_models_cannot_shadow_each_other(monkeypatch, tmp_path):
    config = ai_config.load()
    routed = config["providers"]["microsoft"]["models"]["microsoft-decision-1"]
    config["providers"]["openrouter"]["models"] = {routed["routed_via"]["request_model"]: {"date_added": "2026_12_01", "date_updated": "2026_12_02", "status": "active"}}
    use_config(config, monkeypatch, tmp_path)
    with pytest.raises(ValueError, match="Duplicate request model"):
        ai_config.load()


def test_routed_default_is_unambiguous_across_model_owners(monkeypatch, tmp_path):
    config = ai_config.load()
    config["providers"]["openrouter"]["models"] = {
        "second-choice": {"date_added": "2026_12_01", "date_updated": "2026_12_02", "status": "active", "default_for": ["ai.choose"]},
    }
    use_config(config, monkeypatch, tmp_path)
    with pytest.raises(ValueError, match="Multiple default models"):
        ai_config.resolve("ai.choose", provider="openrouter")


def test_catalog_metadata_is_separate_from_request_defaults():
    config = ai_config.load()
    provider = config["providers"]["openai"]
    assert provider["models"]["gpt-6-luna"]["applications"] == ["data_extraction", "description_writing"]
    assert provider["models"]["gpt-6-sol"]["applications"] == ["reasoning", "agents"]
    assert provider["models"]["text-embedding-3-large"]["default_for"] == []
    assert provider["documentation"]["model_cards"].startswith("https://")
    policy = ai_config.resolve("extract.ai")
    assert "model_cards" not in policy["endpoints"]
    assert "applications" not in policy
    assert "documentation" not in policy


@pytest.mark.parametrize("operation", ["ai.choose", "ai.score", "ai.true_false", "ai.answers"])
def test_typesafe_operations_resolve_independent_packaged_defaults(operation):
    policy = ai_config.resolve(operation)
    assert policy["provider"] == "typesafe"
    assert policy["protocol"] == "systemone"
    assert policy["model"] == "jev-1.13.0"
    assert policy["endpoints"] == {"systemone": "https://api.typesafe.ai/v1/systemone"}
    assert policy["default_concurrency"] == 10
    assert policy["request_timeout_seconds"] == 30
    assert policy["retries"] == 1
    assert policy["cache"] == {
        "enabled": False, "ttl_seconds": 3600, "max_entries": 512,
        "max_value_bytes": 65536, "single_flight": True, "log_every": 0,
    }
    assert "reasoning" not in policy
    assert "text" not in policy
    for role in ("global", "test"):
        with pytest.raises(ValueError, match="cannot select"):
            ai_config.resolve(operation, role=role)


@pytest.mark.parametrize("operation", ["ai.choose", "ai.score", "ai.true_false", "ai.answers"])
def test_typesafe_requires_a_registered_model(operation):
    with pytest.raises(ValueError, match="Unknown model 'jev-custom'"):
        ai_config.resolve(operation, provider=" TYPESAFE ", model="jev-custom")
    with pytest.raises(ValueError, match="No AI provider"):
        ai_config.resolve(operation, provider="unconfigured", model="jev-custom")
    with pytest.raises(ValueError, match="specify model explicitly"):
        ai_config.resolve(operation, provider="openai")


def test_typesafe_custom_model_defaults_are_provider_local(monkeypatch, tmp_path):
    operation = "ai.score"
    config = ai_config.load()
    config["providers"]["typesafe"]["models"]["jev-1.13.0"]["default_for"].remove(operation)
    config["providers"]["typesafe"]["models"]["jev-custom-task"] = {
        "date_added": "2026_12_01", "date_updated": "2026_12_02", "status": "active", "default_for": [operation],
    }
    config["providers"]["typesafe"]["apis"]["systemone"]["endpoint"] = "https://custom.example/systemone"
    use_config(config, monkeypatch, tmp_path)
    assert ai_config.resolve(operation)["model"] == "jev-custom-task"
    assert ai_config.resolve("ai.choose")["model"] == "jev-1.13.0"
    assert ai_config.resolve("extract.ai")["model"] == "gpt-6-luna"
    assert ai_config.resolve(operation)["endpoints"]["systemone"] == "https://custom.example/systemone"


def test_catalog_has_no_legacy_questions_operation_or_model_role():
    config = ai_config.load()
    assert "ai.questions" not in config["operations"]
    for model in config["providers"]["typesafe"]["models"].values():
        assert "ai.questions" not in model.get("default_for", [])
    with pytest.raises(ValueError, match="No AI operation"):
        ai_config.resolve("ai.questions")


@pytest.mark.parametrize("operation", ["ai.choose", "ai.score", "ai.true_false"])
def test_missing_model_operation_is_unavailable(monkeypatch, tmp_path, operation):
    config = ai_config.load()
    del config["operations"][operation]
    for provider in config["providers"].values():
        for model in provider.get("models", {}).values():
            model["default_for"] = [role for role in model.get("default_for", []) if role != operation]
    use_config(config, monkeypatch, tmp_path)
    with pytest.raises(ValueError, match="No AI operation"):
        ai_config.resolve(operation)


def test_generic_task_operation_requires_explicit_model():
    with pytest.raises(ValueError, match="requires an explicit model"):
        ai_config.resolve("huggingface")
    with pytest.raises(ValueError, match="Unknown model"):
        ai_config.resolve("huggingface", model="Org/task-model")
    policy = ai_config.resolve("huggingface", model="Facebook/bart-large-cnn")
    assert policy["model"] == "Facebook/bart-large-cnn"
    assert policy["endpoints"]["hf_inference"] == "https://router.huggingface.co/hf-inference/models"


@pytest.mark.parametrize("catalog_prefix", ["", "models/"])
@pytest.mark.parametrize("caller_prefix", ["", "models/"])
def test_google_model_spellings_share_defaults_and_preserve_explicit_model(
    monkeypatch, tmp_path, catalog_prefix, caller_prefix,
):
    config = ai_config.load()
    config["providers"]["google"]["models"] = {
        catalog_prefix + "gemini-alias-test": {
            "date_added": "2026_12_01", "date_updated": "2026_12_02", "status": "active", "default_for": ["search.retrieve_link_content"],
            "defaults": {"temperature": 0.17},
        },
    }
    use_config(config, monkeypatch, tmp_path)
    requested_model = caller_prefix + "gemini-alias-test"
    resolved = ai_config.resolve("search.retrieve_link_content", model=requested_model)
    assert resolved["model"] == requested_model
    assert resolved["temperature"] == 0.17
    assert ai_config.model_defaults(requested_model, provider="google") == {"temperature": 0.17}


def test_google_duplicate_catalog_spellings_are_rejected(monkeypatch, tmp_path):
    config = ai_config.load()
    models = config["providers"]["google"]["models"]
    models["gemini-alias-test"] = {"date_added": "2026_12_01", "date_updated": "2026_12_02", "status": "active", "defaults": {"temperature": 0.17}}
    models["models/gemini-alias-test"] = {"date_added": "2026_12_01", "date_updated": "2026_12_02", "status": "active", "defaults": {"temperature": 0.8}}
    use_config(config, monkeypatch, tmp_path)
    with pytest.raises(ValueError, match="Duplicate Google model aliases"):
        ai_config.load()


@pytest.mark.parametrize("applications", ["embeddings", False, None, ["embeddings", ""], ["embeddings", 3]])
def test_invalid_applications_metadata_is_rejected(monkeypatch, tmp_path, applications):
    config = ai_config.load()
    config["providers"]["jina"]["models"]["jina-embeddings-v5-omni-small"]["applications"] = applications
    use_config(config, monkeypatch, tmp_path)
    with pytest.raises(ValueError, match="applications"):
        ai_config.load()


def test_singular_application_metadata_has_migration_error(monkeypatch, tmp_path):
    config = ai_config.load()
    config["providers"]["openai"]["models"]["gpt-6-luna"]["application"] = "extraction"
    use_config(config, monkeypatch, tmp_path)
    with pytest.raises(ValueError, match="renamed to applications"):
        ai_config.load()


@pytest.mark.parametrize("applications", [[], ["data_extraction", "description writing"]])
def test_applications_accepts_lists_including_spaces(monkeypatch, tmp_path, applications):
    config = ai_config.load()
    config["providers"]["openai"]["models"]["gpt-6-luna"]["applications"] = applications
    use_config(config, monkeypatch, tmp_path)
    assert ai_config.load()["providers"]["openai"]["models"]["gpt-6-luna"]["applications"] == applications


@pytest.mark.parametrize("provider,model", [
    ("openai", "gpt-5.4-mini"),
    ("openai", "gpt-6-sol"),
    ("google", "models/deprecated-gemini"),
])
def test_deprecated_catalog_models_warn_only_when_called(monkeypatch, tmp_path, caplog, provider, model):
    config = ai_config.load()
    config["providers"]["google"]["models"]["deprecated-gemini"] = {"date_added": "2026_12_01", "date_updated": "2026_12_02", "status": "deprecated"}
    use_config(config, monkeypatch, tmp_path)
    operation = "extract.ai" if provider == "openai" else "search.retrieve_link_content"
    assert ai_config.resolve(operation, model=model)["model"] == model
    assert not caplog.records
    ai_config.warn_if_deprecated(model, provider)
    assert len(caplog.records) == 1
    assert caplog.records[0].levelname == "WARNING"
    assert "deprecated" in caplog.text
    assert provider in caplog.text and model in caplog.text


def test_active_snapshot_override_and_unlisted_models_do_not_warn(monkeypatch, tmp_path, caplog):
    config = ai_config.load()
    config["providers"]["openai"]["models"]["gpt-4o-2024-08-06"] = {"date_added": "2026_12_01", "date_updated": "2026_12_02", "status": "active"}
    use_config(config, monkeypatch, tmp_path)
    for model in ("gpt-6-luna", "gpt-4o-2024-08-06", "unlisted-model"):
        ai_config.warn_if_deprecated(model)
    assert not caplog.records


def test_custom_catalog_is_authoritative_for_deprecation(monkeypatch, tmp_path, caplog):
    config = ai_config.load()
    del config["providers"]["openai"]["models"]["gpt-4o"]
    use_config(config, monkeypatch, tmp_path)
    ai_config.warn_if_deprecated("gpt-4o")
    assert not caplog.records


def test_deprecated_default_roles_remain_usable(monkeypatch, tmp_path, caplog):
    config = ai_config.load()
    for action in config["callers"]["wranglesxl"]["operations"]["extract.ai"]["actions"].values():
        del action["saved_model_replacements"]
    for name in ("gpt-6-luna", "gpt-6.1-terra"):
        config["providers"]["openai"]["models"][name]["status"] = "deprecated"
    use_config(config, monkeypatch, tmp_path)
    for operation, role in (("extract.ai", None), ("generate.ai", None), ("generate.ai", "test")):
        assert ai_config.resolve(operation, role=role)["model"] == ("gpt-6-luna" if operation == "extract.ai" else "gpt-6.1-terra")
    assert not caplog.records  # Only execution emits the warning.


@pytest.mark.parametrize("documentation", [[], {"model_cards": ""}, {"model_cards": False}])
def test_invalid_documentation_metadata_is_rejected(monkeypatch, tmp_path, documentation):
    config = ai_config.load()
    config["providers"]["google"]["documentation"] = documentation
    use_config(config, monkeypatch, tmp_path)
    with pytest.raises(ValueError, match="documentation"):
        ai_config.load()


def test_explicit_and_operation_defaults_have_documented_precedence(monkeypatch, tmp_path):
    config = ai_config.load()
    models = config["providers"]["openai"]["models"]
    models["gpt-6.1-terra"]["default_for"].remove("test")
    models["configured-extract"] = {
        "date_added": "2026_12_01", "date_updated": "2026_12_02", "status": "active", "apis": ["responses"],
        "defaults": {"reasoning": {"effort": "high", "summary": "auto"}},
        "parameter_schema": {"properties": {"reasoning": {"enum": ["high", "low"]}}},
    }
    models["configured-test"] = {"date_added": "2026_12_01", "date_updated": "2026_12_02", "status": "active", "default_for": ["test"]}
    config["callers"]["wranglespy"]["operations"]["extract.ai"]["actions"]["run"]["default_selection"]["model"] = "configured-extract"
    config["operations"]["extract.ai"]["actions"]["run"]["defaults"]["reasoning"] = {"effort": "low"}
    use_config(config, monkeypatch, tmp_path)
    policy = ai_config.resolve("extract.ai")
    assert policy["model"] == "configured-extract"
    assert policy["reasoning"] == {"effort": "low", "summary": "auto"}
    assert ai_config.resolve("generate.ai", role="test")["model"] == "configured-test"
    assert ai_config.resolve("extract.ai", model="gpt-6.2-astra")["model"] == "gpt-6.2-astra"
    with pytest.raises(ValueError, match="cannot select"):
        ai_config.resolve("extract.ai", role="test")


def test_global_fallback_does_not_replace_embedding_or_retrieval_roles(monkeypatch, tmp_path):
    config = ai_config.load()
    config["providers"]["openai"]["models"]["gpt-6.1-terra"]["default_for"].remove("generate.ai")
    use_config(config, monkeypatch, tmp_path)
    assert ai_config.resolve("extract.ai")["model"] == "gpt-6-luna"
    assert ai_config.resolve("generate.ai")["model"] == "gpt-6.2-sol"
    for operation in ("embeddings", "search.retrieve_link_content"):
        for role in ("test", "global"):
            with pytest.raises(ValueError, match="cannot select"):
                ai_config.resolve(operation, role=role)
    with pytest.raises(ValueError, match="specify model explicitly"):
        ai_config.resolve("embeddings", provider="jina")


def test_caller_can_select_a_configured_jina_default(monkeypatch, tmp_path):
    config = ai_config.load()
    config["providers"]["jina"]["models"]["custom-jina-model"] = {
        "date_added": "2026_12_01", "date_updated": "2026_12_02", "status": "active", "apis": ["embeddings"],
        "defaults": {"dimensions": 64},
    }
    config["callers"]["wranglespy"]["operations"]["embeddings"]["actions"]["run"]["default_selection"].update(provider="jina", model="custom-jina-model")
    use_config(config, monkeypatch, tmp_path)
    assert ai_config.resolve("embeddings")["model"] == "custom-jina-model"
    jina = ai_config.resolve("embeddings", provider="jina")
    assert jina["model"] == "custom-jina-model"
    assert jina["dimensions"] == 64
    assert jina["endpoints"]["embeddings"] == "https://api.jina.ai/v1/embeddings"


def test_custom_model_and_endpoint_are_preserved(monkeypatch, tmp_path):
    config = ai_config.load()
    config["providers"]["openai"]["apis"]["responses"]["endpoint"] = "https://custom.example/responses"
    use_config(config, monkeypatch, tmp_path)
    with pytest.raises(ValueError, match="Unknown model"):
        ai_config.resolve("extract.ai", model="unlisted-model")
    policy = ai_config.resolve("extract.ai", model="gpt-6.1-terra")
    assert policy["model"] == "gpt-6.1-terra"
    assert policy["endpoints"]["responses"] == "https://custom.example/responses"
    assert policy["default_concurrency"] == 32
    assert policy["reasoning"] == {"effort": "none"}
    assert policy["text"] == {"verbosity": "low"}


def test_snapshot_inherits_model_options_with_exact_overrides(monkeypatch, tmp_path):
    config = ai_config.load()
    models = config["providers"]["openai"]["models"]
    models["gpt-6-luna-2026-09-25"] = {
        "date_added": "2026_12_01", "date_updated": "2026_12_02", "status": "active", "default_for": [],
        "defaults": {"reasoning": {"effort": "high"}},
        "parameter_schema": {"properties": {"reasoning": {"enum": ["low", "high"]}}},
    }
    use_config(config, monkeypatch, tmp_path)
    policy = ai_config.resolve("extract.ai", model="gpt-6-luna-2026-09-25")
    assert policy["reasoning"] == {"effort": "high"}
    assert policy["text"]["verbosity"] == "low"
    assert ai_config.model_capabilities(policy["model"])["reasoning_none"] is False
    with pytest.raises(ValueError, match="Unknown model"):
        ai_config.resolve("extract.ai", model="gpt-6-luna-2026-09-26")


def test_legacy_chat_defaults_do_not_leak_into_responses():
    assert ai_config.model_defaults("gpt-4o", protocol="chat_completions") == {"temperature": 0.2}
    assert ai_config.model_defaults("gpt-4o-mini-2024-07-18", protocol="chat_completions") == {}
    assert ai_config.model_defaults("gpt-4o", protocol="responses") == {}
    with pytest.raises(ValueError, match="retired"):
        ai_config.resolve("extract.ai", model="gpt-4o")


def test_replacement_uses_its_own_models(monkeypatch, tmp_path):
    config = ai_config.load()
    models = config["providers"]["openai"]["models"]
    models["replacement"] = models.pop("gpt-6-luna")
    config["operations"]["notes"]["actions"]["summarize"]["compatible_apis"][0]["models"] = ["replacement"]
    for caller in config["callers"].values():
        for action in caller["operations"]["extract.ai"]["actions"].values():
            action["default_selection"]["model"] = "replacement"
            if "models" in action:
                action["models"] = ["replacement", "gpt-6.1-terra"]
    use_config(config, monkeypatch, tmp_path)
    assert ai_config.resolve("extract.ai")["model"] == "replacement"
    assert ai_config.model_capabilities("gpt-6-luna") == {}


def test_results_are_defensive_and_edits_reload_after_clear_cache(monkeypatch, tmp_path):
    config = ai_config.load()
    path = use_config(config, monkeypatch, tmp_path)
    policy = ai_config.extract_ai()
    policy["cache"]["enabled"] = False
    policy["endpoints"]["responses"] = "modified"
    assert ai_config.extract_ai()["cache"]["enabled"] is True
    config["operations"]["extract.ai"]["actions"]["run"]["defaults"]["retries"] = 3
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    assert ai_config.extract_ai()["retries"] == 1
    ai_config.clear_cache()
    assert ai_config.extract_ai()["retries"] == 3


def test_inherited_snapshot_defaults_are_validated(monkeypatch, tmp_path):
    config = ai_config.load()
    config["providers"]["openai"]["models"]["gpt-6-luna-2026-09-25"] = {
        "date_added": "2026_12_01", "date_updated": "2026_12_02", "status": "active", "defaults": {"reasoning": {"effort": "invalid"}},
    }
    use_config(config, monkeypatch, tmp_path)
    with pytest.raises(ValueError, match="must be one of"):
        ai_config.load()


@pytest.mark.parametrize("mutation,match", [
    (lambda c: c.update(version=True), "unsupported version"),
    (lambda c: c.update(providers=[]), "providers"),
    (lambda c: c["providers"]["openai"].update(models=[]), "models"),
    (lambda c: c["providers"].update(OpenAI={"models": {}}), "Provider names must be lowercase"),
    (lambda c: c["providers"]["openai"]["models"]["gpt-6-luna"].update(status=[]), "status"),
    (lambda c: c["providers"]["openai"]["models"]["gpt-6.1-terra"].update(status="retired"), "cannot hold default roles"),
    (lambda c: c["providers"]["openai"]["models"]["gpt-6.2-astra"].update(default_for=["global"]), "Duplicate default role"),
    (lambda c: c["providers"]["openai"]["models"]["gpt-4o"].update(default_for="global"), "list of non-empty roles"),
    (lambda c: c["providers"]["openai"]["models"]["gpt-6.2-astra"].update(default_for=["extrcat.ai"]), "unknown default role"),
    (lambda c: c["providers"]["openai"]["models"]["gpt-6-luna"]["parameter_schema"]["properties"]["reasoning"].update(enum=True), "Invalid Draft"),
    (lambda c: c["providers"]["openai"]["models"]["gpt-6-luna"]["parameter_schema"]["properties"]["reasoning"].update(enum=[True]), "string choices"),
    (lambda c: c["providers"]["openai"]["models"]["gpt-6-luna"]["defaults"]["reasoning"].update(effort="invalid"), "must be one of"),
    (lambda c: c["operations"]["generate.ai"]["defaults"].update(reasoning={"effort": "invalid"}), "must be one of"),
    (lambda c: c["operations"]["generate.ai"]["defaults"].update(reasoning="low"), "reasoning must be an object"),
    (lambda c: c["operations"]["extract.ai"]["actions"]["run"]["defaults"].update(default_concurrency=True), "must be an integer"),
    (lambda c: c["operations"]["extract.ai"]["actions"]["run"]["defaults"].update(request_timeout_seconds=float("nan")), "positive finite"),
    (lambda c: c["operations"]["extract.ai"]["actions"]["run"]["defaults"]["cache"].update(enabled="true"), "must be true or false"),
    (lambda c: c["operations"]["embeddings"]["actions"]["run"]["compatible_apis"][0].update(provider="missing"), "Unsupported embeddings interface"),
])
def test_invalid_configs_fail_before_request_resolution(monkeypatch, tmp_path, mutation, match):
    config = copy.deepcopy(ai_config.load())
    mutation(config)
    use_config(config, monkeypatch, tmp_path)
    with pytest.raises(ValueError, match=match):
        ai_config.load()
