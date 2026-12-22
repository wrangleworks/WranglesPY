"""Shared fixtures for integration tests."""
from copy import deepcopy
from datetime import datetime
import os

import pytest
from wrangles import ai_config, data


def pytest_addoption(parser):
    parser.addoption(
        "--dev-model-api", action="store_true", default=False,
        help="Run temporary-model integration tests against the VPN-only dev Core API",
    )


@pytest.fixture
def dev_model_api(request, monkeypatch):
    """Use dev identity and Core for a temporary model's entire lifecycle."""
    from wrangles import auth, config

    if not request.config.getoption("--dev-model-api"):
        pytest.skip("requires --dev-model-api and VPN access to dev Core/SSO")
    user, password = os.getenv("WRANGLES_DEV_USER"), os.getenv("WRANGLES_DEV_PASSWORD")
    if not user or not password:
        pytest.skip("requires WRANGLES_DEV_USER and WRANGLES_DEV_PASSWORD")

    monkeypatch.setattr(config, "api_host", "https://internal-api.wrangle.works")
    monkeypatch.setattr(config, "api_user", user)
    monkeypatch.setattr(config, "api_password", password)
    monkeypatch.setattr(config.keycloak, "host", "https://sso-dev.wrangle.works")
    monkeypatch.setattr(config.keycloak, "realm", "wrwx")
    monkeypatch.setattr(config.keycloak, "client_id", "services")
    # Never reuse a production access/refresh token with dev SSO. Register all
    # cache fields with monkeypatch so a dev login cannot leak into later tests.
    monkeypatch.setattr(auth, "_access_token", None)
    monkeypatch.setattr(auth, "_access_token_expiry", datetime.min)
    monkeypatch.setattr(auth, "refresh_token", None)
    return config.api_host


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
