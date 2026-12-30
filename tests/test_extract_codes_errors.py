"""Run the live sort-order assertion against offline HTTP error responses."""
import ast
from pathlib import Path

import pytest


pytest_plugins = ["pytester"]
ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("status,message,passes", [
    (400, "Invalid parameter sort_order. Expected longest or shortest.", True),
    (400, "Invalid parameter sort_order. Expected input, longest, or shortest.", True),
    (400, "Invalid parameter sort_order. Expected input, longest, longest_core, or shortest.", True),
    (400, "Invalid parameter strategy. Expected lenient, balanced, or strict.", False),
    (500, "Invalid parameter sort_order. Expected input, longest, or shortest.", False),
])
def test_live_sort_assertion_handles_supported_modes(pytester, monkeypatch, status, message, passes):
    monkeypatch.setenv("PYTHONPATH", str(ROOT))
    source = (ROOT / "tests/recipes/wrangles/test_extract.py").read_text(encoding="utf-8")
    node = next(n for n in ast.walk(ast.parse(source))
                if isinstance(n, ast.FunctionDef) and n.name == "test_extract_codes_wrong_params_sort")
    # Exercise the exact live test, so its assertion cannot drift from this check.
    body = ast.get_source_segment(source, node).replace("(self):", "():", 1)
    pytester.makepyfile("import pytest\nimport pandas as pd\nimport wrangles\n" + body)
    pytester.makeconftest('''
import json
from http.client import responses
import pytest
import requests
import wrangles

@pytest.fixture(autouse=True)
def offline_http(monkeypatch):
    monkeypatch.setattr(wrangles.auth, "get_applied_permission_group", lambda: None)
    monkeypatch.setattr(wrangles.auth, "get_access_token", lambda: "synthetic-token")
    def request(session, method, url, **kwargs):
        assert url == "https://api.wrangle.works/wrangles/extract/codes"
        reply = requests.Response()
        reply.status_code = STATUS
        reply.reason = responses[STATUS]
        reply._content = json.dumps({"message": MESSAGE}).encode()
        return reply
    monkeypatch.setattr(requests.Session, "request", request)
'''.replace("STATUS", str(status)).replace("MESSAGE", repr(message)))
    result = pytester.runpytest_subprocess("-q")
    result.assert_outcomes(passed=1 if passes else 0, failed=0 if passes else 1)
