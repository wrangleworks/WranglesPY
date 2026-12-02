# AI Model Configuration

The **External API Registry** (ExAPI Registry) defines model settings and caller selections. The **External API Catalog** (ExAPI Catalog) publishes the available choices for each caller. To customize this package, copy the complete v4 YAML, set `WRANGLES_AI_CONFIG` to its path, and call `wrangles.ai_config.clear_cache()` after editing it. [Registry YAML](../external_api_config/external_api_registry.yml) · [Catalog JSON](../external_api_config/external_api_catalog.json) · [Configuration guide](api_configuration.md)

## Providers, Models, and Operations

Model entries describe lifecycle, default roles, model-specific defaults and supported parameter values. Operations hold concurrency, timeouts, caching and extraction prompts.
Optional `applications` metadata is a list of non-empty strings,
such as `[embeddings]` or `[data_extraction, description_writing]`. These labels help readers find
models. Migrated operations select defaults under `callers`. Application labels are not sent to APIs.
Provider `documentation` links, including `model_cards`, are reference material
and are independent of request URLs in `apis.<api>.endpoint`.

The following excerpt shows the extraction settings in a complete ExAPI Registry.

```yaml
version: 4
providers:
  openai:
    apis:
      responses:
        endpoint: https://api.openai.com/v1/responses
    models:
      gpt-6-luna:
        status: active
        applications: [data_extraction, description_writing]
        apis: [responses]
        default_for: [global, test, generate.ai]
        defaults:
          reasoning:
            effort: none
          text:
            verbosity: low
        parameter_schema:
          type: object
          properties:
            reasoning: {type: string, enum: [none, low, medium, high, xhigh, max]}
            verbosity: {type: string, enum: [low, medium, high]}
operations:
  extract.ai:
    actions:
      run:
        compatible_apis:
          - provider: openai
            api: responses
            credential_sources: {customer: wrangles_secrets, service: aws_secrets_manager}
        defaults:
          default_concurrency: 32
          request_timeout_seconds: 12
          retries: 1
callers:
  wranglespy:
    operations:
      extract.ai:
        actions:
          run:
            default_selection: {provider: openai, api: responses, model: gpt-6-luna}
```

`status` is `active`, `deprecated`, or `retired`. It describes the model's status
in this ExAPI Registry, not a live availability check against the provider. A model
can serve several roles through `default_for`; each role has one default within
a provider. Retired entries cannot hold default roles. Deprecated entries remain
usable, including through default roles. Explicit model selection remains available
for compatibility, including unlisted custom
models and dated snapshots. Provider errors still determine actual availability.
Selecting a deprecated model logs a warning naming its provider and model, then
continues normally. This also applies to configured defaults, saved definitions,
and tests. The warning is issued once per operation, outside row and retry loops;
reading or resolving the ExAPI Registry does not emit warnings.

The `global` and opt-in `test` roles remain available for generation. Extraction and general embeddings select their default model from the caller's action. GitHub extraction tests can use a complete `WRANGLES_AI_CONFIG` replacement to select a different model.

Model parameter schemas declare the reasoning, verbosity and embedding task choices an editor can display. A finite `enum` lists the choices. A `false` property schema marks an unsupported option. Provider availability is checked when making a request.

Use `protocol_defaults` for tuning that applies only to a specific protocol:

```yaml
gpt-4o-mini:
  status: active
  default_for: []
  protocol_defaults:
    chat_completions:
      temperature: 0.2
```

## Resolution and Overrides

The caller's action selects a provider, API and optional model. Shared defaults merge in API, model, protocol, operation/action and caller/action order. Explicit arguments take precedence, including `False` and `0`.
Endpoint overrides remain available in APIs that already expose them.

Packaged operations default to one additional retry after the first attempt,
except Gemini URL retrieval, which defaults to no retries. Set `retries: 0`
to disable retries. Temperature is model-specific: modern OpenAI
models and Gemini URL retrieval leave it unset, while legacy GPT-4o Chat Completions
keeps `0.2`. Unset temperature uses the provider's default (`1.0` for Gemini 3).

For extraction, an explicit `model` overrides the saved model for that call. Omitting it preserves the saved model, then falls back to the caller's selection. Both tuning and runtime defaults are resolved for that
selected model before applying explicit caller overrides.
Extraction accepts the simple recipe form `reasoning: none` and the equivalent
nested form `reasoning: {effort: none}`. Direct Python calls likewise accept
`reasoning="none"` or `reasoning={"effort": "none"}`. A scalar is normalized to
the object form before resolving overrides; nested objects retain their other
reasoning options.
Explicit reasoning takes precedence over saved reasoning, which takes precedence
over configured reasoning. Extraction defaults to `none` for every model,
including unlisted and future models. Reasoning is always sent to the provider;
unsupported settings produce a provider error instead of silently applying the
provider default. Extraction checks verbosity against the API, model, operation and
caller parameter schemas. If a rule excludes `low`, both the ExAPI Catalog
and the default request omit the `low` fallback. A configured or explicit
`medium` still applies when the schemas allow it. A caller can require
verbosity. The resolver checks that requirement and any conditions on reasoning
after combining the Registry defaults, saved reasoning and explicit arguments.
Saved `ReasoningEffort` accepts a string, including extended efforts such as `high`. The XL editor limits new explicit choices to its supported `none` and `low`. Extraction reads the first populated saved model setting in this order: `GPTModel`, `AIModel`, `model`, `GPTModelName`.

The config loader rejects malformed declarations, conflicting default roles,
and configured enum defaults outside declared supported values. It does not
contact providers or validate credentials. Provider compatibility and extraction
quality still require live validation when adopting a new model.

Python callers can inspect the effective policy without making an AI request:

```python
from wrangles import ai_config

extraction = ai_config.resolve("extract.ai")
embeddings = ai_config.resolve("embeddings")
trial = ai_config.resolve("generate.ai", role="test")

# Existing helper remains available.
assert ai_config.extract_ai() == extraction
```

`ai_config.load()` and `wrangles.api_config.load_snapshot().config` both return a defensive copy of the same ExAPI Registry. Model-based callers use `resolve()` or `extract_ai()` for effective request settings.

## Integrated Callers

| Operation | Callers | Configured settings |
| --- | --- | --- |
| `ai.choose`, `ai.score`, `ai.true_false`, `ai.decisions` (alias: `ai.answers`) | Python and recipe structured decisions | Provider, model, endpoint, concurrency, timeout, retries, cache |
| `search.ai_mode` | Python and recipe Google AI Mode search | SerpAPI engine, endpoint, locale parameters, concurrency, raw-response inclusion |
| `extract.ai` | Python and recipe extraction | Model, endpoints, model tuning, concurrency, timeout, retries, strictness, storage, cache, prompt |
| `embeddings` | `openai.embeddings` and recipe `create.embeddings` | Provider, model, endpoint, batch size, concurrency, timeout, retries, precision, dimensions, Jina task/normalization/truncation |
| `search.retrieve_link_content` | Python, recipe, and Gemini URL-context client | Model, endpoint/API version, concurrency, per-URL deadline, retries, thinking level, temperature/top-p/top-k/token limits/stop sequences |
| `generate.ai` | Python and recipe generation | Model, endpoint, reasoning/text tuning, concurrency, timeout, retries, strictness |
| `huggingface` | Generic recipe task wrangle | Explicit model, endpoint, timeout, retries, task parameters |

Configured provider request options use explicit allowlists so runtime settings
and ExAPI Registry metadata cannot leak into API payloads. Explicit request arguments
still override configured options. Gemini retrieval also accepts caller-supplied
`GenerateContentConfig` options through keyword arguments. Extraction retains
`messages`/`examples` aliases and recipe
output-shape controls because existing callers use them. Private transport
arguments and unused generation scaffolding have been removed where redundant.

The ExAPI Registry governs WranglesPY callers. WranglesXL saved-model authoring and
WranglesJS note-generation calls still select models outside Python. Their model
defaults require a separate client integration. SerpAPI AI Mode and WrangleWorks
saved-model service endpoints own their server-side model selection.

## Provider Settings

### OpenAI

OpenAI embeddings retain `text-embedding-3-small` and their existing dimensions
unless explicitly configured otherwise.

OpenAI uses complete request URLs in `providers.openai.apis.<api>.endpoint`, including `/v1/responses`,
`/v1/chat/completions`, and `/v1/embeddings` on `api.openai.com`.
Provider documentation links are not request endpoints.

The public `openai.chatGPT` wrapper has been removed. Legacy Chat Completions
remains available through `extract.ai(protocol="chat_completions")`. Extraction
resolves configuration once per operation and uses a private transport for its
individual rows.

The packaged OpenAI model reasoning defaults are `none`. Extraction and
generation inherit those model settings without an operation-level reasoning
override, so configured model defaults remain effective. Extraction also sends
`none` when an unlisted model has no configured effort. Explicit caller and
saved-definition settings retain their precedence.

Generation remains unreleased. Its existing direct-Python and recipe strictness
defaults are represented by `strict` and `recipe_strict`, respectively.

Extraction combines `operations.extract.ai.actions.run.defaults` with the selected model and caller's settings.

### Jina

Jina requires an explicit model unless the caller's `embeddings` run selection already names a Jina model. Explicit Jina URLs retain
their existing provider inference. Jina uses the complete `/v1/embeddings`
request URL on `api.jina.ai` in `providers.jina.apis.embeddings.endpoint`.

The ExAPI Registry records Jina v5's `task` enum on the model: `retrieval.query`,
`retrieval.passage`, `text-matching`, `clustering`, and `classification`. Its
default is `text-matching`, matching the provider's documented default. Use
`retrieval.passage` for indexed documents and `retrieval.query` for search queries;
explicit caller `task` overrides the model default. Validation uses the selected
model's configured enum. Uncataloged older Jina models retain their existing task
validation, including v3's `separation` value. See the
[Jina API schema](https://api.jina.ai/openapi.json) for model-specific values.

### Google Gemini

Gemini URL retrieval defaults to `gemini-3.5-flash` and uses Google's
URL-context tools. Its packaged settings explicitly select
`thinking_level: minimal`, `request_timeout_seconds: 10`, and `retries: 0`.
The Google SDK dependency requires version `1.64.0` or later for these controls.
Use `model_id` to select another model, such as `gemini-3.6-flash`, and
`thinking_level` to override the configured thinking level. The wrapper accepts
`minimal`, `low`, `medium`, and `high`; actual support depends on the model.
Explicit `request_timeout_seconds` overrides the configured deadline.

The deadline covers one URL's provider request, including all configured retries.
A timeout produces the existing per-URL `Failure` result and preserves output
ordering. Cancellation and client cleanup may take a little longer. Queued URLs
receive their own deadline when their worker starts, so a batch can exceed 10
seconds when it needs multiple waves of requests.

Additional caller keyword arguments are forwarded to the SDK's
`GenerateContentConfig` and override configured generation defaults, including
options such as `max_output_tokens`, `top_p`, and `temperature`. Retrieval's
prompt, URL-context tool, response format, and HTTP settings remain managed by
the wrapper. An explicit `thinking_config` replaces the thinking configuration
as a whole, including any selected `thinking_level`. See the
[retrieval guide](search_retrieve_link_content.md) for recipe and Python usage.
`search.ai_mode` delegates its underlying model to SerpAPI/Google and has no
selectable LLM model in this API.

For Google, `providers.google.apis.generate_content.endpoint` is the SDK service root
`https://generativelanguage.googleapis.com`. The retrieval operation sets
`api_version: v1beta`; the SDK appends the model and method. With the default
`gemini-3.5-flash`, the complete request URL is
`https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash:generateContent`.
Both the base URL and version are configurable. See the
[Google API reference](https://ai.google.dev/api/generate-content).
Google model names with or without the SDK's `models/` prefix share the same
ExAPI Registry defaults. Declare only one spelling for each model in the ExAPI Registry.

### Typesafe

The four decision wrangles provide structured answers to common types of
questions through [Typesafe](https://docs.typesafe.ai/introduction).
`ai.choose` selects the best-fitting option, `ai.score` locates the input along
ordered criteria, and `ai.true_false` returns the probability that a statement
is true. `ai.decisions` (alias: `ai.answers`) answers any combination of these question types together.
They use Typesafe's `systemone` protocol at
`https://api.typesafe.ai/v1/systemone`, with `jev-1.13.0` as their pinned default
model. The three typed operations have their own model roles. Composite decisions use the caller’s `run` selection. Explicit unlisted Typesafe model names
remain available. Typesafe remains the packaged default provider; select
`provider: openrouter` to use Microsoft Decision as described below. Adding
another provider to the ExAPI Registry alone does not implement an adapter for it.

`ai.decisions` (alias: `ai.answers`) uses the caller’s `run` selection
and the shared `ai.answers` cache namespace.

Their packaged runtime defaults are 10 concurrent requests, a 30-second timeout,
and one additional attempt after a transient failure. Caching is off by default
(`defaults.cache.enabled: false`). Set `cache: true` in a recipe or `cache=True`
in Python to enable a bounded in-memory cache with a one-hour TTL, at most 512
entries, and a maximum value size of 65,536 bytes. When enabled, duplicate
in-flight requests share their result. Periodic cache logging is disabled.
`WRANGLES_AI_CACHE_*` environment controls take precedence over caller and
ExAPI Registry settings, independently of the existing `WRANGLES_EXTRACT_AI_CACHE_*`
controls. See [AI decisions](ai_answers.md) for question schemas, examples, output
columns, and cache overrides.

Keep credentials outside the ExAPI Registry. Supply `api_key` explicitly, use the local
`TYPESAFE_API_KEY` environment variable, or use `api_key: ${TYPESAFE_API_KEY}` in
a hosted recipe with that managed secret. Hosted secrets are supplied as recipe
variables; they are not placed in the worker's environment.

### OpenRouter

Select `provider: openrouter` on any of the four decision wrangles to use
`microsoft/microsoft-decision-1`, the packaged OpenRouter default for those roles.
An explicit `model` can select another compatible decision model; this adapter
does not call OpenRouter's chat or text-generation APIs.

The Decision-1 model belongs to Microsoft. Its route names the intermediary, API and
model ID to send on the wire. The endpoint belongs to OpenRouter.

```yaml
providers:
  microsoft:
    models:
      microsoft-decision-1:
        status: active
        routed_via:
          provider: openrouter
          api: decisions
          request_model: microsoft/microsoft-decision-1
  openrouter:
    apis:
      decisions:
        endpoint: https://openrouter.ai/api/alpha/decisions
```

For composite decisions, `provider: microsoft` selects this model and
`provider: openrouter` remains a supported spelling. The adapter uses
`protocol: decisions`. [OpenRouter Decisions API](https://openrouter.ai/docs/api/api-reference/alphadecisions/submit-a-decisions-request)

Supply `api_key` explicitly, use the local `OPENROUTER_API_KEY` environment
variable, or use `api_key: ${OPENROUTER_API_KEY}` with a managed recipe secret.
Authentication uses a Bearer token. Keep credentials outside the ExAPI Registry.

OpenRouter uses the same operation runtime defaults described above, including
**caching off by default**. Set `cache: true` in a recipe or `cache=True` in
Python to opt in. See [AI decisions](ai_answers.md#aidecisions) for a complete
Microsoft example and the provider's input and response requirements.

### Hugging Face

Hugging Face's generic task wrangle retains its required explicit `model`:
different tasks cannot share one model default. Its operation declares
`requires_model: true`, and model entries can supply task-specific `parameters`
and lifecycle status. Explicit parameters override configured values. Requests
use the configured HF Inference base plus the model ID, currently
`https://router.huggingface.co/hf-inference/models/{model}`. The wrangle preserves
raw JSON results and retries transient failures only. See the
[HF Inference reference](https://huggingface.co/docs/inference-providers/en/providers/hf-inference).

### Anthropic

The Anthropic provider entry is reserved for a future adapter. It does not
enable Anthropic extraction or other runtime support.
