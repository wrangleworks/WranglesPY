"""Offline checks for fail-closed credential loading and all five consumers."""

import importlib.util
from pathlib import Path
import subprocess
import sys

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("credential_guard", ROOT / "scripts/openai_test_credential.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


@pytest.fixture
def config(monkeypatch):
    settings = {
        "OPENAI_TEST_ROLE_ARN": "arn:aws:iam::123456789012:role/openai-tests",
        "OPENAI_TEST_SECRET_ARN": "arn:aws:secretsmanager:us-east-2:123456789012:secret:tests/openai-AbCdEf",
        "OPENAI_TEST_AWS_REGION": "us-east-2",
    }
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    return settings


def test_valid_configuration(config):
    guard.main("config")


@pytest.mark.parametrize("name,value", [
    ("OPENAI_TEST_ROLE_ARN", ""),
    ("OPENAI_TEST_SECRET_ARN", ""),
    ("OPENAI_TEST_AWS_REGION", ""),
    ("OPENAI_TEST_SECRET_ARN", "tests/openai*"),
    ("OPENAI_TEST_SECRET_ARN", 'invalid"}]}'),
    ("OPENAI_TEST_AWS_REGION", "us-west-2"),
    ("OPENAI_TEST_ROLE_ARN", "arn:aws:iam::999999999999:role/openai-tests"),
])
def test_invalid_configuration_fails_before_retrieval(config, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match="dedicated test secret"):
        guard.main("config")


@pytest.mark.parametrize("key", [None, "", "not-an-openai-key", '{"OPENAI_API_KEY":"sk-example"}', "sk-example\nOTHER=value"])
def test_invalid_secret_never_uses_shared_key(monkeypatch, tmp_path, capsys, key):
    output = tmp_path / "env"
    monkeypatch.setenv("GITHUB_ENV", str(output))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-shared-must-not-be-used")
    monkeypatch.delenv("WRANGLES_TEST_OPENAI_API_KEY", raising=False)
    if key is not None:
        monkeypatch.setenv("WRANGLES_TEST_OPENAI_API_KEY", key)
    with pytest.raises(ValueError, match="refusing to run live tests"):
        guard.main("export")
    assert not output.exists()
    assert capsys.readouterr().out == ""


def test_valid_secret_is_masked_and_exported(monkeypatch, tmp_path, capsys):
    key = "sk-proj-synthetic_test_key"
    output = tmp_path / "env"
    output.write_text("EXISTING=value\n", encoding="utf-8")
    monkeypatch.setenv("GITHUB_ENV", str(output))
    monkeypatch.setenv("WRANGLES_TEST_OPENAI_API_KEY", key)
    guard.main("export")
    assert output.read_text(encoding="utf-8") == f"EXISTING=value\nOPENAI_API_KEY={key}\n"
    assert capsys.readouterr().out == f"::add-mask::{key}\n"


def test_missing_secret_exits_nonzero_without_disclosing_shared_key(monkeypatch, tmp_path):
    output = tmp_path / "env"
    monkeypatch.setenv("GITHUB_ENV", str(output))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-shared-must-not-be-used")
    monkeypatch.delenv("WRANGLES_TEST_OPENAI_API_KEY", raising=False)
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/openai_test_credential.py"), "export"],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 1
    assert "refusing to run live tests" in result.stderr
    assert "sk-shared" not in result.stdout + result.stderr
    assert result.stdout == ""
    assert not output.exists()


@pytest.mark.parametrize("workflow,jobs", [
    ("ci.yml", ["pytest", "test-container"]),
    ("publish-tagged.yml", ["pytest", "pytest-macos", "test-container"]),
])
def test_all_live_jobs_load_secret_before_tests(workflow, jobs):
    text = (ROOT / ".github/workflows" / workflow).read_text(encoding="utf-8")
    assert "secrets.OPENAI_API_KEY" not in text
    definition = yaml.safe_load(text)
    for name in jobs:
        job = definition["jobs"][name]
        assert job["permissions"]["id-token"] == "write"
        steps = job["steps"]
        loaders = [i for i, step in enumerate(steps) if step.get("uses") == "./.github/actions/openai-test-credential"]
        assert len(loaders) == 1
        loader = loaders[0]
        assert loader < next(i for i, step in enumerate(steps) if step["name"] == "Run Tests")
        assert "if" not in steps[loader]
        assert "continue-on-error" not in steps[loader]
        assert steps[loader]["with"] == {
            "role-arn": "${{ vars.OPENAI_TEST_ROLE_ARN }}",
            "aws-region": "${{ vars.AWS_REGION }}",
            "secret-arn": "${{ vars.OPENAI_TEST_SECRET_ARN }}",
        }


def test_oidc_credentials_are_isolated_to_secret_retrieval():
    action = yaml.safe_load((ROOT / ".github/actions/openai-test-credential/action.yml").read_text())
    steps = action["runs"]["steps"]
    assume = next(step for step in steps if step.get("id") == "aws")
    assert assume["with"]["output-env-credentials"] is False
    assert assume["with"]["output-credentials"] is True
    retrieve = next(step for step in steps if "secret-ids" in step.get("with", {}))
    assert retrieve["env"]["AWS_SESSION_TOKEN"] == "${{ steps.aws.outputs.aws-session-token }}"
    assert retrieve["with"]["parse-json-secrets"] is False
    assert retrieve["with"]["secret-ids"] == "WRANGLES_TEST_OPENAI_API_KEY,${{ inputs.secret-arn }}"
