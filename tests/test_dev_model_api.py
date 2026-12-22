"""Offline checks for dev model-test routing and fixture isolation."""
from pathlib import Path

import pytest


pytest_plugins = ["pytester"]
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def suite(pytester, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(ROOT))
    monkeypatch.delenv("WRANGLES_USER", raising=False)
    monkeypatch.delenv("WRANGLES_PASSWORD", raising=False)
    pytester.makeconftest((ROOT / "tests/conftest.py").read_text(encoding="utf-8"))
    return pytester


def test_dev_model_tests_require_explicit_opt_in(suite):
    suite.makepyfile('def test_live(dev_model_api): assert False, "must not run"')
    suite.runpytest_subprocess("-q").assert_outcomes(skipped=1)


def test_dev_model_tests_require_login_credentials(suite):
    suite.makepyfile('def test_live(dev_model_api): assert False, "must not run"')
    result = suite.runpytest_subprocess("-q", "-rs", "--dev-model-api")
    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines(["*requires WRANGLES_USER and WRANGLES_PASSWORD*"])


def test_dev_requests_and_authentication_state_are_isolated(suite, monkeypatch):
    monkeypatch.setenv("WRANGLES_USER", "shared-user")
    monkeypatch.setenv("WRANGLES_PASSWORD", "shared-password")
    suite.makepyfile('''
import json
from datetime import datetime, timedelta
import pytest
import requests
import wrangles
from wrangles import auth, config

auth._access_token = "cached-production-token"
auth._access_token_expiry = datetime.now() + timedelta(hours=1)
auth.refresh_token = "cached-production-refresh"
original = (config.api_host, config.api_user, config.api_password,
            config.keycloak.host, config.keycloak.realm, config.keycloak.client_id,
            auth._access_token, auth._access_token_expiry, auth.refresh_token)

def state():
    return (config.api_host, config.api_user, config.api_password,
            config.keycloak.host, config.keycloak.realm, config.keycloak.client_id,
            auth._access_token, auth._access_token_expiry, auth.refresh_token)

def test_dev_lifecycle(dev_model_api, monkeypatch):
    assert auth._access_token is None
    assert auth.refresh_token is None
    assert auth._access_token_expiry == datetime.min
    assert config.api_user == "shared-user" and config.api_password == "shared-password"
    calls = []
    def request(session, method, url, **kwargs):
        calls.append((method.upper(), url))
        reply = requests.Response()
        reply.status_code = 200
        if url.endswith("/token"):
            assert "username=shared-user" in kwargs["data"]
            assert "password=shared-password" in kwargs["data"]
            body = {"access_token": "dev-token", "expires_in": 3600}
        else:
            assert kwargs["headers"]["Authorization"] == "Bearer dev-token"
            body = {"model_id": "12345678-1234-1234", "Data": [["a", "b", ""]]}
        reply._content = json.dumps(body).encode()
        return reply
    monkeypatch.setattr(requests.Session, "request", request)
    response = wrangles.train.extract([["a", "b", ""]], name="Synthetic dev model")
    model_id = response.json()["model_id"]
    try:
        assert wrangles.data.model_content(model_id)["Data"] == [["a", "b", ""]]
    finally:
        wrangles.train.delete(model_id)
    assert calls == [
        ("POST", "https://sso-dev.wrangle.works/auth/realms/wrwx/protocol/openid-connect/token"),
        ("POST", "https://internal-api.wrangle.works/model/content"),
        ("GET", "https://internal-api.wrangle.works/model/content"),
        ("DELETE", "https://internal-api.wrangle.works/model/delete"),
    ]

def test_state_restored():
    assert state() == original

@pytest.mark.xfail(strict=True, reason="exercise restoration after a test failure")
def test_failed_body(dev_model_api):
    auth._access_token = "failed-dev-token"
    auth._access_token_expiry = datetime.now() + timedelta(hours=1)
    auth.refresh_token = "failed-dev-refresh"
    raise AssertionError("simulated body failure")

def test_state_restored_after_failure():
    assert state() == original
''')
    suite.runpytest_subprocess("-q", "--dev-model-api").assert_outcomes(passed=3, xfailed=1)


def test_seeded_training_cases_use_dev_and_clean_up(suite, monkeypatch):
    """Run real test bodies and SDK serialization against a simulated Core API."""
    monkeypatch.setenv("WRANGLES_USER", "shared-user")
    monkeypatch.setenv("WRANGLES_PASSWORD", "shared-password")
    backend = '''
import copy
import json
from urllib.parse import urlsplit
from uuid import uuid4
import requests
import conftest

@pytest.fixture(autouse=True)
def simulated_core(monkeypatch):
    monkeypatch.setattr(conftest, "sleep", lambda _: None)
    models = {}
    def request(session, method, url, **kwargs):
        parsed = urlsplit(url)
        assert parsed.scheme == "https"
        assert parsed.netloc in {"internal-api.wrangle.works", "sso-dev.wrangle.works"}
        method = method.upper()
        params = kwargs.get("params", {})
        reply = requests.Response()
        reply.status_code = 200
        if parsed.path.endswith("/token"):
            body = {"access_token": "dev-token", "expires_in": 3600}
        else:
            assert kwargs["headers"]["Authorization"] == "Bearer dev-token"
            model_id = params.get("model_id", params.get("id"))
            if method == "POST" and parsed.path == "/model/content":
                model_id = str(uuid4())[:18]
                family = params["type"]
                variant = params.get("variant", "key" if family == "lookup" else "pattern")
                models[model_id] = dict(id=model_id, name=params["name"], purpose=family,
                    variant=variant, type="diy", status="Pending", path="synthetic", batch_size=5000,
                    tags=[], notes="", created_by={}, date_created="2026-01-01",
                    modified_by={}, date_modified="2026-01-01", settings={})
            if method in {"POST", "PUT"} and parsed.path == "/model/content":
                content = copy.deepcopy(kwargs["json"])
                if isinstance(content, list):
                    content = {"Columns": content[0], "Data": content[1:]}
                content.setdefault("Settings", {})
                models[model_id].update(pending_content=content, polls=0, status="Pending")
                reply.status_code = 202
                body = {"model_id": model_id}
            elif method == "GET" and parsed.path == "/model/content":
                body = models[model_id].get("content", {})
                if not body:
                    reply.status_code = 404
            elif method == "GET" and parsed.path == "/model/metadata":
                model = models[model_id]
                if model["status"] == "Pending":
                    model["polls"] += 1
                    if model["polls"] >= 2:
                        model["content"] = model.pop("pending_content")
                        model["status"] = "Ready"
                body = {k: v for k, v in models[model_id].items() if k != "content"}
            elif method == "GET" and parsed.path == "/user/models":
                body = [{k: v for k, v in model.items() if k != "content"} for model in models.values()]
            elif method == "PATCH" and parsed.path == "/model/metadata":
                models[model_id].update(kwargs["json"])
                body = {}
            elif method == "DELETE" and parsed.path == "/model/delete":
                del models[model_id]
                body = {}
            elif method not in {"POST", "PUT"}:
                raise AssertionError((method, parsed.path))
        reply._content = json.dumps(body).encode()
        return reply
    monkeypatch.setattr(requests.Session, "request", request)
    yield
    assert models == {}, "Temporary models must all be cleaned up before leaving dev scope"
'''
    suite.makeconftest((ROOT / "tests/conftest.py").read_text(encoding="utf-8") + backend)
    suite.makepyfile(test_train=(ROOT / "tests/connectors/test_train.py").read_text(encoding="utf-8"))
    suite.runpytest_subprocess("-q", "--dev-model-api", "--maxfail=1").assert_outcomes(passed=94, skipped=5)


def test_factory_attempts_all_cleanups_before_restoring_api(suite, monkeypatch):
    monkeypatch.setenv("WRANGLES_USER", "shared-user")
    monkeypatch.setenv("WRANGLES_PASSWORD", "shared-password")
    suite.makepyfile('''
import json
import pytest
import requests
import wrangles
from wrangles import config

deleted, names = [], []
original_host = config.api_host

@pytest.fixture(autouse=True)
def transport(monkeypatch):
    def create(data, name=None, **kwargs):
        names.append(name)
        data[0][0] = "SDK-side mutation"
        reply = requests.Response()
        reply.status_code = 200
        reply._content = json.dumps({"model_id": str(len(names))}).encode()
        return reply
    def delete(model_id):
        assert config.api_host == "https://internal-api.wrangle.works"
        deleted.append(model_id)
        if model_id == "2":
            raise RuntimeError("simulated cleanup failure")
    monkeypatch.setattr(wrangles.train, "extract", create)
    monkeypatch.setattr(wrangles.train, "delete", delete)
    monkeypatch.setattr(wrangles.data, "model", lambda _: {"status": "Ready"})
    monkeypatch.setattr(wrangles.data, "model_content", lambda _: {"Columns": ["Find"], "Data": [["a"]]})

@pytest.mark.xfail(strict=True, raises=RuntimeError, reason="exercise body failure and teardown")
def test_failed_body(dev_model_factory):
    seed = [["a", "b", ""]]
    assert dev_model_factory("extract", seed) == "1"
    assert dev_model_factory("extract", seed) == "2"
    assert names[0] != names[1]
    assert seed == [["a", "b", ""]]
    raise RuntimeError("simulated body failure")

def test_all_cleanups_attempted():
    assert deleted == ["2", "1"]
    assert config.api_host == original_host
''')
    # An expected teardown failure is still surfaced, after every other cleanup.
    result = suite.runpytest_subprocess("-q", "--dev-model-api")
    result.assert_outcomes(passed=1, xfailed=2)


def test_readiness_retries_stale_content_and_cleans_up_failures(suite, monkeypatch):
    monkeypatch.setenv("WRANGLES_USER", "shared-user")
    monkeypatch.setenv("WRANGLES_PASSWORD", "shared-password")
    suite.makepyfile('''
import json
from unittest.mock import Mock
import pytest
import requests
import conftest
import wrangles
from wrangles import config, data

deleted = []
original_host = config.api_host

@pytest.fixture(autouse=True)
def clock(monkeypatch):
    ticks = [0]
    monkeypatch.setattr(conftest, "monotonic", lambda: ticks[0])
    def sleep(seconds): ticks[0] += seconds
    sleeper = Mock(side_effect=sleep)
    monkeypatch.setattr(conftest, "sleep", sleeper)
    return sleeper

def test_pending_content_and_stale_update(dev_model_ready, monkeypatch, clock):
    metadata = Mock(side_effect=[RuntimeError("metadata temporarily unavailable"),
        *[{"status": status} for status in ["Pending", "Processing", "Ready", "Ready", "Ready"]]])
    old = {"Columns": ["Value"], "Data": [["old"]]}
    new = {"Columns": ["Value"], "Data": [["new"]]}
    content = Mock(side_effect=[RuntimeError("not processed"), old, new])
    monkeypatch.setattr(data, "model", metadata)
    monkeypatch.setattr(data, "model_content", content)
    assert dev_model_ready("id", matches=lambda c: c["Data"] == [["new"]]) == new
    assert metadata.call_count == 6 and content.call_count == 3
    assert clock.call_count == 5

@pytest.mark.parametrize("error", [data.AuthenticationError, data.AuthorizationError])
def test_authentication_errors_fail_fast(dev_model_ready, monkeypatch, clock, error):
    metadata = Mock(side_effect=error("denied"))
    monkeypatch.setattr(data, "model", metadata)
    with pytest.raises(error): dev_model_ready("id")
    assert metadata.call_count == 1
    clock.assert_not_called()

@pytest.mark.parametrize("state", ["Pending", "Error"])
def test_factory_failure_keeps_cleanup_registered(dev_model_factory, monkeypatch, clock, state):
    def create(*args, **kwargs):
        reply = requests.Response()
        reply.status_code = 202
        reply._content = json.dumps({"model_id": state}).encode()
        return reply
    def delete(model_id):
        assert config.api_host == "https://internal-api.wrangle.works"
        deleted.append(model_id)
    monkeypatch.setattr(wrangles.train, "extract", create)
    monkeypatch.setattr(wrangles.train, "delete", delete)
    monkeypatch.setattr(data, "model", lambda _: {"status": state})
    with pytest.raises(TimeoutError if state == "Pending" else RuntimeError):
        dev_model_factory("extract", [["a", "b", ""]])
    if state == "Error": clock.assert_not_called()

def test_cleanup_finished_in_dev():
    assert deleted == ["Pending", "Error"]
    assert config.api_host == original_host
''')
    suite.runpytest_subprocess("-q", "--dev-model-api").assert_outcomes(passed=6)
