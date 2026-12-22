"""Shared fixtures for integration tests."""
from copy import deepcopy
from datetime import datetime
from uuid import uuid4
from time import monotonic, sleep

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
    if not config.api_user or not config.api_password:
        pytest.skip("requires WRANGLES_USER and WRANGLES_PASSWORD or wrangles.authenticate()")

    monkeypatch.setattr(config, "api_host", "https://internal-api.wrangle.works")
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
def dev_model_ready(dev_model_api):
    """Wait for processed content, optionally requiring an updated value."""
    def wait(model_id, *, matches=None, timeout=120, interval=1):
        deadline = monotonic() + timeout
        reason = "model is not ready"
        while True:
            try:
                metadata = data.model(model_id)
            except (data.AuthenticationError, data.AuthorizationError):
                raise
            except RuntimeError:
                reason = "model metadata is unavailable"
            else:
                status = str(metadata.get("status", "")).casefold()
                if status in {"error", "failed"}:
                    raise RuntimeError(f"Dev model {model_id} entered {status} state")
                reason = f"model status is {status or 'unknown'}"
                if status == "ready":
                    try:
                        content = data.model_content(model_id)
                    except (data.AuthenticationError, data.AuthorizationError):
                        raise
                    except RuntimeError:
                        reason = "processed content is unavailable"
                    else:
                        if (isinstance(content, dict)
                                and isinstance(content.get("Columns"), list)
                                and isinstance(content.get("Data"), list)
                                and (matches is None or matches(content))):
                            return content
                        reason = "processed content does not match the expected value"
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError(f"Dev model {model_id} not ready within {timeout}s: {reason}")
            sleep(min(interval, remaining))

    return wait


@pytest.fixture
def dev_model_factory(dev_model_api, dev_model_ready, request):
    """Create seeded dev models; attempt every registered cleanup on teardown."""
    import wrangles

    def create(family, content, *, variant=None, settings=None):
        name = f"Pytest {family} {uuid4().hex}"
        content = deepcopy(content)
        if family == "lookup":
            options = deepcopy(settings or {})
            if variant is not None:
                options["variant"] = variant
            response = wrangles.train.lookup(content, name=name, settings=options)
        elif family == "extract":
            response = wrangles.train.extract(content, name=name, variant=variant)
        elif family in {"classify", "standardize"}:
            response = getattr(wrangles.train, family)(content, name=name)
        else:
            raise ValueError(f"Unsupported test model family: {family}")
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise AssertionError("Model creation returned no model ID")
        model_id = next((payload.get(key) for key in ("model_id", "id", "modelId", "model")
                         if isinstance(payload.get(key), str) and payload[key]), None)
        if model_id is None:
            raise AssertionError("Model creation returned no model ID")
        # Separate finalizers keep deleting other models even if one delete fails.
        request.addfinalizer(lambda: wrangles.train.delete(model_id))
        dev_model_ready(model_id)
        return model_id

    return create


@pytest.fixture
def dev_classify_model(dev_model_factory):
    return dev_model_factory("classify", [
        ["rice", "Grains", ""], ["milk", "Dairy", ""], ["beef", "Meat", ""],
    ])


@pytest.fixture
def dev_extract_model(dev_model_factory):
    return dev_model_factory("extract", [
        ["Rachel", "Rachel", ""], ["Dolores", "Dolores", ""], ["TARS", "TARS", ""],
    ])


@pytest.fixture
def dev_extract_ai_model(dev_model_factory):
    return dev_model_factory("extract", {
        "Columns": ["Find", "Type"], "Data": [["Finish", "string"]],
    }, variant="extract-ai")


@pytest.fixture
def dev_standardize_model(dev_model_factory):
    return dev_model_factory("standardize", [
        ["ASAP", "As Soon As Possible", ""], ["ETA", "Estimated Time of Arrival", ""],
    ])


@pytest.fixture
def dev_lookup_model(dev_model_factory):
    return dev_model_factory("lookup", {
        "Columns": ["Key", "Value"],
        "Data": [["Rachel", "Blade Runner"], ["Dolores", "Westworld"], ["TARS", "Interstellar"]],
    })


@pytest.fixture
def dev_single_lookup_model(dev_model_factory):
    return dev_model_factory("lookup", {"Columns": ["Key", "Value"], "Data": [["Rachel", "Blade Runner"]]})


@pytest.fixture
def dev_semantic_lookup_model(dev_model_factory):
    return dev_model_factory("lookup", {
        "Columns": ["Not Key", "Not Value"], "Data": [["Rachel", "Blade Runner"]],
    }, variant="embedding", settings={
        "MatchingColumns": ["Not Key"], "embeddings_columns": ["Not Key"],
    })


@pytest.fixture
def dev_embedding_lookup_model(dev_model_factory):
    return dev_model_factory("lookup", {
        "Columns": ["Value", "Description"], "Data": [["Blade Runner", "Movie 1"]],
    }, variant="embedding", settings={"embeddings_columns": ["Description"]})


@pytest.fixture
def dev_city_lookup_model(dev_model_factory):
    return dev_model_factory("lookup", {
        "Columns": ["City", "Country", "Code", "Currency"],
        "Data": [["London", "UK", "LON", "GBP"], ["Paris", "France", "PAR", "EUR"],
                 ["Seattle", "USA", "SEA", "USD"], ["Portland", "USA", "PDX", "USD"]],
    }, variant="embedding", settings={"MatchingColumns": ["City"], "embeddings_columns": ["City"]})


@pytest.fixture
def dev_city_country_model(dev_model_factory):
    return dev_model_factory("lookup", {
        "Columns": ["City", "Country"], "Data": [["A", "X"], ["B", "Y"]],
    }, variant="embedding", settings={"MatchingColumns": ["City"], "embeddings_columns": ["City"]})


@pytest.fixture
def dev_key_city_model(dev_model_factory):
    return dev_model_factory("lookup", {
        "Columns": ["Key", "City"], "Data": [["Alice", "London"], ["Charlie", "Paris"]],
    })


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
