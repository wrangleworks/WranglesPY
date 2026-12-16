"""Offline regression tests for optional Extract training-content reads."""

from unittest.mock import Mock

import pandas as pd
import pytest

import wrangles
import wrangles.extract as extract


MODEL_ID = "9472fb6d-d9d6-4a8a"


@pytest.fixture
def service(monkeypatch):
    metadata = Mock(return_value={"purpose": "extract", "batch_size": None})
    # Authoring notifications archived at the legacy content location have no Data.
    content = Mock(return_value={"model_id": MODEL_ID, "submission_id": "submission"})
    run = Mock(return_value=[["LHR"], []])
    monkeypatch.setattr(extract._data, "model", metadata)
    monkeypatch.setattr(extract._data, "model_content", content)
    monkeypatch.setattr(extract._batching, "batch_api_calls", run)
    return metadata, content, run


@pytest.mark.parametrize("api_host", [
    "https://api-dev.wrangle.works", "https://api.wrangle.works",
])
@pytest.mark.parametrize("case_sensitive", [False, True])
def test_unlabeled_recipe_runs_without_training_content(service, monkeypatch, api_host, case_sensitive):
    metadata, content, run = service
    monkeypatch.setattr(wrangles.config, "api_host", api_host)
    inputs = ["Flight LHR", "ZZZ"]

    result = wrangles.recipe.run(
        {"wrangles": [{"extract.custom": {
            "input": "Input", "output": "Extracted", "model_id": MODEL_ID,
            "case_sensitive": case_sensitive, "use_labels": False,
            "use_spellcheck": False, "extract_raw": False,
        }}]},
        dataframe=pd.DataFrame({"Input": inputs}),
    )

    assert result.to_dict("list") == {"Input": inputs, "Extracted": [["LHR"], []]}
    metadata.assert_called_once_with(MODEL_ID)
    content.assert_not_called()
    run.assert_called_once_with(
        f"{api_host}/wrangles/extract/custom",
        {"responseFormat": "array", "model_id": MODEL_ID, "use_labels": False,
         "caseSensitive": case_sensitive, "extract_raw": False,
         "use_spellcheck": False, "sort": "training_order"},
        inputs, 10000,
    )


@pytest.mark.parametrize("include_empty_labels", [False, True])
def test_unlabeled_first_element_preserves_scalar_output(service, include_empty_labels):
    _, content, run = service
    run.return_value = [["LHR", "CDG"]]

    assert extract.custom("LHR CDG", MODEL_ID, first_element=True,
                          include_empty_labels=include_empty_labels) == "LHR"
    content.assert_not_called()


def test_labels_without_empty_padding_do_not_require_training_content(service):
    _, content, run = service
    run.return_value = [{"airport": ["LHR"]}, {}]

    assert extract.custom(["LHR", "ZZZ"], MODEL_ID, use_labels=True,
                          include_empty_labels=False) == [{"airport": ["LHR"]}, {}]
    content.assert_not_called()


@pytest.mark.parametrize("first_element, expected", [
    (False, [{"airport": ["LHR"], "City": []}, {"Airport": [], "City": []}]),
    (True, [{"airport": "LHR", "City": ""}, {"Airport": "", "City": ""}]),
])
def test_legacy_training_labels_still_fill_empty_results(service, first_element, expected):
    _, content, run = service
    content.return_value = {"Data": [
        ["LHR | EGLL", "Airport:LHR", ""],
        ["LON", "City:London", ""],
    ]}
    run.return_value = [{"airport": ["LHR"]}, {}]

    assert extract.custom(["LHR", "ZZZ"], MODEL_ID, use_labels=True,
                          first_element=first_element) == expected
    content.assert_called_once_with(MODEL_ID)


def test_required_training_content_access_error_is_not_suppressed(service):
    _, content, run = service
    content.side_effect = extract._data.AuthorizationError("Access denied")

    with pytest.raises(extract._data.AuthorizationError, match="Access denied"):
        extract.custom(["LHR"], MODEL_ID, use_labels=True)
    run.assert_not_called()


def test_wrong_model_purpose_fails_before_training_content_or_run(service):
    metadata, content, run = service
    metadata.return_value = {"purpose": "standardize", "batch_size": None}

    with pytest.raises(ValueError, match="Using standardize model_id"):
        extract.custom(["LHR"], MODEL_ID, use_labels=True)
    content.assert_not_called()
    run.assert_not_called()
