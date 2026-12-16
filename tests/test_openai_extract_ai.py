from copy import deepcopy

import json
import logging

import pandas as pd
import pytest
import requests
import wrangles.extract as extract
from wrangles import ai_config
from wrangles import ai_cache, api_config
from wrangles import recipe


@pytest.fixture(autouse=True)
def _clear_result_cache():
    ai_cache.clear()
    yield
    ai_cache.clear()


class _Response:
    def __init__(self, body, ok=True, status_code=200, headers=None):
        self._body = body
        self.ok = ok
        self.status_code = status_code
        self.headers = headers or {}

    def json(self):
        return self._body


def test_extract_ai_uses_responses_structured_outputs(monkeypatch, caplog):
    calls = []
    body = {
        "output": [
            {
                "type": "message",
                "content": [
                    {
                        "type": "output_text",
                        "text": '{"length":"25mm"}',
                    }
                ],
            }
        ]
    }

    def post(**kwargs):
        calls.append(kwargs)
        return _Response(body)

    monkeypatch.setattr(extract._openai_responses._requests, "post", post)

    with caplog.at_level(logging.WARNING, logger="wrangles.openai_responses"):
        result = extract.ai(
            "wrench 25mm",
            "key",
            output={
                "length": {
                    "type": "string",
                    "description": "Any length in the input",
                    "examples": ["25mm"],
                }
            },
            model="gpt-5.4-mini",
            seed=1,
            threads=1,
        )

    payload = calls[0]["json"]
    schema = payload["text"]["format"]["schema"]
    assert result == {"length": "25mm"}
    assert calls[0]["url"] == "https://api.openai.com/v1/responses"
    assert payload["model"] == "gpt-5.4-mini"
    assert payload["reasoning"] == {"effort": "none"}
    assert payload["text"]["verbosity"] == "low"
    assert payload["text"]["format"]["strict"] is True
    assert payload["store"] is True
    assert "tools" not in payload
    assert "include" not in payload
    assert calls[0]["timeout"] == 12
    assert "seed" not in payload
    assert "Ignored legacy OpenAI parameter 'seed'" in caplog.text
    assert "examples" not in schema["properties"]["length"]
    assert 'examples are ["25mm"]' in payload["instructions"]
    assert schema["required"] == ["length"]
    assert schema["additionalProperties"] is False


def test_extract_ai_recipe_array_without_items_accepts_scalar_values(monkeypatch):
    values = ["banana", 2.5, False]
    requests_sent = []

    def post(**kwargs):
        requests_sent.append(kwargs["json"])
        return _Response({"output": [{
            "type": "message",
            "content": [{"type": "output_text", "text": json.dumps({"values": values})}],
        }]})

    monkeypatch.setattr(extract._openai_responses._requests, "post", post)
    result = recipe.run(
        {"wrangles": [{"extract.ai": {
            "input": "Description",
            "api_key": "offline",
            "output": {"values": {"type": "array"}},
        }}]},
        dataframe=pd.DataFrame({"Description": ["banana, 2.5, false"]}),
        variables={"applied_permission_group": None},
    )

    assert len(requests_sent) == 1
    field = requests_sent[0]["text"]["format"]["schema"]["properties"]["values"]
    assert set(field["type"]) == {"array", "null"}
    assert set(field["items"]["type"]) == {"string", "number", "boolean"}
    assert result.at[0, "values"] == values


@pytest.mark.parametrize("source,provider_value,expected_cell", [
    ("The whole numbers are 3 and 2.", [3, 2], [3, 2]),
    ("3.141 is pi, 2.718 is e", None, ""),
], ids=["integer-array", "no-integer-evidence"])
def test_saved_integer_array_schema_and_recipe_column(monkeypatch, source, provider_value, expected_cell):
    def unexpected_connection(*args, **kwargs):
        pytest.fail("The saved integer-array test attempted a network connection")

    monkeypatch.setattr("socket.socket.connect", unexpected_connection)
    monkeypatch.setenv("WRANGLES_AI_CONFIG", str(ai_config._PACKAGED_CONFIG))
    saved = {"Columns": ["Find", "Type", "Items"], "Data": [["Numbers", "array", "integer"]]}
    monkeypatch.setattr(extract._data, "model_content", lambda model_id: saved)
    requests_sent = []

    def post(**kwargs):
        requests_sent.append(kwargs["json"])
        return _Response({"output_text": json.dumps({"Numbers": provider_value})})

    monkeypatch.setattr(extract._openai_responses._requests, "post", post)
    frame = recipe.run(
        {"wrangles": [{"extract.ai": {"model_id": "saved-integer-array", "api_key": "offline", "cache": False}}]},
        dataframe=pd.DataFrame({"data": [source]}),
        variables={"applied_permission_group": None},
    )
    assert len(requests_sent) == 1
    schema = requests_sent[0]["text"]["format"]["schema"]
    assert "Numbers" in schema["required"]
    assert set(schema["properties"]["Numbers"]["type"]) == {"array", "null"}
    assert schema["properties"]["Numbers"]["items"] == {"type": "integer"}
    cell = frame.at[0, "Numbers"]
    assert cell == expected_cell
    if isinstance(expected_cell, list):
        assert all(type(value) is int for value in cell)


@pytest.mark.parametrize("store", [None, False, True])
def test_extract_ai_recipe_preserves_response_storage_override(monkeypatch, store):
    calls = []
    body = {
        "output": [{
            "type": "message",
            "content": [{"type": "output_text", "text": '{"length":"25mm"}'}],
        }]
    }
    monkeypatch.setattr(
        extract._openai_responses._requests,
        "post",
        lambda **kwargs: calls.append(kwargs) or _Response(body),
    )
    settings = {
        "input": "Description",
        "api_key": "key",
        "output": {"length": {"type": "string"}},
    }
    if store is not None:
        settings["store"] = store

    result = recipe.run(
        {"wrangles": [{"extract.ai": settings}]},
        dataframe=pd.DataFrame({"Description": ["wrench 25mm"]}),
        variables={"applied_permission_group": None},
    )

    assert result["length"].tolist() == ["25mm"]
    assert len(calls) == 1
    assert calls[0]["url"] == "https://api.openai.com/v1/responses"
    assert calls[0]["json"]["store"] is (True if store is None else store)


@pytest.mark.parametrize("via_recipe", [False, True], ids=["python", "recipe"])
@pytest.mark.parametrize("required", [False, True], ids=["optional-field", "required-field"])
def test_responses_enforces_caller_storage_constraint(extraction_config, monkeypatch, via_recipe, required):
    config, save = extraction_config
    run = config["callers"]["wranglespy"]["operations"]["extract.ai"]["actions"]["run"]
    run.setdefault("defaults", {})["store"] = False
    rule = {"properties": {"store": {"const": False}}}
    if required:
        rule["required"] = ["store"]
    run["parameter_schema"] = {"allOf": [run.get("parameter_schema", {}), rule]}
    save()

    operations = api_config.export_catalog()["callers"]["wranglespy"]["operations"]
    choices = operations["extract.ai"]["actions"]["run"]["choices"]
    assert {choice["defaults"]["store"] for choice in choices if choice["api"] == "responses"} == {False}
    sent = []
    monkeypatch.setattr(extract._openai_responses._requests, "post", lambda **kwargs:
                        sent.append(kwargs["json"]["store"]) or _successful_extraction_response())

    def call(**options):
        settings = {"api_key": "offline", "cache": False, "output": {"length": {"type": "string"}}, **options}
        if via_recipe:
            frame = recipe.run(
                {"wrangles": [{"extract.ai": {"input": "data", **settings}}]},
                dataframe=pd.DataFrame({"data": ["wrench 25mm"]}),
                variables={"applied_permission_group": None},
            )
            return frame.at[0, "length"]
        return extract.ai("wrench 25mm", **settings)["length"]

    assert call() == "25mm"
    assert call(store=False) == "25mm"
    with pytest.raises(ValueError, match=r"store \(const\)"):
        call(store=True)
    assert sent == [False, False]


def test_catalog_rejects_a_storage_default_that_violates_policy(extraction_config):
    config, save = extraction_config
    responses = config["providers"]["openai"]["apis"]["responses"]
    responses["parameter_schema"]["properties"]["store"] = {"const": False}
    save()

    with pytest.raises(ValueError, match=r"store \(const\)"):
        api_config.export_catalog()


def test_closed_model_schema_enforces_its_own_storage_rule(extraction_config):
    config, save = extraction_config
    for action in config["operations"]["extract.ai"]["actions"].values():
        action["defaults"]["store"] = False
    model = config["providers"]["openai"]["models"]["gpt-6-luna"]
    model["parameter_schema"] = {
        "properties": {"reasoning": True, "verbosity": True, "store": {"const": False}},
        "additionalProperties": False,
    }
    save()

    assert api_config.resolve("extract.ai").parameters["store"] is False
    with pytest.raises(ValueError, match=r"store \(const\)"):
        api_config.resolve("extract.ai", overrides={"store": True})


@pytest.mark.parametrize("configured_store", [True, False, None])
def test_extract_ai_storage_configuration_and_override_have_separate_caches(
    monkeypatch, tmp_path, configured_store
):
    config = ai_config.load()
    if configured_store is None:
        config["operations"]["extract.ai"]["actions"]["run"]["defaults"].pop("store")
    else:
        config["operations"]["extract.ai"]["actions"]["run"]["defaults"]["store"] = configured_store
    override = tmp_path / "ai.yml"
    override.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setenv("WRANGLES_AI_CONFIG", str(override))
    ai_config.clear_cache()

    calls = []
    body = {
        "output": [{
            "type": "message",
            "content": [{"type": "output_text", "text": '{"length":"25mm"}'}],
        }]
    }
    monkeypatch.setattr(
        extract._openai_responses._requests,
        "post",
        lambda **kwargs: calls.append(kwargs) or _Response(body),
    )
    arguments = {
        "input": "wrench 25mm",
        "api_key": "key",
        "output": {"length": {"type": "string"}},
        "threads": 1,
    }
    expected_default = configured_store is not False
    try:
        for _ in range(2):
            assert extract.ai(**arguments) == {"length": "25mm"}
            assert extract.ai(store=not expected_default, **arguments) == {"length": "25mm"}
    finally:
        ai_config.clear_cache()

    assert [call["json"]["store"] for call in calls] == [
        expected_default,
        not expected_default,
    ]


def test_extract_ai_web_search_returns_metadata_sources_and_caches_them(monkeypatch):
    calls = []
    body = {
        "output": [
            {
                "type": "web_search_call",
                "action": {
                    "type": "search",
                    "sources": [
                        {"type": "url", "url": "https://example.com/a"},
                        {
                            "type": "url",
                            "url": "https://example.com/b",
                            "title": "Source B",
                        },
                    ],
                },
            },
            {
                "type": "message",
                "content": [{
                    "type": "output_text",
                    "text": '{"output":"Acme"}',
                    "annotations": [
                        {
                            "type": "url_citation",
                            "url": "https://example.com/a",
                            "title": "Source A",
                        },
                        {
                            "type": "url_citation",
                            "url": "https://example.com/c",
                            "title": "Source C",
                        },
                    ],
                }],
            },
        ]
    }
    monkeypatch.setattr(
        extract._openai_responses._requests,
        "post",
        lambda **kwargs: calls.append(kwargs) or _Response(body),
    )
    arguments = {
        "input": "Who makes this product?",
        "api_key": "tenant-key",
        "output": "Manufacturer name",
        "web_search": True,
        "threads": 1,
    }

    first = extract.ai(**arguments)
    second = extract.ai(**arguments)

    assert first == {
        "output": "Acme",
        "web_search_sources": [
            {"title": "Source A", "url": "https://example.com/a"},
            {"title": "Source B", "url": "https://example.com/b"},
            {"title": "Source C", "url": "https://example.com/c"},
        ],
    }
    assert second == first
    assert len(calls) == 1
    payload = calls[0]["json"]
    assert payload["tools"] == [{"type": "web_search"}]
    assert payload["include"] == ["web_search_call.action.sources"]
    assert payload["tool_choice"] == "auto"
    assert "authorized evidence in addition to DATA" in payload["instructions"]


def test_extract_ai_web_search_preserves_expert_tool_settings(monkeypatch):
    calls = []
    body = {
        "output": [{
            "type": "message",
            "content": [{
                "type": "output_text",
                "text": '{"manufacturer":"Acme"}',
                "annotations": [],
            }],
        }]
    }
    monkeypatch.setattr(
        extract._openai_responses._requests,
        "post",
        lambda **kwargs: calls.append(kwargs) or _Response(body),
    )

    result = extract.ai(
        "Acme part",
        "key",
        output={"manufacturer": {"type": "string"}},
        web_search=True,
        tools=[{"type": "code_interpreter", "container": {"type": "auto"}}],
        include=["reasoning.encrypted_content"],
        tool_choice="required",
        threads=1,
    )

    assert result == {"manufacturer": "Acme", "web_search_sources": []}
    payload = calls[0]["json"]
    assert payload["tools"] == [
        {"type": "code_interpreter", "container": {"type": "auto"}},
        {"type": "web_search"},
    ]
    assert payload["include"] == [
        "reasoning.encrypted_content",
        "web_search_call.action.sources",
    ]
    assert payload["tool_choice"] == "required"


def test_extract_ai_web_search_failure_still_returns_empty_sources(monkeypatch):
    monkeypatch.setattr(
        extract._openai_responses._requests,
        "post",
        lambda **kwargs: _Response({
            "output": [
                {
                    "type": "web_search_call",
                    "action": {
                        "type": "search",
                        "sources": [{"url": "https://example.com/failure-source"}],
                    },
                },
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": "not json"}],
                },
            ]
        }),
    )

    result = extract.ai(
        "Acme part",
        "key",
        output="Manufacturer name",
        web_search=True,
        retries=0,
        threads=1,
    )

    assert result["web_search_sources"] == [{
        "title": "",
        "url": "https://example.com/failure-source",
    }]
    assert result["output"].startswith("Invalid structured response")


def test_extract_ai_malformed_response_json_returns_structured_failure(monkeypatch):
    class MalformedResponse(_Response):
        def json(self):
            raise json.JSONDecodeError("Malformed response body", "", 0)

    monkeypatch.setattr(
        extract._openai_responses._requests,
        "post",
        lambda **kwargs: MalformedResponse(None),
    )

    result = extract.ai(
        "Acme part",
        "key",
        output="Manufacturer name",
        web_search=True,
        retries=0,
        threads=1,
    )

    assert result["output"].startswith("Invalid structured response")
    assert result["web_search_sources"] == []


def test_extract_ai_malformed_retry_does_not_reuse_prior_response_sources(monkeypatch):
    class MalformedResponse(_Response):
        def json(self):
            raise json.JSONDecodeError("Malformed response body", "", 0)

    responses = [
        _Response({
            "output": [
                {
                    "type": "web_search_call",
                    "action": {
                        "type": "search",
                        "sources": [{"url": "https://example.com/stale-source"}],
                    },
                },
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": "not json"}],
                },
            ]
        }),
        MalformedResponse(None),
    ]
    monkeypatch.setattr(
        extract._openai_responses._requests,
        "post",
        lambda **kwargs: responses.pop(0),
    )
    monkeypatch.setattr(extract._openai_responses._time, "sleep", lambda delay: None)

    result = extract.ai(
        "Acme part",
        "key",
        output="Manufacturer name",
        web_search=True,
        retries=1,
        threads=1,
    )

    assert result["output"].startswith("Invalid structured response")
    assert result["web_search_sources"] == []
    assert responses == []


def test_extract_ai_web_search_validates_protocol_and_reserved_output():
    with pytest.raises(ValueError, match="only with protocol='responses'"):
        extract.ai(
            "Acme part",
            "key",
            output={"manufacturer": {"type": "string"}},
            web_search=True,
            protocol="chat_completions",
        )

    with pytest.raises(ValueError, match="web_search must be true or false"):
        extract.ai(
            "Acme part",
            "key",
            output={"manufacturer": {"type": "string"}},
            web_search="yes",
        )

    with pytest.raises(ValueError, match="is reserved"):
        extract.ai(
            "Acme part",
            "key",
            output={"web search sources": {"type": "string"}},
            web_search=True,
        )


def test_record_examples_are_stable_instructions_and_part_of_the_result_cache_key(monkeypatch):
    calls = []
    body = {
        "output": [{
            "type": "message",
            "content": [{
                "type": "output_text",
                "text": '{"color":"yellow"}',
            }],
        }]
    }
    monkeypatch.setattr(
        extract._openai_responses._requests,
        "post",
        lambda **kwargs: calls.append(kwargs) or _Response(body),
    )
    common = {
        "input": "yellow handle",
        "api_key": "key",
        "output": {"color": {"type": "string"}},
        "threads": 1,
    }

    extract.ai(
        record_examples=[{
            "input": "yellow grip",
            "output": {"color": "yellow"},
        }],
        **common,
    )
    extract.ai(
        record_examples=[{
            "input": "red grip",
            "output": {"color": "red"},
        }],
        **common,
    )

    assert len(calls) == 2
    assert "<record_example" in calls[0]["json"]["instructions"]
    assert calls[0]["json"]["prompt_cache_key"] != calls[1]["json"]["prompt_cache_key"]


def test_examples_remains_a_compatibility_alias_for_record_examples(monkeypatch):
    calls = []
    body = {
        "output": [{
            "type": "message",
            "content": [{
                "type": "output_text",
                "text": '{"color":"yellow"}',
            }],
        }]
    }
    monkeypatch.setattr(
        extract._openai_responses._requests,
        "post",
        lambda **kwargs: calls.append(kwargs) or _Response(body),
    )
    common = {
        "input": "yellow handle",
        "api_key": "key",
        "output": {"color": {"type": "string"}},
        "threads": 1,
    }

    result = extract.ai(
        examples=[{
            "name": "legacy Python alias",
            "input": "yellow grip",
            "output": {"color": "yellow"},
        }],
        **common,
    )

    assert result == {"color": "yellow"}
    assert "legacy Python alias" in calls[0]["json"]["instructions"]
    with pytest.raises(ValueError, match="not both"):
        extract.ai(
            examples=[{"input": "yellow", "output": {"color": "yellow"}}],
            record_examples=[{"input": "red", "output": {"color": "red"}}],
            **common,
        )


@pytest.mark.usefixtures("legacy_extraction_adapter")
def test_field_examples_are_stable_system_content_for_legacy_protocol(monkeypatch):
    calls = []
    body = {
        "choices": [{
            "message": {
                "tool_calls": [{
                    "function": {"arguments": '{"color":"yellow"}'}
                }]
            }
        }]
    }
    monkeypatch.setattr(
        extract._openai._requests,
        "post",
        lambda **kwargs: calls.append(kwargs) or _Response(body),
    )

    result = extract.ai(
        "yellow handle",
        "key",
        output={
            "color": {
                "type": "string",
                "examples": [{"input": "yellow grip", "output": "yellow"}],
            }
        },
        protocol="chat_completions",
        threads=1,
    )

    assert result == {"color": "yellow"}
    stable_content = "\n".join(
        message["content"]
        for message in calls[0]["json"]["messages"]
        if message["role"] == "system"
    )
    assert "<field_example" in stable_content
    assert "yellow grip" in stable_content


@pytest.mark.usefixtures("legacy_extraction_adapter")
def test_extract_ai_omits_reasoning_for_non_reasoning_models(monkeypatch):
    calls = []
    body = {
        "output": [
            {
                "type": "message",
                "content": [
                    {
                        "type": "output_text",
                        "text": '{"fruits":["bananas","lemons"]}',
                    }
                ],
            }
        ]
    }

    def post(**kwargs):
        calls.append(kwargs)
        return _Response(body)

    monkeypatch.setattr(extract._openai_responses._requests, "post", post)

    result = extract.ai(
        "I had 3 strawberries, 5 bananas and 2 lemons",
        "key",
        output={
            "fruits": {
                "type": "array",
                "description": "Return the names of any fruits that are yellow",
            }
        },
        model="gpt-4o-mini",
        threads=1,
    )

    payload = calls[0]["json"]
    assert result == {"fruits": ["bananas", "lemons"]}
    assert "reasoning" not in payload
    assert "verbosity" not in payload["text"]


@pytest.mark.parametrize(
    ("model", "supported"),
    [
        ("o3-mini", False),
        ("gpt-5", False),
        ("gpt-5-mini", False),
        ("gpt-5.1", True),
        ("gpt-5.4-mini", True),
        ("gpt-5.4-pro", False),
        ("gpt-6-luna", True),
        ("gpt-6-luna-2026-09-25", False),
        ("unknown-model", False),
    ],
)
def test_reasoning_none_model_compatibility(model, supported):
    assert extract._openai_responses.supports_reasoning_effort(model, "none") is supported


@pytest.mark.parametrize("reasoning", [None, {"effort": "low"}])
def test_extract_ai_default_model_capabilities_reach_request(monkeypatch, reasoning):
    calls = []
    monkeypatch.setattr(
        extract._openai_responses._requests,
        "post",
        lambda **kwargs: calls.append(kwargs) or _successful_extraction_response(),
    )

    assert extract.ai(
        "wrench 25mm", "key", output={"length": {"type": "string"}},
        reasoning=reasoning, threads=1,
    ) == {"length": "25mm"}

    payload = calls[0]["json"]
    assert payload["model"] == ai_config.extract_ai()["model"]
    assert payload["reasoning"] == (reasoning or {"effort": "none"})
    assert payload["text"]["verbosity"] == "low"


@pytest.mark.parametrize(
    "model, supported",
    [
        ("gpt-6-luna", True),
        (" GPT-6-LUNA-2026-09-25 ", False),
        ("gpt-6-luna-other", False),
        ("gpt-6-unknown", False),
        ("gpt-4o-mini", False),
        ("gpt-5.4-mini", True),
    ],
)
def test_model_reasoning_and_verbosity_capabilities(model, supported):
    assert extract._openai_responses.supports_reasoning(model) is supported
    assert extract._openai_responses.supports_low_verbosity(model) is supported


def test_extract_ai_scalar_output_returns_scalar_with_responses(monkeypatch):
    body = {
        "output": [
            {
                "type": "message",
                "content": [
                    {
                        "type": "output_text",
                        "text": '{"output":12}',
                    }
                ],
            }
        ]
    }

    monkeypatch.setattr(
        extract._openai_responses._requests,
        "post",
        lambda **kwargs: _Response(body),
    )

    result = extract.ai(
        "12 penguins",
        "key",
        output={
            "type": "number",
            "description": "The number of penguins",
        },
        threads=1,
    )

    assert result == 12


@pytest.mark.usefixtures("legacy_extraction_adapter")
def test_extract_ai_keeps_chat_completions_override(monkeypatch):
    calls = []

    def chatgpt(data, api_key, settings, url, timeout, retries):
        calls.append((data, api_key, settings, url, timeout, retries))
        return {"length": "25mm"}

    monkeypatch.setattr(extract._openai, "_chatGPT", chatgpt)

    result = extract.ai(
        "wrench 25mm",
        "key",
        output={"length": "Any length in the input"},
        url="https://api.openai.com/v1/chat/completions",
        threads=1,
    )

    settings = calls[0][2]
    assert result == {"length": "25mm"}
    assert calls[0][3] == "https://api.openai.com/v1/chat/completions"
    assert calls[0][4] == 12
    assert settings["tools"][0]["function"]["parameters"]["required"] == ["length"]


@pytest.mark.parametrize("via_recipe", [False, True])
@pytest.mark.parametrize("infer_protocol", [False, True])
@pytest.mark.usefixtures("legacy_extraction_adapter")
def test_extract_chat_sends_catalog_tuning_defaults(monkeypatch, via_recipe, infer_protocol):
    calls = []
    monkeypatch.setattr(
        extract._openai._requests, "post",
        lambda **kwargs: calls.append(kwargs) or _successful_extraction_response("chat_completions"),
    )
    selection = (
        {"url": "https://api.openai.com/v1/chat/completions"}
        if infer_protocol else {"protocol": "chat_completions"}
    )
    options = {
        "api_key": "key", "output": {"length": {"type": "string"}},
        "threads": 1, "cache": False, **selection,
    }
    if via_recipe:
        result = recipe.run(
            {"wrangles": [{"extract.ai": options}]},
            dataframe=pd.DataFrame({"data": ["wrench 25mm"]}),
        )
        assert result["length"].tolist() == ["25mm"]
    else:
        assert extract.ai("wrench 25mm", **options) == {"length": "25mm"}

    payload = calls[0]["json"]
    assert calls[0]["url"] == "https://api.openai.com/v1/chat/completions"
    assert payload["model"] == ai_config.resolve("extract.ai")["model"]
    # Chat function tools require an explicit none effort for the default model.
    assert payload["reasoning_effort"] == "none"
    assert payload["verbosity"] == "low"
    assert payload["tools"][0]["function"]["name"] == "parse_output"
    assert "reasoning" not in payload
    assert "text" not in payload


@pytest.mark.parametrize("saved_effort,explicit,expected_effort,expected_verbosity", [
    (None, {}, "none", "low"),
    ("low", {}, "low", "low"),
    ("low", {"reasoning": {"effort": "high"}, "verbosity": "high"}, "high", "high"),
    ("low", {"reasoning_effort": "medium"}, "medium", "low"),
    ("low", {"reasoning": {"effort": "none"}, "reasoning_effort": "high"}, "none", "low"),
    ("low", {"reasoning": "none", "reasoning_effort": "high"}, "none", "low"),
])
@pytest.mark.usefixtures("legacy_extraction_adapter")
def test_extract_chat_tuning_uses_saved_model_and_caller_precedence(
    extraction_config, monkeypatch, saved_effort, explicit, expected_effort, expected_verbosity,
):
    config, save = extraction_config
    config["providers"]["openai"]["models"]["saved-chat-model"] = {
        "apis": ["chat_completions"],
        "date_added": "2026_12_01", "date_updated": "2026_12_02", "status": "active", "default_for": [],
        "defaults": {"reasoning": {"effort": "medium"}, "text": {"verbosity": "medium"}},
        "protocol_defaults": {
            "chat_completions": {"reasoning": {"effort": "none"}, "text": {"verbosity": "low"}},
        },
        "parameter_schema": {"properties": {
            "reasoning": {"enum": ["none", "low", "medium", "high"]}, "verbosity": {"enum": ["low", "medium", "high"]},
        }},
    }
    save()
    saved_settings = {"GPTModel": "saved-chat-model"}
    if saved_effort is not None:
        saved_settings["ReasoningEffort"] = saved_effort
    monkeypatch.setattr(extract._data, "model_content", lambda model_id: {
        "Settings": saved_settings,
        "Columns": ["Find", "Type"], "Data": [["length", "string"]],
    })
    calls = []
    monkeypatch.setattr(
        extract._openai._requests, "post",
        lambda **kwargs: calls.append(kwargs) or _successful_extraction_response("chat_completions"),
    )
    assert extract.ai(
        "wrench 25mm", "key", model_id="saved-model",
        protocol="chat_completions", threads=1, cache=False, **explicit,
    ) == {"length": "25mm"}
    payload = calls[0]["json"]
    assert payload["model"] == "saved-chat-model"
    assert payload["reasoning_effort"] == expected_effort
    assert payload["verbosity"] == expected_verbosity
    assert "reasoning" not in payload
    assert "text" not in payload


@pytest.mark.parametrize("explicit", [
    {"reasoning": {"effort": "none"}, "verbosity": "low"},
    {"reasoning_effort": "none", "verbosity": "low"},
])
@pytest.mark.usefixtures("legacy_extraction_adapter")
def test_extract_chat_omits_unsupported_reasoning_and_verbosity(monkeypatch, caplog, explicit):
    calls = []
    monkeypatch.setattr(
        extract._openai._requests, "post",
        lambda **kwargs: calls.append(kwargs) or _successful_extraction_response("chat_completions"),
    )
    with caplog.at_level(logging.WARNING, logger="wrangles.extract"):
        assert extract.ai(
            "wrench 25mm", "key", model="gpt-4o-mini",
            output={"length": {"type": "string"}}, protocol="chat_completions",
            threads=1, cache=False, **explicit,
        ) == {"length": "25mm"}
    assert "reasoning_effort" not in calls[0]["json"]
    assert "verbosity" not in calls[0]["json"]
    assert "Ignoring reasoning effort" not in caplog.text
    assert "Ignoring 'verbosity' parameter" in caplog.text


def test_extract_ai_validates_responses_output_with_pydantic(monkeypatch):
    body = {
        "output": [
            {
                "type": "message",
                "content": [
                    {
                        "type": "output_text",
                        "text": '{"count":"not a number"}',
                    }
                ],
            }
        ]
    }

    monkeypatch.setattr(
        extract._openai_responses._requests,
        "post",
        lambda **kwargs: _Response(body),
    )

    result = extract.ai(
        "12 penguins",
        "key",
        output={
            "count": {
                "type": "integer",
                "description": "The number of penguins",
            }
        },
        threads=1,
    )

    assert "Invalid structured response" in result["count"]


def test_extract_ai_reports_rate_limit_diagnostics(monkeypatch):
    body = {
        "error": {
            "message": "Rate limit reached for requests per min.",
            "type": "requests",
            "code": "rate_limit_exceeded",
        }
    }
    headers = {
        "x-request-id": "req_123",
        "x-ratelimit-limit-requests": "500",
        "x-ratelimit-remaining-requests": "0",
        "x-ratelimit-reset-requests": "1s",
        "retry-after": "2",
    }

    monkeypatch.setattr(
        extract._openai_responses._requests,
        "post",
        lambda **kwargs: _Response(body, ok=False, status_code=429, headers=headers),
    )

    result = extract.ai(
        "wrench 25mm",
        "key",
        output={"length": {"type": "string", "description": "Any length"}},
        threads=1,
        retries=0,
    )

    assert "status=429" in result["length"]
    assert "limit=requests_per_minute" in result["length"]
    assert "request_id=req_123" in result["length"]
    assert "retry_after=2s" in result["length"]


def test_extract_ai_respects_retry_after_on_rate_limit(monkeypatch):
    calls = []
    sleeps = []
    rate_limit_body = {
        "error": {
            "message": "Rate limit reached for requests per min.",
            "type": "requests",
        }
    }
    success_body = {
        "output": [
            {
                "type": "message",
                "content": [
                    {
                        "type": "output_text",
                        "text": '{"length":"25mm"}',
                    }
                ],
            }
        ]
    }
    responses = [
        _Response(
            rate_limit_body,
            ok=False,
            status_code=429,
            headers={
                "x-ratelimit-remaining-requests": "0",
                "retry-after": "3",
            },
        ),
        _Response(success_body),
    ]

    def post(**kwargs):
        calls.append(kwargs)
        return responses.pop(0)

    monkeypatch.setattr(extract._openai_responses._requests, "post", post)
    monkeypatch.setattr(
        extract._openai_responses._time,
        "sleep",
        lambda delay: sleeps.append(delay),
    )

    result = extract.ai(
        "wrench 25mm",
        "key",
        output={"length": {"type": "string", "description": "Any length"}},
        threads=1,
        retries=1,
    )

    assert result == {"length": "25mm"}
    assert len(calls) == 2
    assert sleeps == [3.0]


def test_extract_ai_logs_success_rate_limit_header_summary(monkeypatch, caplog):
    extract._openai_responses._SUCCESS_STATS.clear()
    body = {
        "usage": {
            "input_tokens": 100,
            "output_tokens": 10,
            "total_tokens": 110,
            "input_tokens_details": {"cached_tokens": 75},
        },
        "output": [
            {
                "type": "message",
                "content": [
                    {
                        "type": "output_text",
                        "text": '{"length":"25mm"}',
                    }
                ],
            }
        ]
    }
    responses = [
        _Response(
            body,
            headers={
                "x-request-id": "req_1",
                "x-ratelimit-remaining-requests": "10",
                "x-ratelimit-remaining-tokens": "100",
                "x-ratelimit-reset-requests": "1s",
                "x-ratelimit-reset-tokens": "1s",
            },
        ),
        _Response(
            body,
            headers={
                "x-request-id": "req_2",
                "x-ratelimit-remaining-requests": "8",
                "x-ratelimit-remaining-tokens": "90",
                "x-ratelimit-reset-requests": "2s",
                "x-ratelimit-reset-tokens": "2s",
            },
        ),
    ]

    monkeypatch.setenv("WRANGLES_OPENAI_LOG_RATE_LIMITS", "true")
    monkeypatch.setenv("WRANGLES_OPENAI_LOG_EVERY", "2")
    monkeypatch.setattr(
        extract._openai_responses._requests,
        "post",
        lambda **kwargs: responses.pop(0),
    )

    with caplog.at_level(logging.INFO, logger="wrangles.openai_responses"):
        result = extract.ai(
            ["wrench 25mm", "bolt 25mm"],
            "key",
            output={"length": {"type": "string", "description": "Any length"}},
            threads=1,
        )

    summary = json.loads(
        next(record.message for record in caplog.records if "openai_rate_limit_summary" in record.message)
    )

    assert result == [{"length": "25mm"}, {"length": "25mm"}]
    assert summary["responses"] == 2
    assert summary["min_remaining_requests"] == 8
    assert summary["min_remaining_tokens"] == 90
    assert summary["latest_request_id"] == "req_2"
    assert summary["input_tokens"] == 200
    assert summary["output_tokens"] == 20
    assert summary["cached_tokens"] == 150
    assert summary["cache_hit_responses"] == 2


def test_ai_defaults_are_packaged_and_public():
    policy = ai_config.extract_ai()

    assert ai_config.config_path().is_file()
    assert policy["provider"] == "openai"
    assert policy["protocol"] == "responses"
    assert policy["model"] == "gpt-6-luna"
    assert policy["default_concurrency"] == 32
    assert policy["request_timeout_seconds"] == 12
    assert "total_deadline_seconds" not in policy
    assert policy["retries"] == 1
    assert policy["reasoning"] == {"effort": "none"}
    assert policy["store"] is True
    assert policy["cache"] == {
        "enabled": True,
        "ttl_seconds": 3600,
        "max_entries": 512,
        "max_value_bytes": 65536,
        "single_flight": True,
        "log_every": 100,
    }


@pytest.mark.parametrize("settings,reason", [
    ({"model": "gpt-4o"}, "gpt-4o is retired"),
    ({"model": "GPT-4o-MINI"}, "gpt-4o-mini is retired"),
    ({"model": "GPT-6-LUNA-2099-01-01"}, "Unknown model"),
    ({"protocol": "chat"}, "chat_completions is retired.*responses"),
    ({"protocol": "chat_completion"}, "chat_completions is retired.*responses"),
    ({"protocol": "chat_completions"}, "chat_completions is retired.*responses"),
    ({"url": "https://api.openai.com/v1/chat/completions"}, "chat_completions is retired.*responses"),
])
def test_packaged_extraction_blocks_retired_and_unknown_selections_before_http(monkeypatch, settings, reason):
    monkeypatch.setattr(extract._openai_responses._requests, "post", lambda **kw: pytest.fail("Unexpected HTTP request"))
    with pytest.raises(ValueError, match=reason):
        extract.ai("one", "key", output="length", cache=False, **settings)


def test_xl_saved_sol_runs_and_warns_once_for_all_rows(monkeypatch, caplog):
    monkeypatch.setattr(extract._data, "model_content", lambda _: {
        "Settings": {"GPTModel": " GpT-6-SoL ", "ReasoningEffort": "high"},
        "Columns": ["Find", "Type"], "Data": [["length", "string"]],
    })
    sent = []
    monkeypatch.setattr(extract._openai_responses._requests, "post",
                        lambda **kw: sent.append(kw["json"]) or _successful_extraction_response())
    with api_config.caller_context("wranglesxl"):
        extract.ai(["one", "two"], "key", model_id="saved", threads=1, cache=False)
    assert [(r["model"], r["reasoning"]["effort"]) for r in sent] == [("gpt-6-sol", "high")] * 2
    warnings = [r.message for r in caplog.records if "deprecated status" in r.message]
    assert len(warnings) == 1 and "gpt-6.1-terra" in warnings[0]


@pytest.mark.parametrize("via_recipe", [False, True])
@pytest.mark.parametrize("use_saved_model", [False, True])
@pytest.mark.parametrize("explicit_tuning", [False, True])
def test_extract_uses_selected_catalog_model_defaults(
    monkeypatch, tmp_path, via_recipe, use_saved_model, explicit_tuning
):
    config = ai_config.load()
    config["providers"]["openai"]["models"]["catalog-model"] = {
        "apis": ["responses"],
        "date_added": "2026_12_01", "date_updated": "2026_12_02", "status": "active",
        "default_for": [],
        "defaults": {
            "reasoning": {"effort": "medium"},
            "text": {"verbosity": "high"},
            "max_output_tokens": 256,
        },
        "parameter_schema": {"properties": {
            "reasoning": {"enum": ["none", "low", "medium"]}, "verbosity": {"enum": ["low", "medium", "high"]},
        }},
    }
    override = tmp_path / "ai.yml"
    override.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setenv("WRANGLES_AI_CONFIG", str(override))
    ai_config.clear_cache()
    calls = []
    monkeypatch.setattr(
        extract._openai_responses._requests, "post",
        lambda **kwargs: calls.append(kwargs) or _successful_extraction_response(),
    )
    settings = {"api_key": "key", "threads": 1, "cache": False}
    if use_saved_model:
        settings.update(model_id="saved-definition")
        monkeypatch.setattr(extract._data, "model_content", lambda model_id: {
            "Settings": {"GPTModel": "catalog-model"},
            "Columns": ["Find", "Type"],
            "Data": [["length", "string"]],
        })
    else:
        settings.update(model="catalog-model", output={"length": {"type": "string"}})
    if explicit_tuning:
        settings.update(reasoning={"effort": "low"}, verbosity="medium", max_output_tokens=128)
    try:
        if via_recipe:
            result = recipe.run(
                {"wrangles": [{"extract.ai": {"input": "data", **settings}}]},
                dataframe=pd.DataFrame({"data": ["wrench 25mm"]}),
            )
            assert result["length"].tolist() == ["25mm"]
        else:
            assert extract.ai("wrench 25mm", **settings) == {"length": "25mm"}
        payload = calls[0]["json"]
        assert payload["model"] == "catalog-model"
        assert payload["reasoning"] == {"effort": "low" if explicit_tuning else "medium"}
        assert payload["text"]["verbosity"] == ("medium" if explicit_tuning else "high")
        assert payload["max_output_tokens"] == (128 if explicit_tuning else 256)
    finally:
        ai_config.clear_cache()


@pytest.fixture
def extraction_config(monkeypatch, tmp_path):
    monkeypatch.setattr("wrangles.auth.get_applied_permission_group", lambda: None)
    config = ai_config.load()
    override = tmp_path / "ai-caller.yml"

    def save():
        override.write_text(json.dumps(config), encoding="utf-8")
        monkeypatch.setenv("WRANGLES_AI_CONFIG", str(override))
        ai_config.clear_cache()

    yield config, save
    ai_config.clear_cache()


@pytest.mark.parametrize("reasoning,verbosity,expected_reasoning,expected_verbosity", [
    (None, None, {"effort": "none"}, "medium"),
    ({"effort": "low"}, "high", {"effort": "low"}, "high"),
    ({"effort": "high"}, "medium", {"effort": "high"}, "medium"),
    (None, "low", {"effort": "none"}, None),
])
def test_extract_sends_reasoning_and_checks_verbosity_enum(
    extraction_config, monkeypatch, reasoning, verbosity, expected_reasoning, expected_verbosity,
):
    config, save = extraction_config
    model = config["providers"]["openai"]["models"]["gpt-6-luna"]
    model["parameter_schema"]["properties"] = {
        "reasoning": {"enum": ["none", "low"]}, "verbosity": {"enum": ["medium", "high"]},
    }
    model["defaults"]["text"]["verbosity"] = "medium"
    save()
    calls = []
    monkeypatch.setattr(
        extract._openai_responses._requests, "post",
        lambda **kwargs: calls.append(kwargs) or _successful_extraction_response(),
    )
    assert extract.ai(
        "wrench 25mm", "key", output={"length": {"type": "string"}},
        reasoning=reasoning, verbosity=verbosity, cache=False,
    ) == {"length": "25mm"}
    payload = calls[0]["json"]
    assert payload.get("reasoning") == expected_reasoning
    assert payload["text"].get("verbosity") == expected_verbosity


@pytest.mark.parametrize("verbosity,expected", [(None, "high"), ("medium", "medium")])
def test_extract_text_options_preserve_schema_and_named_verbosity_precedence(
    extraction_config, monkeypatch, verbosity, expected,
):
    calls = []
    monkeypatch.setattr(
        extract._openai_responses._requests, "post",
        lambda **kwargs: calls.append(kwargs) or _successful_extraction_response(),
    )
    assert extract.ai(
        "wrench 25mm", "key", output={"length": {"type": "string"}},
        text={"verbosity": "high"}, verbosity=verbosity, cache=False,
    ) == {"length": "25mm"}
    text = calls[0]["json"]["text"]
    assert text["verbosity"] == expected
    assert text["format"]["type"] == "json_schema"
    assert "length" in text["format"]["schema"]["properties"]


@pytest.mark.parametrize("text", ["low", {"format": {"type": "text"}}])
def test_extract_rejects_invalid_text_and_schema_override(extraction_config, monkeypatch, text):
    calls = []
    monkeypatch.setattr(
        extract._openai_responses._requests, "post",
        lambda **kwargs: calls.append(kwargs) or _successful_extraction_response(),
    )
    with pytest.raises(ValueError, match="extract.ai (text must|controls text.format)"):
        extract.ai("wrench 25mm", "key", output={"length": {"type": "string"}}, text=text)
    assert calls == []


@pytest.mark.parametrize("effort", ["none", "minimal", "low", "medium", "high", "xhigh", "max"])
def test_extract_recipe_schema_accepts_flat_and_nested_reasoning(effort):
    import jsonschema
    import yaml

    schema = yaml.safe_load(recipe._recipe_wrangles.extract.ai.__doc__)
    jsonschema.validate(effort, schema["properties"]["reasoning"])
    jsonschema.validate({"effort": effort}, schema["properties"]["reasoning"])
    assert extract._openai_responses.supports_reasoning_effort("gpt-6-luna", "max")


def test_generated_recipe_schema_preserves_reasoning_forms(tmp_path, monkeypatch):
    import runpy
    from pathlib import Path
    import jsonschema
    import yaml

    root = Path(__file__).resolve().parents[1]
    (tmp_path / "recipe_base_schema.json").write_text(
        (root / "schema/recipe_base_schema.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    runpy.run_path(str(root / "schema/generate_recipe_schema.py"))
    schema = json.loads((tmp_path / "schema.json").read_text(encoding="utf-8"))
    validator = jsonschema.Draft7Validator(schema)
    settings = {"api_key": "test-key", "input": "data", "output": "length"}
    for value in ("none", "low", {"effort": "none"}, {"effort": "low", "summary": "auto"}):
        document = {"wrangles": [{"extract.ai": {**settings, "reasoning": value}}]}
        validator.validate(yaml.safe_load(yaml.safe_dump(document)))
    for value in (True, 1, [], "invalid", {"effort": "invalid"}):
        with pytest.raises(jsonschema.ValidationError) as error:
            validator.validate({"wrangles": [{"extract.ai": {**settings, "reasoning": value}}]})
        assert list(error.value.path) == ["wrangles", 0, "extract.ai", "reasoning"]


@pytest.mark.parametrize("protocol", ["responses", "chat_completions"])
@pytest.mark.parametrize("via_recipe", [False, True])
@pytest.mark.parametrize("effort", ["none", "low", "max"])
@pytest.mark.parametrize("saved_effort", [None, "low"])
@pytest.mark.usefixtures("legacy_extraction_adapter")
def test_extract_flat_and_nested_reasoning_have_identical_precedence(
    extraction_config, monkeypatch, protocol, via_recipe, effort, saved_effort,
):
    config, save = extraction_config
    config["operations"]["extract.ai"]["actions"]["run"]["defaults"]["reasoning"] = {"effort": "high"}
    save()
    saved_settings = {"GPTModel": "gpt-6-luna"}
    if saved_effort is not None:
        saved_settings["ReasoningEffort"] = saved_effort
    monkeypatch.setattr(extract._data, "model_content", lambda model_id: {
        "Settings": saved_settings,
        "Columns": ["Find", "Type"], "Data": [["length", "string"]],
    })
    calls = []
    monkeypatch.setattr(
        extract._openai_responses._requests, "post",
        lambda **kwargs: calls.append(kwargs) or _successful_extraction_response(protocol),
    )
    for reasoning in (effort, {"effort": effort}):
        if via_recipe:
            reasoning_yaml = (
                f"reasoning: {effort}" if isinstance(reasoning, str)
                else f"reasoning:\n      effort: {effort}"
            )
            result = recipe.run(
                f"""wrangles:
- extract.ai:
    input: data
    model_id: saved-definition
    api_key: key
    protocol: {protocol}
    threads: 1
    cache: false
    {reasoning_yaml}
""",
                dataframe=pd.DataFrame({"data": ["wrench 25mm"]}),
            )
            assert result["length"].tolist() == ["25mm"]
        else:
            assert extract.ai(
                "wrench 25mm", "key", model_id="saved-definition", protocol=protocol,
                reasoning=reasoning, threads=1, cache=False,
            ) == {"length": "25mm"}
    assert len(calls) == 2
    assert calls[0]["json"] == calls[1]["json"]
    payload = calls[0]["json"]
    if protocol == "responses":
        assert payload["reasoning"] == {"effort": effort}
    else:
        assert payload["reasoning_effort"] == effort


@pytest.mark.parametrize("reasoning", [True, 1, []])
@pytest.mark.parametrize("via_recipe", [False, True])
def test_extract_rejects_invalid_reasoning_before_saved_model_lookup(monkeypatch, reasoning, via_recipe):
    def unexpected_call(*args, **kwargs):
        pytest.fail("Invalid reasoning must fail before a model lookup or provider call")
    monkeypatch.setattr(extract._data, "model_content", unexpected_call)
    monkeypatch.setattr(extract._openai_responses._requests, "post", unexpected_call)
    settings = {"api_key": "key", "model_id": "saved-definition", "reasoning": reasoning}
    with pytest.raises(ValueError, match="reasoning must be an effort string .* or an object"):
        if via_recipe:
            recipe.run(
                {"wrangles": [{"extract.ai": {"input": "data", **settings}}]},
                dataframe=pd.DataFrame({"data": ["wrench 25mm"]}),
            )
        else:
            extract.ai("wrench 25mm", **settings)


@pytest.mark.parametrize("protocol", ["responses", "chat_completions"])
@pytest.mark.parametrize("explicit", [False, True])
@pytest.mark.usefixtures("legacy_extraction_adapter")
def test_extract_saved_model_resolves_runtime_defaults_and_warns_once(
    extraction_config, monkeypatch, caplog, protocol, explicit,
):
    config, save = extraction_config
    operation = config["operations"]["extract.ai"]["actions"]["run"]["defaults"]
    for key in ("default_concurrency", "request_timeout_seconds", "retries", "strict", "store", "cache"):
        operation.pop(key)
    config["providers"]["openai"]["models"]["saved-runtime-model"] = {
        "apis": ["responses", "chat_completions"],
        "date_added": "2026_12_01", "date_updated": "2026_12_02", "status": "deprecated", "default_for": [],
        "defaults": {
            "default_concurrency": 3, "request_timeout_seconds": 7,
            "retries": 0, "strict": False, "store": False,
            "cache": {"enabled": False}, "service_tier": "flex",
        },
    }
    save()
    monkeypatch.setattr(extract._data, "model_content", lambda model_id: {
        "Settings": {"GPTModel": "saved-runtime-model"},
        "Columns": ["Find", "Type"], "Data": [["length", "string"]],
    })
    requests = []
    batches = []
    transports = []
    monkeypatch.setattr(
        extract._openai_responses._requests, "post",
        lambda **kwargs: requests.append(kwargs) or _successful_extraction_response(protocol),
    )
    original_batch = extract._ai_cache.execute_batch

    def batch(*args, **kwargs):
        batches.append(kwargs)
        return original_batch(*args, **kwargs)

    monkeypatch.setattr(extract._ai_cache, "execute_batch", batch)
    transport_module = extract._openai_responses if protocol == "responses" else extract._openai
    transport_name = "call_structured" if protocol == "responses" else "_chatGPT"
    original_transport = getattr(transport_module, transport_name)

    def transport(*args, **kwargs):
        transports.append(args)
        return original_transport(*args, **kwargs)

    monkeypatch.setattr(transport_module, transport_name, transport)
    options = {
        "threads": 2, "timeout": 9, "retries": 2, "strict": True,
        "store": True, "cache": True, "service_tier": "auto",
    } if explicit else {}
    with caplog.at_level(logging.WARNING):
        result = extract.ai(
            ["wrench 25mm", "wrench 25mm"], "key", model_id="saved-definition",
            protocol=protocol, **options,
        )
    assert result == [{"length": "25mm"}, {"length": "25mm"}]
    assert batches[0]["max_workers"] == (2 if explicit else 3)
    assert batches[0]["policy"].enabled is explicit
    assert len(requests) == (1 if explicit else 2)
    assert transports[0][4:6] == ((9, 2) if explicit else (7, 0))
    payload = requests[0]["json"]
    assert payload["model"] == "saved-runtime-model"
    assert payload["service_tier"] == ("auto" if explicit else "flex")
    if protocol == "responses":
        assert payload["store"] is explicit
        assert payload["text"]["format"]["strict"] is explicit
    else:
        assert payload["tools"][0]["function"]["strict"] is explicit
    warnings = [record.message for record in caplog.records if "deprecated status" in record.message]
    assert len(warnings) == 1
    assert "saved-runtime-model" in warnings[0]
    assert "openai" in warnings[0]


def test_extract_runs_deprecated_default_model_and_warns_once(extraction_config, monkeypatch, caplog):
    config, save = extraction_config
    default_model = ai_config.resolve("extract.ai")["model"]
    model = config["providers"]["openai"]["models"][default_model]
    assert config["callers"]["wranglespy"]["operations"]["extract.ai"]["actions"]["run"]["default_selection"]["model"] == default_model
    model["status"] = "deprecated"
    save()
    calls = []
    monkeypatch.setattr(
        extract._openai_responses._requests, "post",
        lambda **kwargs: calls.append(kwargs) or _successful_extraction_response(),
    )
    with caplog.at_level(logging.WARNING):
        result = extract.ai(
            ["wrench 25mm", "bolt 25mm"], "key",
            output={"length": {"type": "string"}}, threads=1, cache=False,
        )
    assert result == [{"length": "25mm"}, {"length": "25mm"}]
    assert len(calls) == 2
    assert all(call["json"]["model"] == default_model for call in calls)
    warnings = [record.message for record in caplog.records if "deprecated status" in record.message]
    assert len(warnings) == 1
    assert default_model in warnings[0]
    assert "openai" in warnings[0]


@pytest.mark.usefixtures("legacy_extraction_adapter")
def test_extract_chat_uses_configured_base_prompt(extraction_config, monkeypatch):
    config, save = extraction_config
    config["operations"]["extract.ai"]["actions"]["run"]["defaults"]["prompt"]["instructions"] = "Use the configured source policy."
    save()
    calls = []
    monkeypatch.setattr(
        extract._openai_responses._requests, "post",
        lambda **kwargs: calls.append(kwargs) or _successful_extraction_response("chat_completions"),
    )
    extract.ai(
        "wrench 25mm", "key", output={"length": {"type": "string"}},
        protocol="chat_completions", instructions="Keep caller guidance.", cache=False,
    )
    messages = calls[0]["json"]["messages"]
    assert messages[0]["content"] == "Use the configured source policy."
    assert any("Use the function parse_output" in message["content"] for message in messages)
    assert any(message["content"] == "Keep caller guidance." for message in messages)


@pytest.mark.parametrize("configured,explicit", [
    ({"max_tokens": 256}, {"max_output_tokens": 128}),
    ({"max_output_tokens": 256}, {"max_tokens": 128}),
])
def test_extract_token_alias_overrides_use_caller_precedence(
    extraction_config, monkeypatch, configured, explicit,
):
    config, save = extraction_config
    config["providers"]["openai"]["models"]["gpt-6-luna"]["defaults"].update(configured)
    run = config["callers"]["wranglespy"]["operations"]["extract.ai"]["actions"]["run"]
    run["parameter_schema"] = {"required": ["max_output_tokens"]}
    save()
    calls = []
    monkeypatch.setattr(
        extract._openai_responses._requests, "post",
        lambda **kwargs: calls.append(kwargs) or _successful_extraction_response(),
    )
    extract.ai("wrench 25mm", "key", output={"length": {"type": "string"}}, cache=False, **explicit)
    assert calls[0]["json"]["max_output_tokens"] == 128


@pytest.mark.parametrize("temperature", [None, 0])
@pytest.mark.usefixtures("legacy_extraction_adapter")
def test_extract_chat_uses_configured_model_temperature(monkeypatch, tmp_path, temperature):
    config = ai_config.load()
    config["providers"]["openai"]["models"]["gpt-4o-mini"]["protocol_defaults"][
        "chat_completions"
    ]["temperature"] = 0.35
    override = tmp_path / "ai.yml"
    override.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setenv("WRANGLES_AI_CONFIG", str(override))
    ai_config.clear_cache()
    calls = []
    monkeypatch.setattr(
        extract._openai_responses._requests, "post",
        lambda **kwargs: calls.append(kwargs) or _successful_extraction_response("chat_completions"),
    )
    settings = {} if temperature is None else {"temperature": temperature}
    try:
        assert extract.ai(
            "wrench 25mm", "key", model="gpt-4o-mini", protocol="chat_completions",
            output={"length": {"type": "string"}}, threads=1, **settings,
        ) == {"length": "25mm"}
        assert calls[0]["json"]["temperature"] == (0.35 if temperature is None else 0)
    finally:
        ai_config.clear_cache()


@pytest.mark.parametrize("infer_protocol", [False, True])
@pytest.mark.usefixtures("legacy_extraction_adapter")
def test_extract_resolves_protocol_runtime_defaults_before_request(monkeypatch, tmp_path, infer_protocol):
    config = ai_config.load()
    operation_defaults = config["operations"]["extract.ai"]["actions"]["run"]["defaults"]
    for key in ("request_timeout_seconds", "strict", "cache"):
        operation_defaults.pop(key)
    config["providers"]["openai"]["models"]["gpt-4o-mini"]["protocol_defaults"][
        "chat_completions"
    ].update({"request_timeout_seconds": 7, "strict": False, "cache": {"enabled": False}})
    override = tmp_path / "ai.yml"
    override.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setenv("WRANGLES_AI_CONFIG", str(override))
    ai_config.clear_cache()
    calls = []

    def chatgpt(data, api_key, settings, url, timeout, retries):
        calls.append((settings, timeout, retries))
        return {"length": "25mm"}

    monkeypatch.setattr(extract._openai, "_chatGPT", chatgpt)
    selection = (
        {"url": "https://api.openai.com/v1/chat/completions"}
        if infer_protocol else {"protocol": "chat_completions"}
    )
    try:
        for _ in range(2):
            assert extract.ai(
                "wrench 25mm", "key", model="gpt-4o-mini",
                output={"length": {"type": "string"}}, threads=1, **selection,
            ) == {"length": "25mm"}
        assert len(calls) == 2  # The model's protocol disables the warm result cache.
        assert calls[0][0]["tools"][0]["function"]["strict"] is False
        assert calls[0][1:] == (7, 1)
    finally:
        ai_config.clear_cache()


@pytest.mark.parametrize("retries", [None, 0])
@pytest.mark.usefixtures("legacy_extraction_adapter")
def test_chat_preserves_temperature_and_resolves_retries(monkeypatch, extraction_config, retries):
    config, save = extraction_config
    config["callers"]["wranglespy"]["operations"]["extract.ai"]["actions"]["run"]["default_selection"].update(
        api="chat_completions", model="gpt-4o-mini",
    )
    save()
    calls = []

    def chatgpt(data, api_key, settings, url, timeout, retries):
        calls.append((settings, retries))
        return {"length": "25mm"}

    monkeypatch.setattr(extract._openai, "_chatGPT", chatgpt)
    try:
        assert extract.ai(
            "wrench 25mm", "key", output={"length": {"type": "string"}},
            threads=1, retries=retries,
        ) == {"length": "25mm"}
        assert calls[0][0]["temperature"] == 0.2
        assert calls[0][1] == (1 if retries is None else 0)
    finally:
        ai_config.clear_cache()


def test_extraction_uses_registry_model_capabilities(extraction_config):
    config, save = extraction_config
    config["providers"]["openai"]["models"]["team-model"] = {
        "date_added": "2026_12_01", "date_updated": "2026_12_02", "status": "active", "parameter_schema": {"properties": {"reasoning": {"enum": ["low"]}, "verbosity": False}},
    }
    save()
    responses = extract._openai_responses
    assert responses.supports_reasoning_effort("team-model", "low")
    assert not responses.supports_reasoning_effort("team-model", "none")
    assert not responses.supports_low_verbosity("team-model")


@pytest.mark.parametrize("protocol", ["responses", "chat_completions"])
@pytest.mark.parametrize(
    "configured_concurrency, threads, expected_workers",
    [
        pytest.param(4, None, 4, id="configured_default"),
        pytest.param(4, 2, 2, id="override_below_default"),
        pytest.param(4, 8, 8, id="override_above_default"),
        pytest.param(None, None, 32, id="missing_config_default"),
    ],
)
@pytest.mark.usefixtures("legacy_extraction_adapter")
def test_extract_ai_resolves_default_concurrency_and_thread_override(
    monkeypatch, extraction_config, protocol, configured_concurrency, threads, expected_workers
):
    config, save = extraction_config
    defaults = config["operations"]["extract.ai"]["actions"]["run"]["defaults"]
    if configured_concurrency is None:
        defaults.pop("default_concurrency")
    else:
        defaults["default_concurrency"] = configured_concurrency
    save()

    workers = []
    calls = []
    original_executor = ai_cache._futures.ThreadPoolExecutor

    def executor(**kwargs):
        workers.append(kwargs["max_workers"])
        return original_executor(**kwargs)

    monkeypatch.setattr(ai_cache._futures, "ThreadPoolExecutor", executor)
    monkeypatch.setattr(
        extract._openai_responses._requests,
        "post",
        lambda **kwargs: calls.append(kwargs) or _successful_extraction_response(protocol),
    )
    ai_config.clear_cache()
    try:
        thread_override = {} if threads is None else {"threads": threads}
        result = extract.ai(
            "wrench 25mm",
            "key",
            output={"length": {"type": "string"}},
            protocol=protocol,
            cache=False,
            **thread_override,
        )
    finally:
        ai_config.clear_cache()

    assert result == {"length": "25mm"}
    if protocol == "responses":
        assert calls[0]["json"]["store"] is True
    assert workers == [expected_workers]


def test_extract_ai_maps_or_rejects_legacy_responses_parameters(caplog):
    with caplog.at_level(logging.WARNING, logger="wrangles.openai_responses"):
        params = extract._openai_responses.sanitize_request_params(
            {"max_tokens": 100, "seed": 7}
        )

    assert params == {"max_output_tokens": 100}
    assert "Mapped legacy OpenAI parameter 'max_tokens'" in caplog.text
    assert "Ignored legacy OpenAI parameter 'seed'" in caplog.text

    with pytest.raises(ValueError, match="response_format"):
        extract._openai_responses.sanitize_request_params(
            {"response_format": {"type": "json_object"}}
        )

    with pytest.raises(ValueError, match="Both legacy 'max_tokens'"):
        extract._openai_responses.sanitize_request_params(
            {"max_tokens": 100, "max_output_tokens": 200}
        )


def test_extract_ai_rejects_unsupported_provider_and_protocol_conflicts():
    output = {"length": {"type": "string"}}

    with pytest.raises(ValueError, match="Unsupported extract.ai provider"):
        extract.ai("25mm", "key", output=output, provider="another-provider")

    with pytest.raises(ValueError, match="Chat Completions url"):
        extract.ai(
            "25mm",
            "key",
            output=output,
            protocol="responses",
            url="https://api.openai.com/v1/chat/completions",
        )


@pytest.mark.parametrize(
    ("setting", "value", "message"),
    [
        ("threads", 0, "threads"),
        ("retries", -1, "retries"),
        ("timeout", 0, "timeout"),
    ],
)
def test_extract_ai_validates_runtime_limits(setting, value, message):
    with pytest.raises(ValueError, match=message):
        extract.ai(
            "25mm",
            "key",
            output={"length": {"type": "string"}},
            **{setting: value},
        )


def _requests_response(body, status_code=200, headers=None):
    response = requests.Response()
    response.status_code = status_code
    response.headers.update(headers or {})
    response._content = json.dumps(body).encode("utf-8")
    response.encoding = "utf-8"
    return response


def _successful_extraction_response(protocol="responses", length="25mm"):
    output_text = json.dumps({"length": length})
    if protocol == "responses":
        body = {
            "output": [{
                "type": "message",
                "content": [{"type": "output_text", "text": output_text}],
            }]
        }
    else:
        body = {
            "choices": [{
                "message": {
                    "tool_calls": [{"function": {"arguments": output_text}}]
                }
            }]
        }
    return _requests_response(body)


@pytest.mark.parametrize("error_type", [requests.exceptions.Timeout, requests.exceptions.ConnectionError])
def test_extract_ai_retries_transport_error_then_succeeds(monkeypatch, error_type):
    calls = []
    sleeps = []

    def post(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise error_type("Temporary transport failure")
        return _requests_response({
            "output": [{
                "type": "message",
                "content": [{"type": "output_text", "text": '{"length":"25mm"}'}],
            }]
        })

    monkeypatch.setattr(extract._openai_responses._requests, "post", post)
    monkeypatch.setattr(extract._openai_responses._time, "sleep", sleeps.append)
    monkeypatch.setattr(extract._openai_responses._random, "uniform", lambda *args: 0)

    result = extract.ai(
        "wrench 25mm",
        "key",
        output={"length": {"type": "string"}},
        threads=1,
        retries=1,
    )

    assert result == {"length": "25mm"}
    assert len(calls) == 2
    assert sleeps == [1]


@pytest.mark.parametrize("retries", [0, 1, 2])
@pytest.mark.parametrize("error_type, expected_error", [
    (requests.exceptions.Timeout, "Timed Out"),
    (requests.exceptions.ConnectionError, "Connection failed on attempt {attempt}"),
])
def test_extract_ai_transport_error_exhausts_retries(monkeypatch, error_type, expected_error, retries):
    calls = []
    sleeps = []

    def post(**kwargs):
        calls.append(kwargs)
        raise error_type(f"Connection failed on attempt {len(calls)}")

    monkeypatch.setattr(extract._openai_responses._requests, "post", post)
    monkeypatch.setattr(extract._openai_responses._time, "sleep", sleeps.append)
    monkeypatch.setattr(extract._openai_responses._random, "uniform", lambda *args: 0)

    result = extract.ai(
        "wrench 25mm",
        "key",
        output={"length": {"type": "string"}},
        threads=1,
        retries=retries,
    )

    assert result == {"length": expected_error.format(attempt=retries + 1)}
    assert len(calls) == retries + 1
    assert sleeps == [1, 2][:retries]


@pytest.mark.parametrize("error_type", [requests.exceptions.Timeout, requests.exceptions.ConnectionError])
def test_extract_ai_transport_retries_keep_full_timeout(monkeypatch, error_type):
    calls = []
    sleeps = []
    now = [0.0]

    def post(**kwargs):
        calls.append(kwargs)
        if len(calls) <= 2:
            now[0] += kwargs["timeout"]
            raise error_type("Temporary transport failure")
        return _successful_extraction_response()

    def sleep(delay):
        sleeps.append(delay)
        now[0] += delay

    monkeypatch.setattr(extract._openai_responses._requests, "post", post)
    monkeypatch.setattr(extract._openai_responses._time, "monotonic", lambda: now[0])
    monkeypatch.setattr(extract._openai_responses._time, "sleep", sleep)
    monkeypatch.setattr(extract._openai_responses._random, "uniform", lambda *args: 0)

    result = extract.ai(
        "wrench 25mm",
        "key",
        output={"length": {"type": "string"}},
        threads=1,
        timeout=12,
        retries=2,
        cache=False,
    )

    assert result == {"length": "25mm"}
    assert [call["timeout"] for call in calls] == [12, 12, 12]
    assert sleeps == [1, 2]
    assert now[0] == 27


@pytest.mark.parametrize("status_code", [400, 401, 403])
def test_extract_ai_does_not_retry_permanent_http_error(monkeypatch, status_code):
    calls = []
    sleeps = []

    def post(**kwargs):
        calls.append(kwargs)
        return _requests_response(
            {"error": {"message": "Request rejected"}},
            status_code=status_code,
        )

    monkeypatch.setattr(extract._openai_responses._requests, "post", post)
    monkeypatch.setattr(extract._openai_responses._time, "sleep", sleeps.append)

    result = extract.ai(
        "wrench 25mm",
        "key",
        output={"length": {"type": "string"}},
        threads=1,
        retries=2,
    )

    assert f"status={status_code}" in result["length"]
    assert "message=Request rejected" in result["length"]
    assert len(calls) == 1
    assert sleeps == []


@pytest.mark.parametrize("protocol", ["responses", "chat_completions"])
@pytest.mark.parametrize("cache", [True, False])
@pytest.mark.usefixtures("legacy_extraction_adapter")
def test_extract_ai_invalid_model_fails_before_submitting_remaining_rows(
    monkeypatch, protocol, cache
):
    calls = []

    def post(**kwargs):
        calls.append(kwargs)
        return _requests_response(
            {
                "error": {
                    "message": "The model does not exist or you do not have access to it.",
                    "code": "model_not_found",
                }
            },
            status_code=404,
        )

    monkeypatch.setattr(extract._openai_responses._requests, "post", post)

    with pytest.raises(
        ValueError,
        match="OpenAI model 'missing-model' does not exist or is not accessible",
    ):
        extract.ai(
            ["first", "second", "third"],
            "key",
            output={"length": {"type": "string"}},
            model="missing-model",
            protocol=protocol,
            threads=3,
            retries=2,
            cache=cache,
        )

    assert len(calls) == 1


def test_extract_ai_retries_real_falsey_requests_response(monkeypatch):
    sleeps = []
    responses = [
        _requests_response(
            {"error": {"message": "Rate limit reached", "type": "requests"}},
            status_code=429,
            headers={"retry-after": "1"},
        ),
        _requests_response({
            "output": [{
                "type": "message",
                "content": [{"type": "output_text", "text": '{"length":"25mm"}'}],
            }]
        }),
    ]

    monkeypatch.setattr(
        extract._openai_responses._requests,
        "post",
        lambda **kwargs: responses.pop(0),
    )
    monkeypatch.setattr(
        extract._openai_responses._time,
        "sleep",
        lambda delay: sleeps.append(delay),
    )

    result = extract.ai(
        "wrench 25mm",
        "key",
        output={"length": {"type": "string"}},
        threads=1,
        retries=1,
    )

    assert result == {"length": "25mm"}
    assert sleeps == [1.0]
    assert responses == []


@pytest.mark.parametrize("protocol", ["responses", "chat_completions"])
@pytest.mark.usefixtures("legacy_extraction_adapter")
def test_extract_ai_retries_after_long_rate_limit_wait(monkeypatch, protocol):
    calls = []
    sleeps = []
    now = [0.0]

    def post(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            return _requests_response(
                {"error": {"message": "Rate limit reached", "type": "requests"}},
                status_code=429,
                headers={"retry-after": "20"},
            )
        return _successful_extraction_response(protocol)

    def sleep(delay):
        sleeps.append(delay)
        now[0] += delay

    monkeypatch.setattr(extract._openai_responses._requests, "post", post)
    monkeypatch.setattr(extract._openai_responses._time, "monotonic", lambda: now[0])
    monkeypatch.setattr(extract._openai_responses._time, "sleep", sleep)

    result = extract.ai(
        "wrench 25mm",
        "key",
        output={"length": {"type": "string"}},
        protocol=protocol,
        threads=1,
        timeout=12,
        retries=1,
    )

    assert result == {"length": "25mm"}
    assert [call["timeout"] for call in calls] == [12, 12]
    assert sleeps == [20]
    assert now[0] == 20


@pytest.mark.parametrize("protocol", ["responses", "chat_completions"])
@pytest.mark.parametrize("cache", [True, False])
@pytest.mark.usefixtures("legacy_extraction_adapter")
def test_extract_ai_processes_queued_rows_after_long_batch_runtime(monkeypatch, protocol, cache):
    calls = []
    started_at = []
    now = [0.0]

    def post(**kwargs):
        calls.append(kwargs)
        started_at.append(now[0])
        now[0] += 6
        return _successful_extraction_response(protocol, length=str(len(calls)))

    monkeypatch.setattr(extract._openai_responses._requests, "post", post)
    monkeypatch.setattr(extract._openai_responses._time, "monotonic", lambda: now[0])

    result = extract.ai(
        ["first", "second", "third", "fourth"],
        "key",
        output={"length": {"type": "string"}},
        protocol=protocol,
        threads=1,
        timeout=12,
        cache=cache,
    )

    assert result == [{"length": str(row)} for row in range(1, 5)]
    assert [call["timeout"] for call in calls] == [12, 12, 12, 12]
    assert started_at == [0, 6, 12, 18]
    assert now[0] == 24


@pytest.mark.usefixtures("legacy_extraction_adapter")
def test_legacy_chat_transport_retries_real_falsey_response(monkeypatch):
    calls = []
    sleeps = []
    responses = [
        _requests_response(
            {"error": {"message": "Rate limit reached", "type": "requests"}},
            status_code=429,
            headers={"retry-after": "1"},
        ),
        _requests_response({
            "choices": [{
                "message": {
                    "tool_calls": [{
                        "function": {"arguments": '{"length":"25mm"}'}
                    }]
                }
            }]
        }),
    ]

    monkeypatch.setattr(
        extract._openai._requests,
        "post",
        lambda **kwargs: calls.append(kwargs) or responses.pop(0),
    )
    monkeypatch.setattr(
        extract._openai_responses._time,
        "sleep",
        lambda delay: sleeps.append(delay),
    )

    result = extract.ai(
        "wrench 25mm",
        "key",
        output={"length": {"type": "string"}},
        protocol="chat_completions",
        threads=1,
        retries=1,
    )

    assert result == {"length": "25mm"}
    assert len(calls) == 2
    assert sleeps == [1.0]


@pytest.mark.parametrize("instruction_settings", [
    {"AdditionalMessages": "Normalize units."},
    {"GeneralInstructions": "Normalize units."},
    {"GeneralInstructions": "Normalize units.", "AdditionalMessages": "Normalize units."},
])
def test_saved_model_and_call_instructions_use_shared_compiler(monkeypatch, instruction_settings):
    calls = []
    saved = {
        "Settings": {
            "GPTModel": "gpt-5.4-mini",
            **instruction_settings,
            "ReasoningEffort": "low",
        },
        "Columns": [
            "Find",
            "Description",
            "Type",
            "Default",
            "Examples",
            "Enum",
            "Notes",
            "Properties",
        ],
        "Data": [[
            "Voltage",
            "Voltage and unit",
            "object",
            "",
            "",
            "",
            "",
            "value,uom",
        ]],
    }
    body = {
        "output": [{
            "type": "message",
            "content": [{
                "type": "output_text",
                "text": '{"Voltage":{"value":12,"uom":"VDC"}}',
            }],
        }]
    }

    monkeypatch.setattr(extract._data, "model_content", lambda model_id: saved)
    monkeypatch.setattr(
        extract._openai_responses._requests,
        "post",
        lambda **kwargs: calls.append(kwargs) or _Response(body),
    )

    result = extract.ai(
        "12 VDC",
        "key",
        model_id="saved-model",
        instructions="Prefer explicit source values.",
        threads=1,
    )

    payload = calls[0]["json"]
    voltage = payload["text"]["format"]["schema"]["properties"]["Voltage"]
    assert result == {"Voltage": {"value": 12, "uom": "VDC"}}
    assert payload["model"] == "gpt-5.4-mini"
    assert payload["reasoning"] == {"effort": "low"}
    assert payload["text"]["format"]["strict"] is True
    assert voltage["required"] == ["value", "uom"]
    assert payload["instructions"].count("Normalize units.") == 1
    assert "Prefer explicit source values." in payload["instructions"]

    legacy_result = extract.ai(
        "12 VDC",
        "key",
        model_id="saved-model",
        messages="Legacy messages alias remains supported.",
        cache=False,
        threads=1,
    )
    assert legacy_result == result
    assert "Legacy messages alias remains supported." in calls[1]["json"]["instructions"]

    with pytest.raises(ValueError, match="not both"):
        extract.ai(
            "12 VDC",
            "key",
            model_id="saved-model",
            instructions="New name.",
            messages="Legacy alias.",
            threads=1,
        )


def test_dynamic_recipe_output_relaxes_only_nested_dictionary(monkeypatch):
    calls = []
    body = {
        "output": [{
            "type": "message",
            "content": [{
                "type": "output_text",
                "text": '{"attributes":{"Voltage":"12 VDC"},"source":"description"}',
            }],
        }]
    }

    monkeypatch.setattr(
        extract._openai_responses._requests,
        "post",
        lambda **kwargs: calls.append(kwargs) or _Response(body),
    )

    result = extract.ai(
        "Voltage: 12 VDC",
        "key",
        output={
            "attributes": {
                "type": "object",
                "additionalProperties": {"type": "string"},
            },
            "source": {"type": "string"},
        },
        threads=1,
    )

    text_format = calls[0]["json"]["text"]["format"]
    assert result == {
        "attributes": {"Voltage": "12 VDC"},
        "source": "description",
    }
    assert text_format["strict"] is False
    assert text_format["schema"]["additionalProperties"] is False
    assert text_format["schema"]["properties"]["attributes"]["additionalProperties"] == {
        "type": "string"
    }


def test_extract_ai_deduplicates_batch_and_reuses_warm_result_cache(monkeypatch):
    calls = []
    body = {
        "output": [{
            "type": "message",
            "content": [{
                "type": "output_text",
                "text": '{"length":"25mm"}',
            }],
        }]
    }
    monkeypatch.setattr(
        extract._openai_responses._requests,
        "post",
        lambda **kwargs: calls.append(kwargs) or _Response(body),
    )

    arguments = {
        "input": ["wrench 25mm", "wrench 25mm", "wrench 25mm"],
        "api_key": "tenant-key",
        "output": {"length": {"type": "string"}},
        "threads": 3,
    }
    first = extract.ai(**arguments)
    second = extract.ai(**arguments)

    assert first == [{"length": "25mm"}] * 3
    assert second == first
    assert len(calls) == 1
    assert ai_cache.stats()["stores"] == 1
    assert ai_cache.stats()["hits"] == 1


def test_extract_ai_cache_is_tenant_scoped_and_bypassable(monkeypatch):
    calls = []
    body = {
        "output": [{
            "type": "message",
            "content": [{
                "type": "output_text",
                "text": '{"length":"25mm"}',
            }],
        }]
    }
    monkeypatch.setattr(
        extract._openai_responses._requests,
        "post",
        lambda **kwargs: calls.append(kwargs) or _Response(body),
    )
    common = {
        "input": "wrench 25mm",
        "output": {"length": {"type": "string"}},
        "threads": 1,
    }

    extract.ai(api_key="tenant-a", **common)
    extract.ai(api_key="tenant-b", **common)
    extract.ai(api_key="tenant-a", cache=False, **common)

    assert len(calls) == 3


def test_extract_ai_does_not_cache_failures(monkeypatch):
    calls = []
    rate_limit = _requests_response(
        {"error": {"message": "Rate limit reached", "type": "requests"}},
        status_code=429,
    )
    monkeypatch.setattr(
        extract._openai_responses._requests,
        "post",
        lambda **kwargs: calls.append(kwargs) or rate_limit,
    )
    arguments = {
        "input": "wrench 25mm",
        "api_key": "tenant-key",
        "output": {"length": {"type": "string"}},
        "threads": 1,
        "retries": 0,
    }

    first = extract.ai(**arguments)
    second = extract.ai(**arguments)

    assert "OpenAI API error" in first["length"]
    assert second == first
    assert len(calls) == 2
    assert ai_cache.stats()["stores"] == 0
    assert ai_cache.stats()["skipped_error"] == 2


def test_prompt_cache_key_covers_complete_static_prefix(monkeypatch):
    payloads = []
    body = {
        "output": [{
            "type": "message",
            "content": [{
                "type": "output_text",
                "text": '{"length":"25mm"}',
            }],
        }]
    }
    monkeypatch.setattr(
        extract._openai_responses._requests,
        "post",
        lambda **kwargs: payloads.append(kwargs["json"]) or _Response(body),
    )
    common = {
        "input": "wrench 25mm",
        "api_key": "tenant-key",
        "output": {"length": {"type": "string"}},
        "threads": 1,
        "cache": False,
    }

    extract.ai(instructions="Use source units.", **common)
    extract.ai(instructions="Use source units.", **common)
    extract.ai(instructions="Convert to inches.", **common)

    keys = [payload["prompt_cache_key"] for payload in payloads]
    assert keys[0] == keys[1]
    assert keys[0] != keys[2]


@pytest.mark.usefixtures("legacy_extraction_adapter")
def test_legacy_chat_completions_uses_same_result_cache(monkeypatch):
    calls = []
    body = {
        "choices": [{
            "message": {
                "tool_calls": [{
                    "function": {"arguments": '{"length":"25mm"}'}
                }]
            }
        }]
    }
    monkeypatch.setattr(
        extract._openai._requests,
        "post",
        lambda **kwargs: calls.append(kwargs) or _Response(body),
    )

    result = extract.ai(
        ["wrench 25mm", "wrench 25mm"],
        "tenant-key",
        output={"length": {"type": "string"}},
        protocol="chat_completions",
        threads=2,
    )

    assert result == [{"length": "25mm"}, {"length": "25mm"}]
    assert len(calls) == 1


@pytest.mark.parametrize("model", [
    "gpt-6-luna", "gpt-6-sol", "gpt-6-luna-2026-09-25", "future-model",
])
@pytest.mark.parametrize("protocol", ["responses", "chat_completions"])
@pytest.mark.parametrize("via_recipe", [False, True])
@pytest.mark.parametrize("reasoning", [None, {}, {"effort": "none"}, {"effort": "low"}])
@pytest.mark.usefixtures("legacy_extraction_adapter")
def test_extract_reasoning_always_reaches_provider(monkeypatch, model, protocol, via_recipe, reasoning):
    calls = []
    monkeypatch.setattr(
        extract._openai_responses._requests, "post",
        lambda **kwargs: calls.append(kwargs) or _successful_extraction_response(protocol),
    )
    settings = {
        "model": model, "protocol": protocol, "api_key": "key", "threads": 1,
        "output": {"length": {"type": "string"}}, "cache": False,
    }
    if reasoning is not None:
        settings["reasoning"] = reasoning
    if via_recipe:
        result = recipe.run(
            {"wrangles": [{"extract.ai": {"input": "data", **settings}}]},
            dataframe=pd.DataFrame({"data": ["wrench 25mm"]}),
        )
        assert result["length"].tolist() == ["25mm"]
    else:
        assert extract.ai("wrench 25mm", **settings) == {"length": "25mm"}
    payload = calls[0]["json"]
    expected = reasoning or {"effort": "none"}
    if protocol == "responses":
        assert payload["reasoning"] == expected
    else:
        assert payload["reasoning_effort"] == expected["effort"]


@pytest.mark.parametrize("protocol", ["responses", "chat_completions"])
@pytest.mark.parametrize("via_recipe", [False, True])
@pytest.mark.parametrize("saved_effort,explicit", [
    (None, {}),
    ("low", {}),
    ("low", {"reasoning": {"effort": "none"}}),
])
@pytest.mark.usefixtures("legacy_extraction_adapter")
def test_saved_non_reasoning_model_omits_reasoning(
    monkeypatch, protocol, via_recipe, saved_effort, explicit,
):
    saved = {
        "Settings": {"GPTModel": "gpt-4o-mini"},
        "Columns": ["Find", "Type"],
        "Data": [["length", "string"]],
    }
    if saved_effort is not None:
        saved["Settings"]["ReasoningEffort"] = saved_effort
    original = deepcopy(saved)
    monkeypatch.setattr(extract._data, "model_content", lambda _: saved)
    monkeypatch.setattr("wrangles.auth.get_applied_permission_group", lambda: None)
    calls = []
    monkeypatch.setattr(
        extract._openai_responses._requests, "post",
        lambda **kwargs: calls.append(kwargs) or _successful_extraction_response(protocol),
    )
    settings = {
        "model_id": "legacy-extract-ai", "api_key": "key", "protocol": protocol,
        "threads": 1, "cache": False, **explicit,
    }
    if via_recipe:
        result = recipe.run(
            {"wrangles": [{"extract.ai": {"input": "data", **settings}}]},
            dataframe=pd.DataFrame({"data": ["wrench 25mm"]}),
        )
        assert result["length"].tolist() == ["25mm"]
    else:
        assert extract.ai("wrench 25mm", **settings) == {"length": "25mm"}
    assert len(calls) == 1
    payload = calls[0]["json"]
    assert payload["model"] == "gpt-4o-mini"
    assert "reasoning" not in payload
    assert "reasoning_effort" not in payload
    assert saved == original


@pytest.mark.parametrize("reasoning", [None, "low", {"effort": "low"}])
@pytest.mark.parametrize("protocol", ["responses", "chat_completions"])
@pytest.mark.parametrize("via_recipe", [False, True])
@pytest.mark.usefixtures("legacy_extraction_adapter")
def test_extract_reports_reasoning_rejection_without_fallback(monkeypatch, reasoning, protocol, via_recipe):
    calls = []
    parameter = "reasoning.effort" if protocol == "responses" else "reasoning_effort"
    message = f"Unsupported parameter: {parameter}"
    def post(**kwargs):
        calls.append(kwargs)
        return _requests_response({"error": {"message": message}}, status_code=400)
    monkeypatch.setattr(extract._openai_responses._requests, "post", post)
    settings = {
        "api_key": "key", "model": "future-model", "protocol": protocol,
        "output": {"length": {"type": "string"}},
        "threads": 1, "retries": 2, "cache": False,
    }
    if reasoning is not None:
        settings["reasoning"] = reasoning
    if via_recipe:
        result = recipe.run(
            {"wrangles": [{"extract.ai": {"input": "data", **settings}}]},
            dataframe=pd.DataFrame({"data": ["wrench 25mm"]}),
        ).iloc[0].to_dict()
    else:
        result = extract.ai("wrench 25mm", **settings)
    assert len(calls) == 1
    expected = {"effort": reasoning} if isinstance(reasoning, str) else reasoning or {"effort": "none"}
    if protocol == "responses":
        assert calls[0]["json"]["reasoning"] == expected
    else:
        assert calls[0]["json"]["reasoning_effort"] == expected["effort"]
    assert message in result["length"]


@pytest.mark.parametrize("model_key", ["GPTModel", "AIModel", "Model"])
def test_saved_schema_fixture_preserves_shared_definition(monkeypatch, request, model_key):
    shared = {
        "Settings": {model_key: "gpt-4o-mini", "AdditionalMessages": "Use source units."},
        "Columns": ["Find", "Type", "Description"],
        "Data": [["length", "string", "Length in source units"]],
    }
    calls = []
    monkeypatch.setattr(extract._data, "model_content", lambda model_id: shared)
    request.getfixturevalue("saved_extract_schema_model")
    monkeypatch.setattr(
        extract._openai_responses._requests, "post",
        lambda **kwargs: calls.append(kwargs) or _successful_extraction_response(),
    )
    assert extract.ai(
        "wrench 25mm", "key", model_id="shared-test-model", threads=1, cache=False,
    ) == {"length": "25mm"}
    payload = calls[0]["json"]
    assert payload["model"] == ai_config.resolve("generate.ai", role="test")["model"]
    assert payload["reasoning"] == {"effort": "none"}
    assert payload["text"]["format"]["schema"]["properties"]["length"]["description"] == "Length in source units"
    assert "Use source units." in payload["instructions"]
    assert shared["Settings"] == {model_key: "gpt-4o-mini", "AdditionalMessages": "Use source units."}
    assert shared["Columns"] == ["Find", "Type", "Description"]
    assert shared["Data"] == [["length", "string", "Length in source units"]]

@pytest.mark.parametrize("via_recipe", [False, True])
@pytest.mark.parametrize("replacement", [False, True])
def test_saved_and_inline_requests_match_the_caller_catalog(extraction_config, monkeypatch, via_recipe, replacement):
    config, save = extraction_config
    protocol = "chat_completions" if replacement else "responses"
    caller = "wranglesxl" if replacement else "wranglespy"
    if replacement:
        cell = config["callers"][caller]["operations"]["extract.ai"]["actions"]["run"]
        config["providers"]["openai"]["apis"][protocol]["status"] = "active"
        cell["default_selection"].update(api=protocol, model="gpt-6.1-terra")
        cell["defaults"] = {"retries": 0, "request_timeout_seconds": 9}
        models = config["providers"]["openai"]["models"]
        models["gpt-6-luna"]["defaults"]["text"]["verbosity"] = "medium"
        models["gpt-6.1-terra"]["apis"].append(protocol)
        models["gpt-6.1-terra"]["defaults"]["text"]["verbosity"] = "high"
        config["providers"]["openai"]["apis"][protocol]["endpoint"] = "https://example.test/extract"
        save()
    snap = api_config.load_snapshot()
    catalog = api_config.export_catalog(snap)["callers"][caller]["operations"]["extract.ai"]["actions"]["run"]
    choices = {c["model"]: c["defaults"] for c in catalog["choices"] if c["api"] == protocol}
    saved = {"Settings": {"GPT Model Name": " GpT-6.1-Terra ", "ReasoningEffort": " LOW "},
             "Columns": ["Find", "Type"], "Data": [["length", "string"]]}
    original = deepcopy(saved)
    monkeypatch.setattr(extract._data, "model_content", lambda _: saved)
    calls = []
    monkeypatch.setattr(extract._openai_responses._requests, "post",
                        lambda **kw: calls.append(kw) or _successful_extraction_response(protocol))
    cases = [
        ({"output": {"length": {"type": "string"}}}, catalog["default_selection"]["model"], None),
        ({"output": {"length": {"type": "string"}}, "model": " GPT-6-LuNa "}, "gpt-6-luna", None),
        ({"model_id": "saved"}, "gpt-6.1-terra", "low"),
        ({"model_id": "saved", "model": " GPT-6-LuNa "}, "gpt-6-luna", "low"),
        ({"model_id": "saved", "model": "gpt-6-luna", "reasoning": "none"}, "gpt-6-luna", "none"),
    ]
    with api_config.caller_context(caller):
        for definition, model, effort in cases:
            options = dict(api_key="key", cache=False, threads=1, **definition)
            if via_recipe:
                frame = recipe.run({"wrangles": [{"extract.ai": {"input": "data", **options}}]},
                                   dataframe=pd.DataFrame({"data": ["wrench 25mm"]}))
                assert frame["length"].tolist() == ["25mm"]
            else:
                assert extract.ai("wrench 25mm", **options) == {"length": "25mm"}
            sent = calls[-1]
            payload = sent["json"]
            assert payload["model"] == model
            assert sent["timeout"] == choices[model]["request_timeout_seconds"]
            assert sent["url"] == config["providers"]["openai"]["apis"][protocol]["endpoint"]
            expected_effort = effort or choices[model]["reasoning"]["effort"]
            if protocol == "responses":
                assert payload["reasoning"]["effort"] == expected_effort
                assert payload["text"]["verbosity"] == choices[model]["text"]["verbosity"]
            else:
                assert payload["reasoning_effort"] == expected_effort
                assert payload["verbosity"] == choices[model]["text"]["verbosity"]
            assert saved == original
    assert len(calls) == len(cases)


@pytest.mark.parametrize("via_recipe", [False, True])
@pytest.mark.parametrize("timeout", [float("nan"), float("inf"), float("-inf")])
def test_invalid_timeout_precedes_saved_definition_lookup(monkeypatch, via_recipe, timeout):
    def unexpected(*args, **kwargs):
        pytest.fail("Invalid timeout reached a saved definition or provider")
    monkeypatch.setattr(extract._data, "model_content", unexpected)
    monkeypatch.setattr(extract._openai_responses._requests, "post", unexpected)
    options = {"model_id": "saved", "api_key": "key", "timeout": timeout}
    with pytest.raises(ValueError, match="timeout must be a positive finite"):
        if via_recipe:
            recipe.run({"wrangles": [{"extract.ai": {"output": ["one", "two"], **options}}]},
                       dataframe=pd.DataFrame({"data": ["row"]}))
        else:
            extract.ai("row", **options)


@pytest.mark.parametrize("targets", [["Size", "Part no."], ["Part", "Dimension"], ["A", "B", "C"]])
def test_saved_output_columns_use_one_lookup_before_inference(monkeypatch, targets):
    fetched, sent = [], []
    saved = {"Settings": {}, "Columns": ["Find", "Type"], "Data": [["Part no.", "string"], ["Size", "string"]]}
    monkeypatch.setattr(extract._data, "model_content", lambda mid: fetched.append(mid) or saved)
    monkeypatch.setattr(extract._openai_responses, "call_structured",
                        lambda *args: sent.append(args) or {"Size": "25mm", "Part_no_": "Bolt"})
    step = {"input": "data", "model_id": "saved", "output": targets, "api_key": "key", "cache": False}
    def run():
        return recipe.run({"wrangles": [{"extract.ai": step}]}, dataframe=pd.DataFrame({"data": ["Bolt 25mm"]}))
    if len(targets) == 3:
        with pytest.raises(ValueError, match="Expected 2"):
            run()
        assert not sent
    else:
        frame = run()
        assert frame.columns.tolist() == ["data", *targets]
        assert frame[targets].iloc[0].tolist() == (["25mm", "Bolt"] if targets[0] == "Size" else ["Bolt", "25mm"])
        assert len(sent) == 1
    assert fetched == ["saved"]

def test_declared_provider_parameters_reach_the_request_and_public_choice(extraction_config, monkeypatch):
    config, save = extraction_config
    model = config["providers"]["openai"]["models"]["gpt-6-luna"]
    model["defaults"] = {"parameters": {"reasoning": "low", "verbosity": "high", "max_output_tokens": 200}}
    save()
    sent = []
    monkeypatch.setattr(extract._openai_responses._requests, "post",
                        lambda **kw: sent.append(kw["json"]) or _successful_extraction_response())
    extract.ai("wrench 25mm", "key", output={"length": {"type": "string"}}, cache=False)
    choices = api_config.export_catalog()["callers"]["wranglespy"]["operations"]["extract.ai"]["actions"]["run"]["choices"]
    choice = next(c for c in choices if c["api"] == "responses" and c["model"] == "gpt-6-luna")
    assert sent[0]["reasoning"] == choice["defaults"]["reasoning"] == {"effort": "low"}
    assert sent[0]["text"]["verbosity"] == choice["defaults"]["text"]["verbosity"] == "high"
    assert sent[0]["max_output_tokens"] == 200
    assert "max_output_tokens" not in json.dumps(choice)


def test_extract_validates_and_sends_declared_tool_defaults(extraction_config, monkeypatch):
    config, save = extraction_config
    run = config["callers"]["wranglespy"]["operations"]["extract.ai"]["actions"]["run"]
    web_tools = [{"type": "web_search"}]
    run.setdefault("defaults", {}).update({
        "max_output_tokens": 300,
        "parameters": {"tools": web_tools, "tool_choice": "required"},
    })
    run["parameter_schema"] = {
        "required": ["tools", "tool_choice"],
        "properties": {"tools": {"type": "array"}, "tool_choice": {"enum": ["required", "none"]}},
    }
    save()
    sent = []
    monkeypatch.setattr(extract._openai_responses._requests, "post",
                        lambda **kw: sent.append(kw["json"]) or _successful_extraction_response())
    arguments = {"output": {"length": {"type": "string"}}, "cache": False}
    extract.ai("wrench 25mm", "key", **arguments)
    extract.ai("wrench 25mm", "key", **arguments, tools=[], tool_choice="none")
    with pytest.raises(ValueError, match=r"tool_choice \(enum\)"):
        extract.ai("wrench 25mm", "key", **arguments, tool_choice="auto")
    run["defaults"]["parameters"]["tool_choice"] = "auto"
    save()
    with pytest.raises(ValueError, match=r"tool_choice \(enum\)"):
        api_config.load_snapshot()
    assert [(p.get("tools"), p.get("tool_choice"), p["max_output_tokens"]) for p in sent] == [
        (web_tools, "required", 300), ([], "none", 300),
    ]


def test_declared_text_option_respects_the_resolved_verbosity(extraction_config, monkeypatch):
    config, save = extraction_config
    run = config["callers"]["wranglespy"]["operations"]["extract.ai"]["actions"]["run"]
    run.setdefault("defaults", {})["parameters"] = {"text": {"verbosity": "low"}}
    run["parameter_schema"] = {"properties": {"verbosity": {"enum": ["high"]}}}
    save()
    sent = []
    monkeypatch.setattr(extract._openai_responses._requests, "post",
                        lambda **kw: sent.append(kw["json"]) or _successful_extraction_response())
    arguments = {"output": {"length": {"type": "string"}}, "cache": False}
    extract.ai("wrench 25mm", "key", **arguments)
    extract.ai("wrench 25mm", "key", **arguments, verbosity="high")
    assert "verbosity" not in sent[0]["text"]
    assert sent[1]["text"]["verbosity"] == "high"


@pytest.mark.parametrize("field", ["input", "messages", "prompt_cache_key"])
def test_declared_provider_options_cannot_supply_extraction_request_fields(extraction_config, field):
    config, save = extraction_config
    run = config["callers"]["wranglespy"]["operations"]["extract.ai"]["actions"]["run"]
    run.setdefault("defaults", {})["parameters"] = {field: "replacement"}
    save()
    with pytest.raises(ValueError, match="structural field in defaults.parameters"):
        api_config.load_snapshot()


@pytest.mark.parametrize("option", ["max_output_tokens", "max_tokens", "max_completion_tokens"])
def test_extract_validates_the_token_limit_sent_to_the_provider(extraction_config, monkeypatch, option):
    config, save = extraction_config
    run = config["callers"]["wranglespy"]["operations"]["extract.ai"]["actions"]["run"]
    run["parameter_schema"] = {
        "type": "object",
        "properties": {"max_output_tokens": {"type": "integer", "maximum": 500}},
        "required": ["max_output_tokens"],
    }
    save()
    sent = []
    monkeypatch.setattr(extract._openai_responses._requests, "post",
                        lambda **kw: sent.append(kw["json"]) or _successful_extraction_response())
    arguments = {"output": {"length": {"type": "string"}}, "cache": False}
    result = extract.ai("wrench 25mm", "key", **arguments, **{option: 300})
    assert result == {"length": "25mm"}
    assert [request["max_output_tokens"] for request in sent] == [300]
    assert not {"max_tokens", "max_completion_tokens"}.intersection(sent[0])


@pytest.mark.parametrize("caller,allowed", [("wranglespy", "low"), ("wranglesxl", "low"), ("wranglesxl", "high")])
def test_request_only_requirement_preserves_allowed_catalog_defaults(extraction_config, monkeypatch, caller, allowed):
    config, save = extraction_config
    cell = config["callers"][caller]["operations"]["extract.ai"]["actions"]["run"]
    properties = cell.setdefault("parameter_schema", {}).setdefault("properties", {})
    properties.update({"verbosity": {"const": allowed}, "max_output_tokens": {"type": "integer", "minimum": 1}})
    cell["parameter_schema"]["required"] = ["max_output_tokens"]
    save()
    action = api_config.export_catalog()["callers"][caller]["operations"]["extract.ai"]["actions"]["run"]
    choice = next(c for c in action["choices"] if c["model"] == action["default_selection"]["model"])
    default = choice["defaults"].get("text", {}).get("verbosity")
    assert default == ("low" if allowed == "low" else None)

    requests = []
    monkeypatch.setattr(extract._openai_responses._requests, "post",
                        lambda **kwargs: requests.append(kwargs["json"]) or _successful_extraction_response())
    options = {"output": {"length": {"type": "string"}}, "cache": False}
    with api_config.caller_context(caller):
        with pytest.raises(ValueError, match="required"):
            extract.ai("wrench 25mm", "key", **options)
        with pytest.raises(ValueError, match="max_output_tokens"):
            extract.ai("wrench 25mm", "key", max_output_tokens=0, **options)
        extract.ai("wrench 25mm", "key", max_output_tokens=300, **options)
        extract.ai("wrench 25mm", "key", max_output_tokens=300, verbosity=allowed, **options)
    assert [(p["max_output_tokens"], p["text"].get("verbosity")) for p in requests] == [
        (300, default), (300, allowed),
    ]


def test_generated_extraction_fields_are_reserved_for_calls_and_defaults(extraction_config, monkeypatch):
    config, save = extraction_config
    cell = config["callers"]["wranglespy"]["operations"]["extract.ai"]["actions"]["run"]
    monkeypatch.setattr(extract._openai_responses._requests, "post",
                        lambda **kwargs: pytest.fail("Invalid extraction option reached the provider"))
    with pytest.raises(ValueError, match="Reserved"):
        extract.ai("wrench 25mm", "key", output={"length": "string"}, prompt_cache_key="caller-value", cache=False)
    cell["defaults"] = {"text": {"format": {"type": "text"}}}
    save()
    with pytest.raises(ValueError, match=r"controls text\.format"):
        api_config.export_catalog()


def test_responses_normalizes_legacy_effort_before_enforcing_xl_policy(extraction_config, monkeypatch):
    config, save = extraction_config
    cell = config["callers"]["wranglesxl"]["operations"]["extract.ai"]["actions"]["run"]
    cell["defaults"] = {"parameters": {"reasoning_effort": "low"}}
    save()
    action = api_config.export_catalog()["callers"]["wranglesxl"]["operations"]["extract.ai"]["actions"]["run"]
    assert all(choice["defaults"]["reasoning"] == {"effort": "low"} for choice in action["choices"])
    sent = []
    monkeypatch.setattr(extract._openai_responses._requests, "post",
                        lambda **kw: sent.append(kw["json"]) or _successful_extraction_response())
    with api_config.caller_context("wranglesxl"):
        for options in ({}, {"reasoning_effort": "none"}, {"reasoning": "low", "reasoning_effort": "high"}):
            extract.ai("wrench 25mm", "key", output={"length": "string"}, cache=False, **options)
        with pytest.raises(ValueError, match="reasoning"):
            extract.ai("wrench 25mm", "key", output={"length": "string"}, cache=False, reasoning_effort="high")
    assert [p["reasoning"]["effort"] for p in sent] == ["low", "none", "low"]
    assert all("reasoning_effort" not in p for p in sent)


@pytest.mark.parametrize("option", ["max_output_tokens", "max_tokens", "max_completion_tokens"])
def test_extract_rejects_token_limit_override_before_http(extraction_config, monkeypatch, option):
    config, save = extraction_config
    run = config["callers"]["wranglespy"]["operations"]["extract.ai"]["actions"]["run"]
    run["parameter_schema"] = {"properties": {"max_output_tokens": {"type": "integer", "maximum": 500}}}
    run.setdefault("defaults", {})["parameters"] = {"max_output_tokens": 200}
    save()
    monkeypatch.setattr(extract._openai_responses._requests, "post",
                        lambda **kw: pytest.fail("An invalid token limit reached the provider"))
    with pytest.raises(ValueError, match=r"max_output_tokens \(maximum\)"):
        extract.ai("wrench 25mm", "key", output={"length": {"type": "string"}}, cache=False, **{option: 800})


def test_extract_validates_includes_added_by_web_search(extraction_config, monkeypatch):
    config, save = extraction_config
    run = config["callers"]["wranglespy"]["operations"]["extract.ai"]["actions"]["run"]
    run["parameter_schema"] = {"properties": {"include": {"maxItems": 0}}}
    save()
    monkeypatch.setattr(extract._openai_responses._requests, "post",
                        lambda **kw: pytest.fail("Disallowed web search includes reached the provider"))
    with pytest.raises(ValueError, match=r"include \(maxItems\)"):
        extract.ai("wrench 25mm", "key", output={"length": {"type": "string"}}, web_search=True, cache=False)


@pytest.mark.usefixtures("legacy_extraction_adapter")
def test_extract_validates_chat_options_in_their_native_form(extraction_config, monkeypatch):
    config, save = extraction_config
    chat = config["providers"]["openai"]["apis"]["chat_completions"]
    chat["parameter_schema"]["required"] = ["max_completion_tokens"]
    chat["parameter_schema"]["properties"]["logit_bias"] = {"maxProperties": 1}
    chat["defaults"] = {"logit_bias": {"17": 1}}
    run = config["callers"]["wranglespy"]["operations"]["extract.ai"]["actions"]["run"]
    run.setdefault("defaults", {})["parameters"] = {"reasoning_effort": "low"}
    save()
    sent = []
    monkeypatch.setattr(extract._openai._requests, "post", lambda **kw:
                        sent.append(kw["json"]) or _successful_extraction_response("chat_completions"))
    extract.ai("wrench 25mm", "key", output={"length": {"type": "string"}}, protocol="chat_completions",
               max_completion_tokens=300, logit_bias={"42": 2}, cache=False)
    assert len(sent) == 1
    assert sent[0]["reasoning_effort"] == "low"
    assert sent[0]["max_completion_tokens"] == 300
    assert "max_output_tokens" not in sent[0]
    assert sent[0]["logit_bias"] == {"42": 2}


@pytest.mark.parametrize("schema,allowed", [
    ({"allOf": [{"properties": {"verbosity": False}}]}, []),
    ({
        "properties": {"verbosity": {"enum": ["low", "medium", "high"]}},
        "allOf": [
            {"properties": {"verbosity": {"not": {"const": "low"}}}},
            {"allOf": [{"properties": {"verbosity": {"not": {"const": "high"}}}}]},
        ],
    }, ["medium"]),
    ({"properties": {"reasoning": True}, "additionalProperties": False}, []),
    ({
        "properties": {"verbosity": {"enum": ["low", "medium", "high"]}},
        "allOf": [{"properties": {"reasoning": True}, "additionalProperties": {"const": "medium"}}],
    }, ["medium"]),
    ({"properties": {"verbosity": {"not": {"const": "low"}}}}, ["medium", "high"]),
    ({"properties": {"verbosity": {"pattern": "^(medium|high)$"}}}, ["medium", "high"]),
], ids=["forbidden", "intersected", "closed", "additional-schema", "excluded-low", "pattern"])
def test_model_verbosity_matches_catalog_and_request(extraction_config, monkeypatch, schema, allowed):
    from jsonschema import Draft202012Validator

    config, save = extraction_config
    model = config["providers"]["openai"]["models"]["gpt-5.4-mini"]
    model["parameter_schema"] = schema
    del model["defaults"]["text"]
    save()
    sent = []
    monkeypatch.setattr(extract._openai_responses._requests, "post",
                        lambda **kw: sent.append(kw["json"]) or _successful_extraction_response())

    operations = api_config.export_catalog()["callers"]["wranglespy"]["operations"]
    choices = operations["extract.ai"]["actions"]["run"]["choices"]
    choice = next(c for c in choices if c["api"] == "responses" and c["model"] == "gpt-5.4-mini")
    validator = Draft202012Validator(choice["parameter_schema"])
    assert [v for v in ("low", "medium", "high") if validator.is_valid({"verbosity": v})] == allowed
    assert not extract._openai_responses.supports_low_verbosity(choice["model"])

    for verbosity in (None, "low", "medium"):
        extract.ai("wrench 25mm", "key", model=choice["model"], verbosity=verbosity,
                   output={"length": {"type": "string"}}, cache=False)
    default_request, low_request, explicit_request = sent
    assert "verbosity" not in choice["defaults"].get("text", {})
    assert "verbosity" not in default_request["text"]
    assert "verbosity" not in low_request["text"]
    if "medium" in allowed:
        assert explicit_request["text"]["verbosity"] == "medium"
    else:
        assert "verbosity" not in explicit_request["text"]


@pytest.mark.parametrize("protocol", ["responses", "chat_completions"])
@pytest.mark.usefixtures("legacy_extraction_adapter")
def test_caller_verbosity_rule_overrides_model_default(extraction_config, monkeypatch, protocol):
    config, save = extraction_config
    run = config["callers"]["wranglespy"]["operations"]["extract.ai"]["actions"]["run"]
    run["parameter_schema"] = {"properties": {"verbosity": {"not": {"const": "low"}}}}
    save()

    operations = api_config.export_catalog()["callers"]["wranglespy"]["operations"]
    choices = operations["extract.ai"]["actions"]["run"]["choices"]
    choice = next(item for item in choices if item["api"] == protocol and item["model"] == "gpt-6-luna")
    resolved = api_config.resolve("extract.ai", model=choice["model"], api=protocol)
    assert "verbosity" not in resolved.defaults.get("text", {})
    assert "text.verbosity" not in resolved.provenance
    assert "verbosity" not in choice["defaults"].get("text", {})

    transport = extract._openai_responses if protocol == "responses" else extract._openai
    sent = []
    monkeypatch.setattr(transport._requests, "post",
                        lambda **kw: sent.append(kw["json"]) or _successful_extraction_response(protocol))
    for verbosity in (None, "low", "medium"):
        extract.ai("wrench 25mm", "key", model=choice["model"], protocol=protocol, verbosity=verbosity,
                   output={"length": {"type": "string"}}, cache=False)
    default, low, medium = (request["text"] if protocol == "responses" else request for request in sent)
    assert "verbosity" not in default
    assert "verbosity" not in low
    assert medium["verbosity"] == "medium"


@pytest.mark.parametrize("protocol", ["responses", "chat_completions"])
@pytest.mark.parametrize("allowed", [["low", "high"], ["high"]], ids=["with-default", "requires-override"])
@pytest.mark.usefixtures("legacy_extraction_adapter")
def test_required_verbosity_uses_effective_value(extraction_config, monkeypatch, protocol, allowed):
    config, save = extraction_config
    run = config["callers"]["wranglespy"]["operations"]["extract.ai"]["actions"]["run"]
    run["parameter_schema"] = {"required": ["verbosity"], "properties": {"verbosity": {"enum": allowed}}}
    save()
    choices = api_config.export_catalog()["callers"]["wranglespy"]["operations"]["extract.ai"]["actions"]["run"]["choices"]
    choice = next(item for item in choices if item["api"] == protocol and item["model"] == "gpt-6-luna")
    default = "low" if "low" in allowed else None
    assert choice["defaults"].get("text", {}).get("verbosity") == default

    transport = extract._openai_responses if protocol == "responses" else extract._openai
    sent = []
    monkeypatch.setattr(transport._requests, "post",
                        lambda **kw: sent.append(kw["json"]) or _successful_extraction_response(protocol))
    options = {"model": choice["model"], "protocol": protocol, "output": {"length": {"type": "string"}}, "cache": False}
    if default is None:
        for value in (None, "low"):
            with pytest.raises(ValueError, match="required"):
                extract.ai("wrench 25mm", "key", verbosity=value, **options)
        assert not sent
    else:
        extract.ai("wrench 25mm", "key", **options)
    for value in allowed:
        extract.ai("wrench 25mm", "key", verbosity=value, **options)
    actual = [(request["text"] if protocol == "responses" else request)["verbosity"] for request in sent]
    assert actual == ([default] if default else []) + allowed


@pytest.mark.parametrize("protocol", ["responses", "chat_completions"])
@pytest.mark.usefixtures("legacy_extraction_adapter")
def test_conditional_verbosity_uses_effective_reasoning(extraction_config, monkeypatch, protocol):
    config, save = extraction_config
    run = config["callers"]["wranglespy"]["operations"]["extract.ai"]["actions"]["run"]
    run["defaults"] = {"reasoning": {"effort": "high"}}
    run["parameter_schema"] = {
        "if": {"required": ["reasoning"], "properties": {"reasoning": {"const": "high"}}},
        "then": {"properties": {"verbosity": {"const": "high"}}},
    }
    save()
    model = "gpt-6-luna"
    choices = api_config.export_catalog()["callers"]["wranglespy"]["operations"]["extract.ai"]["actions"]["run"]["choices"]
    choice = next(item for item in choices if item["api"] == protocol and item["model"] == model)
    assert "verbosity" not in choice["defaults"].get("text", {})
    assert "verbosity" not in api_config.resolve("extract.ai", model=model, api=protocol).defaults.get("text", {})

    saved = {"Settings": {"GPTModel": model, "ReasoningEffort": "low"},
             "Columns": ["Find", "Type"], "Data": [["length", "string"]]}
    monkeypatch.setattr(extract._data, "model_content", lambda model_id: saved)
    transport = extract._openai_responses if protocol == "responses" else extract._openai
    sent = []
    monkeypatch.setattr(transport._requests, "post",
                        lambda **kw: sent.append(kw["json"]) or _successful_extraction_response(protocol))
    explicit_high = {"reasoning_effort": "high"} if protocol == "chat_completions" else {"reasoning": "high"}
    for settings in [
        {"output": {"length": {"type": "string"}}},
        {"model_id": "saved-model"}, {"model_id": "saved-model", **explicit_high, "verbosity": "low"},
        {"model_id": "saved-model", **explicit_high, "verbosity": "high"},
    ]:
        extract.ai("wrench 25mm", "key", protocol=protocol, cache=False, **settings)
    assert [(p["reasoning"]["effort"], p["text"].get("verbosity")) if protocol == "responses"
            else (p["reasoning_effort"], p.get("verbosity")) for p in sent] == [
        ("high", None), ("low", "low"), ("high", None), ("high", "high"),
    ]
