"""Fail closed before live tests; never print a credential or use a fallback."""

import os
from pathlib import Path
import re
import sys


def main(mode):
    if mode == "config":
        role = os.environ.get("OPENAI_TEST_ROLE_ARN", "")
        secret = os.environ.get("OPENAI_TEST_SECRET_ARN", "")
        region = os.environ.get("OPENAI_TEST_AWS_REGION", "")
        role_match = re.fullmatch(r"arn:(aws(?:-us-gov|-cn)?):iam::(\d{12}):role/[\w+=,.@/-]+", role)
        secret_match = re.fullmatch(r"arn:(aws(?:-us-gov|-cn)?):secretsmanager:([a-z0-9-]+):(\d{12}):secret:[\w/+=.@-]+", secret)
        if not (
            role_match and secret_match and region
            and role_match[1] == secret_match[1]
            and role_match[2] == secret_match[3]
            and region == secret_match[2]
        ):
            raise ValueError("Set OPENAI_TEST_ROLE_ARN, OPENAI_TEST_SECRET_ARN and AWS_REGION for the dedicated test secret; see docs/openai-test-credentials.md")
    elif mode == "export":
        key = os.environ.get("WRANGLES_TEST_OPENAI_API_KEY", "")
        if not re.fullmatch(r"sk-[A-Za-z0-9_-]+", key):
            raise ValueError("The test secret must contain a raw OpenAI API key; refusing to run live tests")
        # The AWS action already masks its result; also mask before exporting.
        print(f"::add-mask::{key}")
        with Path(os.environ["GITHUB_ENV"]).open("a", encoding="utf-8") as stream:
            stream.write(f"OPENAI_API_KEY={key}\n")
    else:
        raise ValueError("Expected config or export")


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except (ValueError, KeyError, OSError) as error:
        # Validation errors contain fixed messages, never provider values.
        print(f"::error::{error}", file=sys.stderr)
        sys.exit(1)
