"""Offline contracts for the shared structured AI answers runtime."""
import copy
import os
import traceback

import pytest
import yaml
import pandas as pd

from wrangles import ai, ai_cache, ai_config, recipe
from wrangles.clients import openrouter, typesafe


SCORE = {"severity": {"instructions": "How severe?", "criteria": ["Cosmetic", "Workaround", "Blocking"]}}
CHOICE = {"team": {"instructions": "Which team?", "criteria": {"Support": None, "Billing": "Payments"}}}
NOUL = {"repeat": {"instructions": "Has this happened before?"}}


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    for name in list(os.environ):
        if name.startswith(("WRANGLES_AI_CACHE_", "WRANGLES_EXTRACT_AI_CACHE_")):
            monkeypatch.delenv(name)
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("WRANGLES_AI_CONFIG", raising=False)
    ai_config.clear_cache()
    ai_cache.clear()
    yield
    ai_config.clear_cache()
    ai_cache.clear()


@pytest.fixture
def transport(monkeypatch):
    calls = []

    def call(**kwargs):
        calls.append(copy.deepcopy(kwargs))
        answers = {}
        # Deliberately return a different question ordering than the request.
        for label, question in reversed(list(kwargs["questions"].items())):
            kind = question["type"]
            if kind == "score":
                answers[label] = {"type": kind, "score": 1.42, "confidence": 0.37,
                                  "probabilities": {"2": 0.42, "0": 0.0, "1": 0.58},
                                  "legend": dict(enumerate(question["criteria"]))}
            elif kind == "choice":
                options = list(question["criteria"])
                answers[label] = {"type": kind, "choice": options[0], "confidence": 0.0,
                                  "probabilities": {option: 1.0 / len(options) for option in options}}
            else:
                answers[label] = {"type": kind, "noul": 0.0 if kwargs["state"] == "zero" else 0.94}
        return {"model": kwargs["model"], "answers": answers, "usage": {"input_tokens": 10}}

    monkeypatch.setattr(typesafe, "call_systemone", call)
    monkeypatch.setattr(openrouter, "call_decisions", call)
    return calls


def save_config(config, monkeypatch, tmp_path):
    path = tmp_path / "catalog.yml"
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    monkeypatch.setenv("WRANGLES_AI_CONFIG", str(path))
    ai_config.clear_cache()


@pytest.fixture
def precise_transport(monkeypatch):
    calls, responses = [], []

    def call(**kwargs):
        calls.append(copy.deepcopy(kwargs))
        answers = {}
        for label, question in kwargs["questions"].items():
            kind = question["type"]
            if kind == "choice":
                answers[label] = {
                    "type": kind, "choice": "Support", "confidence": 0.876543,
                    "probabilities": {"Support": 0.876543, "Billing": 0.123457},
                }
            elif kind == "score":
                answers[label] = {
                    "type": kind, "score": 1.361478, "confidence": 0.917356,
                    "probabilities": {"0": 0.123456, "1": 0.39161, "2": 0.484934},
                    "legend": dict(enumerate(question["criteria"])),
                }
            else:
                answers[label] = {"type": kind, "noul": 0.907316}
        response = {"model": kwargs["model"], "answers": answers, "usage": {"input_tokens": 10}}
        responses.append(response)
        return response

    monkeypatch.setattr(typesafe, "call_systemone", call)
    monkeypatch.setattr(openrouter, "call_decisions", call)
    return calls, responses


@pytest.mark.parametrize("method", ["choose", "score", "true_false", "decisions", "answers"])
@pytest.mark.parametrize("provider", ["typesafe", "openrouter"])
def test_decision_metrics_round_to_two_places_for_every_provider(method, provider, precise_transport):
    definitions = {
        "team": {**CHOICE["team"], "type": "choose"},
        "severity": {**SCORE["severity"], "type": "score"},
        "repeat": {**NOUL["repeat"], "type": "true_false",
                   "criteria": {"true": {"threshold": 0.123456}, "false": "No prior contact"}},
    }
    expected = {
        "team": {"choice": "Support", "confidence": 0.88,
                 "probabilities": {"Support": 0.88, "Billing": 0.12}},
        "severity": {"score": 1.36, "confidence": 0.92,
                     "probabilities": {"Cosmetic": 0.12, "Workaround": 0.39, "Blocking": 0.48}},
        "repeat": {"probability_true": 0.91, "true_criteria": {"threshold": 0.123456}},
    }
    if method not in {"decisions", "answers"}:
        definitions = {key: value for key, value in definitions.items() if value["type"] == method}
        expected = {key: expected[key] for key in definitions}
    original = copy.deepcopy(definitions)
    result = getattr(ai, method)("state", definitions, api_key="synthetic-key", provider=provider, cache=True)
    assert result == expected
    assert definitions == original
    # Reprojection of a cached response must use the same rounding policy.
    result_again = getattr(ai, method)("state", definitions, api_key="synthetic-key", provider=provider, cache=True)
    assert result_again == expected
    calls, responses = precise_transport
    assert len(calls) == 1
    for key, value in responses[0]["answers"].items():
        field = {"choice": "confidence", "score": "score", "noul": "noul"}[value["type"]]
        assert value[field] == {"choice": 0.876543, "score": 1.361478, "noul": 0.907316}[value["type"]]


@pytest.mark.parametrize("kind", ["choose", "score", "true_false"])
@pytest.mark.parametrize("provider", ["typesafe", "openrouter"])
@pytest.mark.parametrize("keyed", [False, True])
def test_expanded_decision_metrics_round_without_changing_candidate_values(kind, provider, keyed, precise_transport):
    definitions = {"choose": CHOICE["team"], "score": SCORE["severity"], "true_false": NOUL["repeat"]}
    definition = {**definitions[kind], "for_each": {"values": "Candidates", "variable": "candidate"}}
    candidates = {"first": 0.123456, "blank": "", "last": {"weight": 0.987654}}
    if not keyed:
        candidates = list(candidates.values())
    row = {"Candidates": candidates}
    original = copy.deepcopy(row)
    result = getattr(ai, kind)(row, {"fits": definition}, api_key="synthetic-key", provider=provider)
    entries = list(result["fits"].values()) if keyed else result["fits"]
    if keyed:
        assert list(result["fits"]) == ["first", "blank", "last"]
    assert entries[1] == {}
    assert entries[0]["value"] == 0.123456
    assert entries[2]["value"] == {"weight": 0.987654}
    for entry in (entries[0], entries[2]):
        if kind == "choose":
            assert entry["confidence"] == 0.88
            assert entry["probabilities"] == {"Support": 0.88, "Billing": 0.12}
        elif kind == "score":
            assert entry["score"] == 1.36
            assert entry["confidence"] == 0.92
            assert entry["probabilities"] == {"Cosmetic": 0.12, "Workaround": 0.39, "Blocking": 0.48}
        else:
            assert entry["probability_true"] == 0.91
    assert row == original
    assert len(precise_transport[0]) == 1


@pytest.mark.parametrize("decimals,expected", [
    (0, {
        "team": {"choice": "Support", "confidence": 1.0, "probabilities": {"Support": 1.0, "Billing": 0.0}},
        "severity": {"score": 1.0, "confidence": 1.0, "probabilities": {"Cosmetic": 0.0, "Workaround": 0.0, "Blocking": 0.0}},
        "repeat": {"probability_true": 1.0, "true_criteria": ""},
    }),
    (4, {
        "team": {"choice": "Support", "confidence": 0.8765, "probabilities": {"Support": 0.8765, "Billing": 0.1235}},
        "severity": {"score": 1.3615, "confidence": 0.9174, "probabilities": {"Cosmetic": 0.1235, "Workaround": 0.3916, "Blocking": 0.4849}},
        "repeat": {"probability_true": 0.9073, "true_criteria": ""},
    }),
])
@pytest.mark.parametrize("method", ["choose", "score", "true_false", "decisions", "answers"])
@pytest.mark.parametrize("provider", ["typesafe", "openrouter"])
def test_configured_decimals_apply_to_all_decision_metrics(decimals, expected, method, provider, precise_transport):
    definitions = {"team": {**CHOICE["team"], "type": "choose"},
                   "severity": {**SCORE["severity"], "type": "score"},
                   "repeat": {**NOUL["repeat"], "type": "true_false"}}
    if method not in {"decisions", "answers"}:
        definitions = {key: value for key, value in definitions.items() if value["type"] == method}
        expected = {key: expected[key] for key in definitions}
    result = getattr(ai, method)("state", definitions, api_key="synthetic-key", provider=provider, decimals=decimals)
    assert result == expected
    calls, _ = precise_transport
    assert len(calls) == 1
    assert "decimals" not in calls[0]


@pytest.mark.parametrize("provider", ["typesafe", "openrouter"])
@pytest.mark.parametrize("keyed", [False, True])
def test_configured_decimals_reach_nested_answers_and_preserve_values(provider, keyed, precise_transport):
    values = {"first": 0.123456, "blank": ""} if keyed else [0.123456, ""]
    definitions = {"fit": {**SCORE["severity"], "for_each": {"values": "Candidates", "variable": "candidate"}}}
    result = ai.score({"Candidates": values}, definitions, api_key="synthetic-key", provider=provider, decimals=4)
    expected_answer = {"value": 0.123456, "score": 1.3615, "confidence": 0.9174,
                       "probabilities": {"Cosmetic": 0.1235, "Workaround": 0.3916, "Blocking": 0.4849}}
    assert result["fit"] == ({"first": expected_answer, "blank": {}} if keyed else [expected_answer, {}])


@pytest.mark.parametrize("provider", ["typesafe", "openrouter"])
def test_cached_response_can_be_projected_at_different_precisions(provider, precise_transport):
    definitions = {"severity": {**SCORE["severity"], "type": "score"}}
    options = {"api_key": "synthetic-key", "provider": provider, "cache": True}
    first = ai.decisions("state", definitions, decimals=0, **options)
    second = ai.answers("state", definitions, decimals=4, **options)
    default = ai.decisions("state", definitions, **options)
    assert first["severity"]["score"] == 1.0
    assert second["severity"] == {"score": 1.3615, "confidence": 0.9174,
                                   "probabilities": {"Cosmetic": 0.1235, "Workaround": 0.3916, "Blocking": 0.4849}}
    assert default["severity"]["score"] == 1.36
    calls, responses = precise_transport
    assert len(calls) == 1
    assert responses[0]["answers"]["severity"]["score"] == 1.361478


@pytest.mark.parametrize("value", [-1, 1.5, True, False, "4", None])
@pytest.mark.parametrize("method", ["choose", "score", "true_false", "decisions", "answers"])
def test_invalid_decimals_fail_before_provider_calls(value, method, precise_transport):
    kind = "score" if method in {"decisions", "answers"} else method
    definition = {"choose": CHOICE["team"], "score": SCORE["severity"], "true_false": NOUL["repeat"]}[kind]
    with pytest.raises(ValueError, match="decimals must be a non-negative integer"):
        getattr(ai, method)("state", {"q": {**definition, "type": kind}}, decimals=value)
    assert precise_transport[0] == []


@pytest.mark.parametrize("data", [[], {"Candidates": []}])
def test_empty_input_still_validates_decimals(data, precise_transport):
    definition = {**SCORE["severity"], "for_each": {"values": "Candidates", "variable": "candidate"}}
    with pytest.raises(ValueError, match="decimals must be a non-negative integer"):
        ai.score(data, {"fit": definition}, decimals=-1)
    assert precise_transport[0] == []


@pytest.mark.parametrize("method", ["choose", "score", "true_false", "decisions", "answers"])
@pytest.mark.parametrize("provider", ["typesafe", "openrouter"])
def test_yaml_decimals_reach_every_decision_entry_point(method, provider, precise_transport, monkeypatch):
    monkeypatch.setattr(recipe._auth, "get_applied_permission_group", lambda: None)
    kind = "score" if method in {"decisions", "answers"} else method
    definition = {"choose": CHOICE["team"], "score": SCORE["severity"], "true_false": NOUL["repeat"]}[kind]
    definitions = {"q": {**definition, "type": kind}}
    recipe_text = yaml.safe_dump({"wrangles": [{f"ai.{method}": {
        "input": "Description", "questions": definitions, "provider": provider,
        "api_key": "synthetic-key", "decimals": 4,
    }}]})
    result = recipe.run(recipe_text, dataframe=pd.DataFrame({"Description": ["broken"]}))
    if kind == "score":
        assert result["q"].tolist() == [1.3615]
        assert result["q_confidence"].tolist() == [0.9174]
        assert result["q_probabilities"].tolist() == [{"Cosmetic": 0.1235, "Workaround": 0.3916, "Blocking": 0.4849}]
    elif kind == "choose":
        assert result["q"].tolist() == ["Support"]
        assert result["q_confidence"].tolist() == [0.8765]
        assert result["q_probabilities"].tolist() == [{"Support": 0.8765, "Billing": 0.1235}]
    else:
        assert result["q"].tolist() == [0.9073]
    assert len(precise_transport[0]) == 1


@pytest.mark.parametrize("provider", ["typesafe", "openrouter"])
def test_recipe_projects_rounded_decision_metrics_to_numeric_columns(provider, precise_transport, monkeypatch):
    monkeypatch.setattr(recipe._auth, "get_applied_permission_group", lambda: None)
    result = recipe.run({"wrangles": [{"ai.decisions": {
        "input": "Description", "provider": provider, "api_key": "synthetic-key",
        "questions": {
            "Team": {**CHOICE["team"], "type": "choose"},
            "Severity": {**SCORE["severity"], "type": "score", "output": ["Score", "Confidence", "Distribution"]},
            "Repeat": {**NOUL["repeat"], "type": "true_false"},
        },
    }}]}, dataframe=pd.DataFrame({"Description": ["broken"], "Original": [0.123456]}))
    assert result["Team"].tolist() == ["Support"]
    assert result["Team_confidence"].tolist() == [0.88]
    assert result["Team_probabilities"].tolist() == [{"Support": 0.88, "Billing": 0.12}]
    assert result["Score"].tolist() == [1.36]
    assert result["Confidence"].tolist() == [0.92]
    assert result["Distribution"].tolist() == [{"Cosmetic": 0.12, "Workaround": 0.39, "Blocking": 0.48}]
    assert result["Repeat"].tolist() == [0.91]
    assert result["Original"].tolist() == [0.123456]
    assert pd.api.types.is_numeric_dtype(result["Score"])
    assert len(precise_transport[0]) == 1


@pytest.mark.parametrize("value,expected", [(0.0, 0.0), (1.0, 1.0), (0.000004, 0.0),
                                          (0.999996, 1.0), (0.124, 0.12), (0.126, 0.13)])
@pytest.mark.parametrize("provider", ["typesafe", "openrouter"])
def test_probability_rounding_preserves_endpoints_and_rounds_in_both_directions(value, expected, provider, monkeypatch):
    def call(**kwargs):
        return {"answers": {"repeat": {"type": "noul", "noul": value}}}

    client = openrouter if provider == "openrouter" else typesafe
    monkeypatch.setattr(client, "call_decisions" if provider == "openrouter" else "call_systemone", call)
    result = ai.true_false("state", NOUL, api_key="synthetic-key", provider=provider)
    assert result["repeat"] == {"probability_true": expected, "true_criteria": ""}
    assert isinstance(result["repeat"]["probability_true"], float)


@pytest.mark.parametrize("method", ["decisions", "answers"])
@pytest.mark.parametrize("provider", ["typesafe", "openrouter"])
def test_named_mixed_questions_share_one_request_and_preserve_native_values(transport, method, provider):
    questions = {
        **{key: {**value, "type": "score"} for key, value in SCORE.items()},
        **{key: {**value, "type": "choose"} for key, value in CHOICE.items()},
        **{key: {**value, "type": "true_false"} for key, value in NOUL.items()},
    }
    questions["severity"]["output"] = ["Result", "Certainty", "Distribution"]
    original = copy.deepcopy(questions)
    result = getattr(ai, method)({"Description": "broken"}, questions, api_key="synthetic-key", provider=provider)
    assert len(transport) == 1
    assert list(result) == ["severity", "team", "repeat"]
    assert result["severity"] == {
        "score": 1.42, "confidence": 0.37,
        "probabilities": {"Cosmetic": 0.0, "Workaround": 0.58, "Blocking": 0.42},
    }
    assert result["team"] == {"choice": "Support", "confidence": 0.0,
                              "probabilities": {"Support": 0.5, "Billing": 0.5}}
    assert result["repeat"] == {"probability_true": 0.94, "true_criteria": ""}
    assert questions == original
    assert transport[0]["questions"]["team"]["type"] == "choice"
    assert transport[0]["questions"]["repeat"]["type"] == "noul"
    assert all("output" not in q for q in transport[0]["questions"].values())


@pytest.mark.parametrize("method,definitions", [("choose", CHOICE), ("score", SCORE), ("true_false", NOUL)])
def test_individual_wrangles_support_multiple_questions_in_one_request(transport, method, definitions):
    questions = {"first": copy.deepcopy(next(iter(definitions.values()))),
                 "second": copy.deepcopy(next(iter(definitions.values())))}
    result = getattr(ai, method)("state", questions, api_key="synthetic-key")
    assert list(result) == ["first", "second"]
    assert len(transport) == 1
    assert len(transport[0]["questions"]) == 2


@pytest.mark.parametrize("cache,expected_calls", [(None, 3), (True, 2)])
def test_batch_shape_order_optional_cache_and_independent_results(transport, cache, expected_calls):
    result = ai.true_false(["zero", "positive", "zero"], NOUL, api_key="synthetic-key", cache=cache)
    assert [row["repeat"]["probability_true"] for row in result] == [0.0, 0.94, 0.0]
    assert len(transport) == expected_calls
    result[0]["repeat"]["probability_true"] = 1
    assert result[2]["repeat"]["probability_true"] == 0
    assert ai.true_false("zero", NOUL, api_key="synthetic-key", cache=cache)["repeat"]["probability_true"] == 0
    assert len(transport) == (expected_calls if cache else expected_calls + 1)


def test_true_criterion_is_supplied_context_and_not_a_generated_explanation(transport):
    definitions = {"repeat": {**NOUL["repeat"], "criteria": {
        "true": {"description": "Prior contact", "examples": ["Called twice"]},
        "false": "First contact",
    }}}
    result = ai.true_false("positive", definitions, api_key="synthetic-key")
    assert result["repeat"] == {"probability_true": 0.94, "true_criteria": definitions["repeat"]["criteria"]["true"]}
    result["repeat"]["true_criteria"]["examples"].append("mutation")
    assert definitions["repeat"]["criteria"]["true"]["examples"] == ["Called twice"]


@pytest.mark.parametrize("blank", [None, "", "   "])
def test_default_names_and_empty_output_forms(blank):
    assert ai._output_columns({"severity": {**SCORE["severity"], "output": blank}}, "score") == [
        "severity", "severity_confidence", "severity_probabilities"]
    assert ai._output_columns({"repeat": {**NOUL["repeat"], "output": blank}}, "true_false") == [
        "repeat", "repeat_true_criteria"]


def test_explicit_output_names_and_projection_validation():
    assert ai._output_columns({"severity": {**SCORE["severity"], "output": ["A", "B", "C"]}}, "score") == ["A", "B", "C"]
    assert ai._output_columns({"repeat": {**NOUL["repeat"], "output": ["A", "B"]}}, "true_false") == ["A", "B"]


@pytest.mark.parametrize("output", [["one"], ["a", "b"], ["a", "b", ""], ["a", "a", "c"], [], "name", ["a", "b", "c", "d"]])
def test_invalid_positional_outputs_fail_before_calls(transport, output):
    with pytest.raises(ValueError):
        ai.score("state", {"severity": {**SCORE["severity"], "output": output}})
    assert transport == []


def test_generated_and_explicit_names_must_not_collide():
    definitions = {"q": NOUL["repeat"], "q_true_criteria": NOUL["repeat"]}
    with pytest.raises(ValueError, match="unique"):
        ai._prepare_questions(definitions, "true_false")


@pytest.mark.parametrize("definitions,kind", [
    ({}, "score"),
    ({"q": {"instructions": "score", "criteria": ["same", "same"]}}, "score"),
    ({"q": {"instructions": "score", "criteria": ["only"]}}, "score"),
    ({"q": {"instructions": "score", "criteria": list(map(str, range(11)))}}, "score"),
    ({"q": {"instructions": "score", "criteria": ["low", {"high": "very"}]}}, "score"),
    ({"q": {"instructions": "choose", "criteria": {}}}, "choose"),
    ({"q": {"instructions": "choose", "criteria": {str(i): None for i in range(256)}}}, "choose"),
    ({"q": {"instructions": "choose", "criteria": {True: None}}}, "choose"),
    ({"q": {"instructions": "noul", "criteria": {True: "yes"}}}, "true_false"),
    ({"q": {"instructions": "noul", "criteria": {"other": "yes"}}}, "true_false"),
    ({"q": {"instructions": "noul", "criteria": None}}, "true_false"),
    ({"q": {"instructions": "noul", "type": "score"}}, "true_false"),
    ({"q": {"instructions": "question"}}, None),
    ({"q": {"instructions": "question", "type": "noul"}}, None),
    ({"q": {"instructions": "question", "type": [], "criteria": []}}, None),
    ({"": {"instructions": "question"}}, "true_false"),
    ({"q": {"instructions": "  "}}, "true_false"),
    ({"q": {"instructions": "question", "scale": 100}}, "true_false"),
    ({"q": {"instructions": {"value": float("nan")}}}, "true_false"),
])
def test_invalid_questions_fail_before_credentials_or_provider(transport, definitions, kind):
    function = getattr(ai, kind or "answers")
    with pytest.raises(ValueError):
        function("state", definitions)
    assert transport == []


def test_json_descriptions_and_boundary_criteria_are_preserved():
    definitions = {"q": {"instructions": {"question": "Choose", "context": [1, None]},
                          "criteria": {str(i): None for i in range(255)}}}
    prepared = ai._prepare_questions(definitions, "choose")
    assert len(prepared["q"]["criteria"]) == 255
    assert prepared["q"]["instructions"] == definitions["q"]["instructions"]
    assert len(ai._prepare_questions({"q": {"instructions": "Score", "criteria": list(map(str, range(10)))}}, "score")["q"]["criteria"]) == 10


@pytest.mark.parametrize("row", [42, None, {"value": float("nan")}, {1: "non-string-key"}, {"value": object()}])
def test_all_rows_validated_before_sending_any(transport, row):
    with pytest.raises(ValueError):
        ai.true_false(["valid first", row], NOUL, api_key="synthetic-key")
    assert transport == []


def test_empty_batch_needs_no_credentials_or_catalog(transport, monkeypatch):
    monkeypatch.setattr(ai_config, "resolve", lambda *a, **kw: pytest.fail("No work needs no config"))
    assert ai.score([], SCORE) == []
    assert transport == []


def test_config_resolves_once_with_explicit_zero_and_false_overrides(transport, monkeypatch, tmp_path):
    config = ai_config.load()
    config["operations"]["ai.true_false"]["defaults"].update(default_concurrency=2, request_timeout_seconds=7.5, retries=3)
    config["providers"]["typesafe"]["apis"]["systemone"]["endpoint"] = "https://typesafe.example/evaluate"
    config["providers"]["typesafe"]["models"]["custom-jev"] = {**config["providers"]["typesafe"]["models"]["jev-1.13.0"], "default_for": []}
    save_config(config, monkeypatch, tmp_path)
    original = ai_config.resolve
    resolutions = []
    def resolve(*args, **kwargs):
        resolutions.append((args, kwargs))
        return original(*args, **kwargs)
    monkeypatch.setattr(ai_config, "resolve", resolve)
    ai.true_false(["a", "a"], NOUL, api_key="synthetic-key", model="custom-jev", retries=0, cache=False, timeout=2.5, threads=1)
    assert len(resolutions) == 1
    assert len(transport) == 2
    assert all(call["model"] == "custom-jev" and call["retries"] == 0 and call["timeout"] == 2.5
               and call["url"] == "https://typesafe.example/evaluate" for call in transport)


def test_local_environment_key_and_explicit_key_precedence(transport, monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "environment-test-key")
    ai.true_false("one", NOUL)
    ai.true_false("two", NOUL, api_key="explicit-test-key")
    assert [call["api_key"] for call in transport] == ["environment-test-key", "explicit-test-key"]
    with pytest.raises(ValueError, match="api_key"):
        ai.true_false("three", NOUL, api_key="")


@pytest.mark.parametrize("method", ["choose", "score", "true_false", "decisions", "answers"])
def test_openrouter_dispatch_selects_provider_default_and_keeps_cache_off(method, transport, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-openrouter-key")
    monkeypatch.setattr(typesafe, "call_systemone", lambda **kwargs: pytest.fail("Wrong provider"))
    definitions = {"choose": CHOICE, "score": SCORE, "true_false": NOUL}.get(method)
    if definitions is None:
        definitions = {"repeat": {**NOUL["repeat"], "type": "true_false"}}
    for _ in range(2):
        getattr(ai, method)("state", definitions, provider="openrouter")
    assert len(transport) == 2
    assert all(call["model"] == "microsoft/microsoft-decision-1"
               and call["url"] == "https://openrouter.ai/api/alpha/decisions"
               and call["api_key"] == "synthetic-openrouter-key" for call in transport)


def test_openrouter_uses_its_own_environment_key_and_explicit_override(transport, monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "synthetic-typesafe-key")
    with pytest.raises(ValueError, match="OPENROUTER_API_KEY"):
        ai.true_false("state", NOUL, provider="openrouter")
    assert transport == []
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-environment-key")
    ai.true_false("one", NOUL, provider="openrouter")
    ai.true_false("two", NOUL, provider="openrouter", api_key="synthetic-explicit-key")
    assert [call["api_key"] for call in transport] == ["synthetic-environment-key", "synthetic-explicit-key"]
    with pytest.raises(ValueError, match="OPENROUTER_API_KEY"):
        ai.true_false("three", NOUL, provider="openrouter", api_key="")
    with pytest.raises(ValueError, match="OpenRouter API key"):
        ai.true_false("four", NOUL, provider="openrouter", api_key="private key")
    assert len(transport) == 2


def test_composite_aliases_share_registry_selection_runtime_defaults_and_cache(transport, monkeypatch, tmp_path):
    config = ai_config.load()
    config["providers"]["typesafe"]["models"]["team-jev"] = {"date_added": "2026_12_01", "date_updated": "2026_12_02", "status": "active", "apis": ["systemone"]}
    selected = config["callers"]["wranglespy"]["operations"]["ai.decisions"]["actions"]["run"]["default_selection"]
    selected["model"] = "team-jev"
    defaults = config["operations"]["ai.decisions"]["actions"]["run"]["defaults"]
    defaults.update(default_concurrency=1, request_timeout_seconds=7, retries=0)
    defaults["cache"]["enabled"] = True
    save_config(config, monkeypatch, tmp_path)
    original = ai_config.resolve
    operations = []

    def resolve(operation, **kwargs):
        operations.append(operation)
        return original(operation, **kwargs)

    monkeypatch.setattr(ai_config, "resolve", resolve)
    questions = {"repeat": {**NOUL["repeat"], "type": "true_false"}}
    old_result = ai.answers("state", questions, api_key="synthetic-key")
    new_result = ai.decisions("state", questions, api_key="synthetic-key")
    assert old_result == new_result == {"repeat": {"probability_true": 0.94, "true_criteria": ""}}
    assert operations == ["ai.answers", "ai.answers"]
    assert len(transport) == 1
    assert transport[0]["model"] == "team-jev"
    assert transport[0]["timeout"] == 7
    assert transport[0]["retries"] == 0


def test_cache_identity_separates_providers_even_with_same_endpoint_model_and_key(transport, monkeypatch, tmp_path):
    config = ai_config.load()
    endpoint = "https://shared.example/systemone"
    for provider, api in (("typesafe", "systemone"), ("openrouter", "decisions")):
        config["providers"][provider]["apis"][api]["endpoint"] = endpoint
        config["providers"][provider].setdefault("models", {})["shared-model"] = {
            "apis": [api], "status": "active", "date_added": "2026_12_01", "date_updated": "2026_12_02",
        }
    save_config(config, monkeypatch, tmp_path)
    for provider in ("typesafe", "openrouter", "typesafe", "openrouter"):
        ai.true_false("state", NOUL, provider=provider, model="shared-model",
                      api_key="synthetic-shared-key", cache=True)
    assert len(transport) == 2
    assert all(call["url"] == endpoint and call["model"] == "shared-model" for call in transport)


@pytest.mark.parametrize("overrides", [
    {"threads": 0}, {"threads": True}, {"timeout": 0}, {"timeout": float("nan")},
    {"timeout": 10 ** 1000}, {"cache_ttl": 10 ** 1000},
    {"retries": -1}, {"retries": True}, {"cache": "yes"}, {"cache_ttl": float("inf")},
    {"provider": "openai"}, {"protocol": "responses"},
])
def test_invalid_runtime_settings_fail_before_requests(transport, overrides):
    with pytest.raises(ValueError):
        ai.true_false("state", NOUL, api_key="synthetic-key", **overrides)
    assert transport == []


@pytest.mark.parametrize("provider,name", [("typesafe", "Typesafe"), ("openrouter", "OpenRouter")])
def test_unusable_endpoint_error_does_not_disclose_credentials(transport, monkeypatch, tmp_path, provider, name):
    config = ai_config.load()
    api = "decisions" if provider == "openrouter" else "systemone"
    config["providers"][provider]["apis"][api]["endpoint"] = "https://user:private-value@example.com"
    save_config(config, monkeypatch, tmp_path)
    with pytest.raises(ValueError) as exc:
        ai.true_false("private-state", NOUL, api_key="private-key", provider=provider)
    assert name.lower() in str(exc.value).lower()
    assert "private" not in str(exc.value)
    assert transport == []


def test_typesafe_cache_controls_are_independent_of_extraction(transport, monkeypatch):
    monkeypatch.setenv("WRANGLES_EXTRACT_AI_CACHE_ENABLED", "false")
    monkeypatch.setenv("WRANGLES_AI_CACHE_ENABLED", "true")
    for _ in range(2):
        ai.true_false("state", NOUL, api_key="synthetic-key")
    assert len(transport) == 1
    monkeypatch.setenv("WRANGLES_AI_CACHE_ENABLED", "false")
    for _ in range(2):
        ai.true_false("state", NOUL, api_key="synthetic-key")
    assert len(transport) == 3
    monkeypatch.setenv("WRANGLES_EXTRACT_AI_CACHE_ENABLED", "true")
    assert ai_cache.resolve_policy({}).enabled is True


def test_invalid_cache_environment_value_is_not_exposed_in_traceback(transport, monkeypatch):
    monkeypatch.setenv("WRANGLES_AI_CACHE_TTL_SECONDS", "private-invalid-value")
    with pytest.raises(ValueError) as exc:
        ai.true_false("state", NOUL, api_key="synthetic-key")
    assert "private-invalid-value" not in "".join(traceback.format_exception(exc.value))
    assert transport == []


def test_cache_identity_includes_key_model_endpoint_state_and_questions(transport, monkeypatch, tmp_path):
    config = ai_config.load()
    config["providers"]["typesafe"]["models"]["other-model"] = {**config["providers"]["typesafe"]["models"]["jev-1.13.0"], "default_for": []}
    save_config(config, monkeypatch, tmp_path)
    ai.true_false("a", NOUL, api_key="key-a", cache=True)
    ai.true_false("b", NOUL, api_key="key-a", cache=True)
    ai.true_false("a", NOUL, api_key="key-b", cache=True)
    ai.true_false("a", NOUL, api_key="key-a", model="other-model", cache=True)
    ai.true_false("a", {"repeat": {"instructions": "A different question?"}}, api_key="key-a", cache=True)
    config = ai_config.load()
    config["providers"]["typesafe"]["apis"]["systemone"]["endpoint"] = "https://other.example/systemone"
    save_config(config, monkeypatch, tmp_path)
    ai.true_false("a", NOUL, api_key="key-a", cache=True)
    # Output names only affect local projection, so renaming may reuse the answer.
    ai.true_false("a", {"repeat": {**NOUL["repeat"], "output": ["new", "new_criteria"]}}, api_key="key-a", cache=True)
    assert len(transport) == 6


def test_failures_are_not_cached(monkeypatch):
    attempts = []
    def fail(**kwargs):
        attempts.append(1)
        raise RuntimeError("synthetic transport failure")
    monkeypatch.setattr(typesafe, "call_systemone", fail)
    for _ in range(2):
        with pytest.raises(RuntimeError, match="synthetic"):
            ai.true_false("state", NOUL, api_key="synthetic-key", cache=True)
    assert len(attempts) == 2
    assert ai_cache.stats()["entries"] == 0


def test_deprecated_model_warning_is_once_per_invocation(transport, monkeypatch, tmp_path, caplog):
    config = ai_config.load()
    config["providers"]["typesafe"]["models"]["jev-1.13.0"]["status"] = "deprecated"
    save_config(config, monkeypatch, tmp_path)
    ai.true_false(["a", "b", "c"], NOUL, api_key="synthetic-key")
    assert sum("deprecated status" in record.message for record in caplog.records) == 1


def expanded_question(kind="score", **overrides):
    source = {"choose": CHOICE["team"], "score": SCORE["severity"], "true_false": NOUL["repeat"]}[kind]
    return {**copy.deepcopy(source), "instructions": "Evaluate {{ category }} for {{ Product_Description }}.",
            "for_each": {"values": "Candidate Categories", "variable": "category"}, **overrides}


@pytest.mark.parametrize("method", ["choose", "score", "true_false", "decisions", "answers"])
@pytest.mark.parametrize("provider", ["typesafe", "openrouter"])
@pytest.mark.parametrize("keyed", [False, True])
def test_templates_expand_each_row_into_one_request_and_preserve_candidate_values(method, provider, keyed, transport):
    kind = "score" if method in {"decisions", "answers"} else method
    definition = expanded_question(kind)
    if method in {"decisions", "answers"}:
        definition["type"] = kind
    definitions = {"fits": definition}
    candidates = {"category_7": "Containers", "category_2": "Shelves"} if keyed else ["Containers", "Shelves"]
    row = {"Product Description": "Metal container", "Candidate Categories": candidates}
    original = copy.deepcopy((row, definitions))

    result = getattr(ai, method)(row, definitions, api_key="synthetic-key", provider=provider)

    assert len(transport) == 1
    assert transport[0]["state"] == row
    wire = list(transport[0]["questions"].values())
    assert [q["instructions"] for q in wire] == [
        "Evaluate Containers for Metal container.", "Evaluate Shelves for Metal container."]
    assert all("for_each" not in q and "output" not in q for q in wire)
    if keyed:
        assert isinstance(result["fits"], dict)
        assert list(result["fits"]) == ["category_7", "category_2"]
        answers = list(result["fits"].values())
    else:
        assert isinstance(result["fits"], list)
        answers = result["fits"]
    assert [item["value"] for item in answers] == ["Containers", "Shelves"]
    fields = {"choose": {"choice", "confidence", "probabilities"},
              "score": {"score", "confidence", "probabilities"},
              "true_false": {"probability_true", "true_criteria"}}[kind]
    assert all(set(item) == {"value", *fields} for item in answers)
    assert (row, definitions) == original


@pytest.mark.parametrize("method", ["choose", "score", "true_false", "decisions", "answers"])
@pytest.mark.parametrize("keyed", [False, True])
def test_blank_candidate_strings_preserve_empty_slots_without_provider_questions(method, keyed, transport):
    kind = "score" if method in {"decisions", "answers"} else method
    definition = expanded_question(kind)
    if method in {"decisions", "answers"}:
        definition["type"] = kind
    values = ["", "Containers", " \t\n", "Shelves", ""]
    keys = ["category_1", "category_2", "category_3", "category_4", "category_5"]
    candidates = dict(zip(keys, values)) if keyed else values
    row = {"Product Description": "Metal container", "Candidate Categories": candidates}
    original = copy.deepcopy(row)

    result = getattr(ai, method)(row, {"fits": definition}, api_key="synthetic-key")

    assert len(transport) == 1
    assert [question["instructions"] for question in transport[0]["questions"].values()] == [
        "Evaluate Containers for Metal container.", "Evaluate Shelves for Metal container."]
    if keyed:
        assert list(result["fits"]) == keys
    answers = list(result["fits"].values()) if keyed else result["fits"]
    assert len(answers) == 5
    assert answers[0] == answers[2] == answers[4] == {}
    assert [answers[index]["value"] for index in (1, 3)] == ["Containers", "Shelves"]
    answers[0]["mutated"] = True
    assert answers[2] == answers[4] == {}
    assert row == original


def test_varying_candidates_preserve_each_rows_collection_shape_keys_and_fixed_answers(transport):
    definitions = {
        "fits": expanded_question(type="score"),
        "repeat": {**NOUL["repeat"], "type": "true_false"},
    }
    rows = [
        {"Product Description": "first", "Candidate Categories": ["Containers", "Containers", "Shelves", ""]},
        {"Product Description": "second", "Candidate Categories": {"category_7": "Shelves", "category_2": "Storage", "category_3": " "}},
        {"Product Description": "third", "Candidate Categories": []},
        {"Product Description": "fourth", "Candidate Categories": {}},
    ]
    result = ai.answers(rows, definitions, api_key="synthetic-key", threads=1)

    assert [list(row) for row in result] == [["fits", "repeat"]] * 4
    assert [len(row["fits"]) for row in result] == [4, 3, 0, 0]
    assert [item["value"] for item in result[0]["fits"][:3]] == ["Containers", "Containers", "Shelves"]
    assert result[0]["fits"][3] == {}
    assert list(result[1]["fits"]) == ["category_7", "category_2", "category_3"]
    assert result[1]["fits"]["category_7"]["value"] == "Shelves"
    assert result[1]["fits"]["category_2"]["value"] == "Storage"
    assert result[1]["fits"]["category_3"] == {}
    assert result[2]["fits"] == []
    assert result[3]["fits"] == {}
    assert [len(call["questions"]) for call in transport] == [4, 3, 1, 1]
    assert all(row["repeat"]["probability_true"] == 0.94 for row in result)
    result[0]["fits"][0]["probabilities"]["Cosmetic"] = 1
    assert result[0]["fits"][1]["probabilities"]["Cosmetic"] == 0.0


@pytest.mark.parametrize("candidates,expected", [
    ([], []), ({}, {}), (["", " \t\n"], [{}, {}]),
    ({"category_1": "", "category_2": "  "}, {"category_1": {}, "category_2": {}}),
])
def test_empty_or_blank_only_expansion_needs_no_credentials_or_catalog(candidates, expected, transport, monkeypatch):
    monkeypatch.setattr(ai_config, "resolve", lambda *a, **kw: pytest.fail("Empty expansion needs no config"))
    result = ai.score({"Candidate Categories": candidates}, {"fits": expanded_question()})
    assert result == {"fits": expected}
    assert result["fits"] is not candidates
    assert transport == []


@pytest.mark.parametrize("output,expected", [(None, "fits"), ("", "fits"), ("  ", "fits"),
                                              ("Category Fits", "Category Fits"), (["Category Fits"], "Category Fits")])
def test_expanded_output_has_one_stable_destination(output, expected):
    assert ai._output_columns({"fits": expanded_question(output=output)}, "score") == [expected]


@pytest.mark.parametrize("output", [[], ["one", "two"], ["one", "two", "three"], [""], [4], 4])
def test_expanded_output_rejects_invalid_projection(transport, output):
    with pytest.raises(ValueError):
        ai.score({"Candidate Categories": []}, {"fits": expanded_question(output=output)})
    assert transport == []


def test_expanded_and_ordinary_destinations_cannot_collide(transport):
    with pytest.raises(ValueError, match="unique"):
        ai.score({}, {"ordinary": SCORE["severity"], "fits": expanded_question(output="ordinary_confidence")})
    assert transport == []


def test_row_templates_without_for_each_render_recursive_descriptions_and_score_probability_labels(transport):
    questions = {
        "score": {"type": "score", "instructions": {"question": ["Fit for {{ Proposed_Category }}?", {"detail": "{{ Detail }}"}]},
                  "criteria": ["No {{ Proposed_Category }} fit", "Partial {{ Proposed_Category }} fit", "Full {{ Proposed_Category }} fit"]},
        "choice": {"type": "choose", "instructions": "Choose for {{ Proposed_Category }}", "criteria": {
            "first": {"description": ["Suitable for {{ Proposed_Category }}"]}, "second": None}},
        "true_false": {"type": "true_false", "instructions": "Fit for {{ Proposed_Category }}?", "criteria": {
            "true": {"description": "Fits {{ Proposed_Category }}", "examples": ["{{ Detail }}"]}, "false": "Does not fit {{ Proposed_Category }}"}},
    }
    original = copy.deepcopy(questions)
    result = ai.answers({"Proposed Category": "Storage", "Detail": "Stackable"}, questions, api_key="synthetic-key")
    wire = transport[0]["questions"]

    assert wire["score"]["instructions"] == {"question": ["Fit for Storage?", {"detail": "Stackable"}]}
    assert list(result["score"]["probabilities"]) == ["No Storage fit", "Partial Storage fit", "Full Storage fit"]
    assert wire["choice"]["criteria"] == {"first": {"description": ["Suitable for Storage"]}, "second": None}
    assert result["true_false"]["true_criteria"] == {"description": "Fits Storage", "examples": ["Stackable"]}
    assert wire["true_false"]["criteria"]["false"] == "Does not fit Storage"
    assert questions == original


def test_substitution_is_single_pass_and_local_variable_takes_precedence(transport):
    row = {"Product Description": "{{ Missing }}", "category": "not the candidate",
           "Candidate Categories": ["{{ Other_Missing }}"]}
    result = ai.score(row, {"fits": expanded_question()}, api_key="synthetic-key")
    wire = next(iter(transport[0]["questions"].values()))
    assert wire["instructions"] == "Evaluate {{ Other_Missing }} for {{ Missing }}."
    assert result["fits"][0]["value"] == "{{ Other_Missing }}"


@pytest.mark.parametrize("keyed", [False, True])
def test_structured_candidate_values_are_preserved_and_rendered_as_json(keyed, transport):
    candidates = [{"name": "Containers", "levels": [1, 2]}, None, 7, 0, False, {}, []]
    keys = ["structured", "null", "number", "zero", "false", "empty_dict", "empty_list"]
    row = {"Candidate Categories": dict(zip(keys, candidates)) if keyed else candidates}
    definition = expanded_question(instructions="Candidate {{ category }}")
    result = ai.score(row, {"fits": definition}, api_key="synthetic-key")
    answers = list(result["fits"].values()) if keyed else result["fits"]
    assert [item["value"] for item in answers] == candidates
    assert [q["instructions"] for q in transport[0]["questions"].values()] == [
        'Candidate {"name":"Containers","levels":[1,2]}', "Candidate null", "Candidate 7",
        "Candidate 0", "Candidate false", "Candidate {}", "Candidate []"]
    answers[0]["value"]["levels"].append(3)
    assert candidates[0]["levels"] == [1, 2]


@pytest.mark.parametrize("for_each", [None, [], {}, {"values": "Candidates"}, {"variable": "category"},
    {"values": ["Containers"], "variable": "category"}, {"values": {"first": "Containers"}, "variable": "category"},
    {"values": "", "variable": "category"}, {"values": "Candidates", "variable": ""},
    {"values": "Candidates", "variable": "1category"}, {"values": "Candidates", "variable": "Category Name"},
    {"values": "Candidates", "variable": "category", "unknown": True}])
def test_invalid_expansion_definitions_fail_before_credentials_or_requests(for_each, transport):
    with pytest.raises(ValueError):
        ai.score({}, {"fits": expanded_question(for_each=for_each)})
    assert transport == []


@pytest.mark.parametrize("bad_row", [
    {"Product Description": "missing candidates"},
    {"Product Description": "string candidates", "Candidate Categories": '["Containers"]'},
    {"Product Description": "null candidates", "Candidate Categories": None},
    {"Product Description": "number candidates", "Candidate Categories": 4},
    {"Product Description": "invalid key", "Candidate Categories": {1: "Containers"}},
    {"Product Description": "nonfinite candidate", "Candidate Categories": [float("nan")]},
    {"Candidate Categories": ["Containers"]},
    {"Product Description": "first alias", "Product_Description": "second alias", "Candidate Categories": ["Containers"]},
])
def test_all_expanded_rows_are_validated_before_any_provider_call(bad_row, transport):
    valid = {"Product Description": "valid first", "Candidate Categories": ["Containers"]}
    with pytest.raises(ValueError):
        ai.score([valid, bad_row], {"fits": expanded_question()}, api_key="synthetic-key")
    assert transport == []


def test_template_rendering_must_not_create_duplicate_score_probability_labels(transport):
    definitions = {"fit": {"instructions": "Evaluate fit", "criteria": ["{{ First }}", "{{ Second }}", "Other"]}}
    rows = [{"First": "Low", "Second": "High"}, {"First": "Same", "Second": "Same"}]
    with pytest.raises(ValueError):
        ai.score(rows, definitions, api_key="synthetic-key")
    assert transport == []


def test_cache_uses_rendered_questions_with_identical_provider_state_and_distinct_row_context(transport):
    definitions = {"fits": expanded_question(instructions="Evaluate {{ category }} for {{ Manufacturer }}")}
    contexts = [
        {"Manufacturer": "Acme", "Candidate Categories": ["Containers"]},
        {"Manufacturer": "Other", "Candidate Categories": ["Shelves", "Storage"]},
        {"Manufacturer": "Acme", "Candidate Categories": ["Containers"]},
    ]
    result = ai._run(["same product"] * 3, definitions, "score", contexts=contexts,
                     api_key="synthetic-key", model=None, provider=None, protocol=None, threads=1,
                     timeout=None, retries=None, cache=True, cache_ttl=None)
    assert len(transport) == 2
    assert all(call["state"] == "same product" for call in transport)
    assert [len(row["fits"]) for row in result] == [1, 2, 1]
    assert [q["instructions"] for q in transport[1]["questions"].values()] == [
        "Evaluate Shelves for Other", "Evaluate Storage for Other"]
    result[0]["fits"][0]["value"] = "mutated"
    assert result[2]["fits"][0]["value"] == "Containers"


def test_generated_question_identifiers_cannot_overwrite_user_questions(transport):
    definitions = {"fits": expanded_question(type="score"),
                   "_wrangles_question_0": {**NOUL["repeat"], "type": "true_false"},
                   "_wrangles_question_1": {**NOUL["repeat"], "type": "true_false"}}
    result = ai.answers({"Product Description": "product", "Candidate Categories": ["Containers", "Storage"]},
                        definitions, api_key="synthetic-key")
    assert list(result) == ["fits", "_wrangles_question_0", "_wrangles_question_1"]
    assert len(transport[0]["questions"]) == 4
    assert len(result["fits"]) == 2
    assert result["_wrangles_question_0"] == result["_wrangles_question_1"] == {"probability_true": 0.94, "true_criteria": ""}


def test_cached_wire_answers_are_projected_with_each_rows_own_candidate_value_and_key(transport):
    definitions = {"fits": expanded_question(instructions="Evaluate the input without a candidate reference")}
    contexts = [{"Candidate Categories": ["Containers", ""]},
                {"Candidate Categories": {"category_1": " ", "category_7": "Shelves"}},
                {"Candidate Categories": {"category_2": {"name": "Storage"}, "category_3": "", "category_4": "\t"}}]
    result = ai._run(["same product"] * 3, definitions, "score", contexts=contexts,
                     api_key="synthetic-key", model=None, provider=None, protocol=None, threads=1,
                     timeout=None, retries=None, cache=True, cache_ttl=None)
    assert len(transport) == 1
    assert result[0]["fits"][0]["value"] == "Containers"
    assert result[0]["fits"][1] == {}
    assert list(result[1]["fits"]) == ["category_1", "category_7"]
    assert result[1]["fits"]["category_1"] == {}
    assert result[1]["fits"]["category_7"]["value"] == "Shelves"
    assert list(result[2]["fits"]) == ["category_2", "category_3", "category_4"]
    assert result[2]["fits"]["category_3"] == result[2]["fits"]["category_4"] == {}
    assert result[2]["fits"]["category_2"]["value"] == {"name": "Storage"}
    result[1]["fits"]["category_7"]["probabilities"]["Cosmetic"] = 1
    assert result[2]["fits"]["category_2"]["probabilities"]["Cosmetic"] == 0.0
    result[2]["fits"]["category_2"]["value"]["name"] = "mutated"
    assert contexts[2]["Candidate Categories"]["category_2"] == {"name": "Storage"}


@pytest.mark.parametrize("row", [{}, {"Proposed Category": "First", "Proposed_Category": "Second"}])
def test_missing_or_ambiguous_plain_template_column_fails_before_requests(row, transport):
    with pytest.raises(ValueError, match="Proposed_Category"):
        ai.true_false(row, {"fit": {"instructions": "Fit for {{ Proposed_Category }}?"}})
    assert transport == []


def test_unreferenced_ambiguous_alias_does_not_reject_plain_questions(transport):
    result = ai.true_false({"Unused Field": "First", "Unused_Field": "Second"}, NOUL, api_key="synthetic-key")
    assert result["repeat"]["probability_true"] == 0.94
    assert len(transport) == 1
