"""Shared fixtures for integration tests."""
from copy import deepcopy

import pytest
from wrangles import ai_config, data


@pytest.fixture
def saved_extract_schema_model(monkeypatch):
    """Fetch the real saved schema but select the configured test-role model locally.

    These tests exercise saved definitions and output shapes, not the legacy
    model choice stored in shared test data. Do not write back to that data.
    """
    fetch_model_content = data.model_content

    def model_content(*args, **kwargs):
        content = deepcopy(fetch_model_content(*args, **kwargs))
        settings = content.setdefault("Settings", {})
        # Remove legacy aliases so an old model cannot win during normalization.
        for key in list(settings):
            normalized = "".join(char.lower() for char in key if char.isalnum())
            if normalized in {"gptmodel", "aimodel", "model", "gptmodelname"}:
                del settings[key]
        settings["GPTModel"] = ai_config.resolve("generate.ai", role="test")["model"]
        return content

    monkeypatch.setattr(data, "model_content", model_content)


@pytest.fixture(scope="module")
def legacy_adapter_registry(tmp_path_factory):
    """Exercise both installed HTTP adapters with an explicit replacement Registry."""
    import json
    from wrangles import ai_config, api_config

    config = api_config.load_snapshot(ai_config._PACKAGED_CONFIG).config
    provider = config["providers"]["openai"]
    provider["apis"]["chat_completions"]["status"] = "active"
    provider["models"]["gpt-4o-mini"]["status"] = "active"
    for name in ("future-model", "missing-model", "gpt-6-luna-2026-09-25"):
        provider["models"][name] = {
            "status": "active", "date_added": "2026_12_01", "date_updated": "2026_12_01",
            "apis": ["responses", "chat_completions"],
        }
    path = tmp_path_factory.mktemp("extraction-adapter") / "registry.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


@pytest.fixture
def legacy_extraction_adapter(legacy_adapter_registry, monkeypatch):
    monkeypatch.setenv("WRANGLES_AI_CONFIG", str(legacy_adapter_registry))
