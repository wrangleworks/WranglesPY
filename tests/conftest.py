"""Shared fixtures for integration tests."""
from copy import deepcopy

import pytest
from wrangles import ai_config, data


@pytest.fixture
def saved_extract_schema_model(monkeypatch):
    """Fetch the real saved schema but select the caller’s configured extraction model locally.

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
        settings["GPTModel"] = ai_config.resolve("extract.ai")["model"]
        return content

    monkeypatch.setattr(data, "model_content", model_content)
