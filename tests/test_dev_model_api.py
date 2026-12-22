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
