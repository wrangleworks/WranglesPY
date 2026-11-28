# Outbound API Operation Inventory

**Review snapshot · November 28, 2026.** This inventory traces Wrangles operations and GitHub tests to the code that sends each provider request and selects its credential. It covers AI inference, search, embeddings and translation.

The **External API Registry** is the YAML we maintain. The copy shipped with WranglesPY defines **10** operations. The **External API Catalog** is the JSON generated from that Registry. It lists available choices and defaults by caller, operation and action. Today it lists **`ai.decisions` (alias: `ai.answers`)** and **`search.ai_mode`** for the `PY` caller. This inventory also traces provider calls beyond those two operations. [Registry operations][py-config] · [Caller selections][py-callers] · [Catalog design](api_configuration.md)

An editor can read the Catalog when it needs to display choices, for example when someone opens a saved wrangle for editing. At run time, the two pilot operations resolve their settings directly from a Registry snapshot. For `search.ai_mode`, WranglesPY passes the resolved settings to its SerpAPI client, which sends the search request. The run works independently of the generated JSON. [Registry lookup][run-resolution] · [Search run][run-search] · [External request][serp-ai]

Credential names below identify where an application, backend or job gets a key. A provider-issued public `key_id` identifies the billed credential. Two jobs can use the same variable name for different keys, or share one key across several operations. The deployed key IDs in this inventory still need billing verification. [OpenAI cost dimensions][costs]

## Terms Used in This Inventory

### Caller

The caller is the Wrangles product where an operation originates. Its choices and defaults apply throughout the run. The current Caller enum has three case-sensitive values. Each maps to a product ID in the Registry design. [Caller identity decision][caller-plan]

| Caller | Registry ID in the design | Origin |
| --- | --- | --- |
| `XL` | `wranglesxl` | A wrangle or recipe started in WranglesXL, including from its recipe editor. |
| `PY` | `wranglespy` | A direct WranglesPY call or a recipe launched directly from Python, including from a Python IDE. |
| `Web` | `wranglesweb` | A wrangle or recipe started in WranglesWeb. |

The shipped v3 Registry schema and generated Catalog currently support only `PY`. The `XL` and `Web` IDs are defined for their planned integrations. Under the design, a recipe started in XL keeps `XL` when WranglesJS submits it and Lambda-Recipes runs it in Python. [Pilot caller schema][caller-schema] · [Caller propagation](api_configuration.md#resolution)

GitHub Actions identifies a test workload. WranglesJS is the JavaScript SDK used by XL and Web. Lambda-Recipes and hosted Rai are backends. For legacy requests, the plan proposes recording a missing origin separately from the Caller enum. [Caller plan][caller-plan] · [GitHub test workloads](#github-actions-test-operations)

### Service and Action

For a wrangle service, record one of two lowercase action values.

| Action | Meaning | Example |
| --- | --- | --- |
| `run` | Apply a wrangle to input data. | Run inline or saved `extract.ai`, query a semantic lookup, or predict with a saved Classify model. |
| `edit` | Create or change a saved wrangle, its settings, or its training data. | Save an extraction definition, train a Classify model, or build a new or revised semantic lookup index. |

The Python pilot uses the literal key `wrangle.execute` for `run` in both the Registry YAML and Catalog JSON. The earlier design terms `definition.save` and `index.build` both map to `edit` in this inventory. The individual operations still tell us which edits call a provider. [Pilot action keys][py-callers] · [Original design decisions][caller-plan]

### Other Terms

| Term | How we use it |
| --- | --- |
| **UI surface** | Where someone works. In documentation, call the usual XL surfaces **run wrangle**, **edit wrangle** and **recipe editor**. For direct Python work, use **Python IDE**. Several surfaces can belong to one caller. The Registry looks up choices by caller, operation and action. [Registry lookup][run-resolution] |
| **Operation** | The named task Wrangles performs, such as `extract.ai` or `search.ai_mode`. One run may make several provider requests. |
| **Backend and runtime** | The backend is the deployed component handling the work, such as the `train-lookup` Lambda. The runtime is the software that runs an operation, such as WranglesPY inside Lambda-Recipes. |
| **Client** | The code that sends an outbound request to a named external provider API. Our standard practice is to use the provider’s SDK, as WranglesPY does with SerpAPI and Google. For a product reading the Catalog, name the product or editor directly, such as “the XL editor reads the Catalog.” [SerpAPI client][serp-key] · [Google client][gemini-tool] |
| **Workload** | A service run is the simplest workload. Use **workload** when grouping runs for tracking or billing, such as a GitHub test job that trains a lookup, queries it and runs other wrangles. |

**Model fields.** In a saved `extract.ai` run, `model_id` identifies the saved custom (DIY) wrangle and `model` selects the provider model. Use **provider model** in prose. The Registry and Catalog already use `model` for that selection. Renaming it to `provider_model` would require a schema migration for the same value. For a routed model, Microsoft supplies Decision-1 and OpenRouter operates the API used to access it. The Registry’s `routed_via.request_model` holds the identifier OpenRouter expects in the request. [Extraction arguments][extract-model-fields] · [Catalog choice fields][public-choice] · [Microsoft route][decision-routes]

**Provider API, endpoint and request.** The API is the provider interface selected for an operation. The endpoint is the address the client calls. Each HTTP call to it is one request. The Registry already stores the URL at `providers.<provider>.apis.<api>.endpoint`. SerpAPI’s `google` and `google_ai_mode` APIs share `https://serpapi.com/search` and have distinct `fixed_query.engine` values. The Catalog exposes the API name and its public options. The client uses the endpoint at execution time. [SerpAPI definitions][serp-routes] · [Search request][serp-ai] · [Catalog export][catalog-export]

## Extraction and Decisions

For a saved extraction, **run wrangle** and **recipe editor** are two XL surfaces where someone can apply the same definition to data. In inventory terms, both have caller `XL`, operation `extract.ai` and action `run`. Changing the definition on the **edit wrangle** surface is an `edit`. The recipe’s `model_id` identifies the saved definition. A direct `wrangles.extract.ai` call from a **Python IDE** accepts the same `model_id` and an optional provider `model`. [XL run request][xl-extract] · [Python arguments][extract-model-fields]

| Wrangles operation | Run service and provider request | Credential and evidence |
| --- | --- | --- |
| `extract.ai`, inline or saved | WranglesPY runs both forms. The default is OpenAI Responses with `model` set to `gpt-6-luna`. An explicit endpoint or protocol can select legacy Chat Completions on this revision. Optional `web_search` enables OpenAI’s native tool in the Responses request. | The Python call takes `api_key`. XL builds a recipe that references `OPENAI_API_KEY` and passes the saved `model_id` to the recipe runner. [Extraction runtime][py-extract] · [Web search tool][py-web-tool] · [XL run wrangle][xl-extract] · [Responses-only PR #1251][responses-pr] |
| `ai.decisions` (alias: `ai.answers`) | The default runs TypeSafe’s Jev (`model` is `jev-1.13.0`) through the `systemone` API at `POST /v1/systemone`. For Microsoft’s `microsoft-decision-1`, `routed_via` selects OpenRouter’s `decisions` API. WranglesPY’s OpenRouter client posts `microsoft/microsoft-decision-1` to `/api/alpha/decisions`. Both operation names use the same resolver and transports. | The run takes an explicit `api_key` or uses the selected transport’s `TYPESAFE_API_KEY` or `OPENROUTER_API_KEY`. [Provider and router definitions][decision-routes] · [Credential selection][decision-key] |
| `ai.choose`, `ai.score`, `ai.true_false` | Three typed operations on those same two transports. Each has its own Registry settings and Python function. The Catalog lists the composite decision operation. | Same provider-specific key selection as `ai.decisions` (alias: `ai.answers`). [Public functions][decision-ops] · [Per-operation settings][decision-settings] |

## Search and Retrieval

| Wrangles operation | Provider API and request | Credential and evidence |
| --- | --- | --- |
| `search.find_links` | The SerpAPI client calls the provider SDK’s `search` method with `q`, result count and recipe parameters. SerpAPI defaults to `engine=google` when the request omits the engine. Classic search also accepts extra parameters. | An explicit API key from the recipe or client configuration, or `SERPAPI_API_KEY`. [Classic request][serp-classic] · [Client credential][serp-key] |
| `search.ai_mode` | For SerpAPI’s `google_ai_mode` API, WranglesPY’s SerpAPI client uses the SDK’s `request` method to call `GET /search` with fixed `engine=google_ai_mode` and `output=md`, then reads the Markdown response. | An explicit API key from the recipe or client configuration, or `SERPAPI_API_KEY`. [Engine definitions][serp-routes] · [Actual request][serp-ai] |
| `search.retrieve_link_content` | The Google Gen AI SDK calls Gemini `generateContent` with the URL Context tool to read the supplied links. The default provider model is `gemini-3.5-flash`. This operation’s existing Python and recipe argument `model_id` selects the Gemini model, an exception to the DIY naming convention. | An explicit API key from the recipe or client configuration, then `GOOGLE_API_KEY` or `GEMINI_API_KEY`. [Gemini credential][gemini] · [URL Context request][gemini-tool] · [Configured model][gemini-model] · [Existing Python argument][gemini-model-arg] |

## Semantic Lookup, Classify and Map Headings

| Action and operation | Backend and provider request | Credential and evidence |
| --- | --- | --- |
| `edit` · Train or rebuild a semantic lookup (`train.lookup`) | WranglesPY submits the lookup content to the training backend. The Lookup-DIY trainer embeds the matching text using `text-embedding-3-small`, 512 dimensions, at `openai.wrangle.works/v1/embeddings` before writing the index. | Trainer `OPENAI_API_KEY`. A previous names-only check confirmed the variable on `train-lookup` in `us-east-2`. Which public key the proxy bills remains open. [Python submission][lookup-submit] · [Trainer request][lookup-build] · [Deployment check][static-plan] |
| `run` · Query a semantic lookup (`lookup.semantic`, also legacy `lookup` for an embedding-based DIY lookup) | Lookup-DIY embeds query text with the same small model and 512 dimensions for stock indexes, then searches the saved vectors. Stock serving passes no endpoint override. The bespoke branch merges saved embedding settings into its request. Key lookup takes its own database path. | The serving process reads its own `OPENAI_API_KEY`. Verify its billed identity independently of the build. [Variant dispatch][lookup-dispatch] · [Stock request][lookup-query] · [Bespoke request][lookup-bespoke] · [Serving credential][lookup-key] |
| `edit` · Train a Classify model (`train.classify`) | The stock Classify trainer embeds training examples with `text-embedding-3-small`, 512 dimensions, and fits the classifier on those vectors. `OPENAI_PROXY` selects the embeddings endpoint. Source defaults to OpenAI directly. The October infrastructure inventory recorded the proxy override on `train-classify`. | Trainer `OPENAI_API_KEY`. [Train connector][classify-submit] · [Training recipe][classify-train] · [Endpoint configuration][classify-train-key] · [Infrastructure snapshot][proxy-infra] |
| `run` · Predict with a saved Classify model (`classify`) | WranglesPY sends the saved classifier’s `model_id` to `/wrangles/classify`. In the inspected stock serving implementation, OpenAI generates the input vectors and the saved Keras classifier predicts labels locally. Serving requests 512 dimensions and inherits the small model default from its pinned WranglesPY dependency. Routing also distinguishes default, v2 and bespoke targets. | The serving process has its own `OPENAI_API_KEY` and `OPENAI_PROXY` settings. Verify bindings per deployed target before attributing all classifiers to one credential. [Python request][classify-py] · [Stock prediction][classify-serve] · [Serve configuration][classify-serve-key] · [Dependency pin][classify-pin] · [Pinned model default][old-embeddings] · [Router][router] |
| Map Headings · `run` to suggest matches, `edit` to save or clear a mapping | The XL and Web Map tools call JS `mapHeadings` → `POST /dev/map-headings`. The Map Headings backend embeds the unique schema and candidate headings with `text-embedding-3-large`. It expects 3,072-dimensional vectors and ranks matches locally. Submitting or clearing a remembered mapping writes local reference data. | XL and Web send headings and the map ID to the backend. Its OpenAI SDK client uses the SDK’s default credentials. The deployed credential binding needs verification. [XL caller][map-xl] · [Web caller][map-web] · [JS route][map-js] · [Model and dimensions][map-dims] · [Embedding request][map-call] · [Matching][map-predict] · [Save and clear][map-save] |

## Notes and Translation

| Wrangles operation | Backend and provider request | Credential and evidence |
| --- | --- | --- |
| Generate recipe metadata notes (`recipe_notes`) | When editing a recipe’s metadata, XL sends that metadata and the recipe content to API-Core `POST /notes` to describe the recipe and its required variables. | Shared Notes Writer path below. [XL request mapping][notes-kinds] |
| Generate wrangle metadata notes (`wrangle_notes`) | When editing a wrangle’s metadata, XL sends its purpose, metadata and content. Core prepares a purpose-specific description and samples training data where applicable. | Shared Notes Writer path below. [Core input handling][notes-input] |
| Summarize recipe or function changes (`recipe_version_notes`) | XL's Notes dialog and Version Details compare reference and new content. Generating the summary is a `run` of the Notes Writer. Saving the text is an `edit` to the recipe or function metadata. | Shared Notes Writer path below. [XL callers][notes-kinds] |
| Translate (`translate`) | WranglesPY calls `/wrangles/translate`. The Wrangles-Translate backend calls DeepL directly over HTTP at `POST /v2/translate`, choosing the free or paid host from the key. | The backend first resolves the user’s `DEEPL_API_KEY`. On lookup failure it uses its own `DEEPL_AUTH_KEY`. Billing can therefore follow either credential. [WranglesPY call][translate-py] · [Backend key selection][translate-key] · [Fallback variable][translate-fallback] · [DeepL request][translate-wire] |

**Shared Notes Writer.** API-Core validates the incoming request and invokes the configured saved recipe through Lambda-Recipes as the Service User. The dedicated `NOTES_OPENAI_API_KEY` belongs to that recipe. Lambda resolves it. The reference recipe uses `extract.ai`, OpenAI Responses, `gpt-6-luna` and reasoning `none`. The selected private recipe version controls the effective settings. The three Notes operations share this provider step. Web's older Notes path appears under [backend retirements](#backend-retirements). [Recipe and credential contract][notes-binding] · [Reference recipe][notes-recipe]

## Other Provider Calls Found in the Review

| Wrangles operation | Provider request | Credential and evidence |
| --- | --- | --- |
| Create embeddings (`create.embeddings` / `wrangles.openai.embeddings`) | OpenAI `/v1/embeddings` defaults to `text-embedding-3-small`. Jina has its own `/v1/embeddings` payload and task settings. Jina needs an explicit model unless a replacement configuration provides a default. The recipe can specify a compatible endpoint. | Required `api_key` argument for the selected provider. The API call supplies the requested dimensions and task where supported. [Recipe arguments][embeddings-api] · [Provider request][embeddings-wire] · [Jina configuration][jina] |
| `generate.ai` | OpenAI Responses with `gpt-6-luna` by default. Optional `web_search` performs a separate HTTP GET against DuckDuckGo's HTML search before generation. | Supplied `api_key` for Responses. The DuckDuckGo request supplies no API credential. [Generation policy][generate] · [Search request][ddg] · [Call site][ddg-use] |
| `huggingface` | HTTP POST to the Hugging Face inference router for the provider model named in the recipe. | Required `api_token` forwarded as Bearer. [Inference request][hf] |
| `ai.agent` and `ai.skill` in local Python recipes | Both use the headless Copilot SDK with OpenAI Responses as its inference backend. The local default is `gpt-5-mini`. | A supplied `api_key` or `OPENAI_API_KEY`. [Recipe functions][local-agent-ops] · [Inference transport][local-agent] · [Credential resolution][local-agent-key] |
| Hosted Rai / Recipe Writer | WranglesAgent retrieves the saved Rai configuration, creates a provider Conversation and streams OpenAI Responses. These are three provider operations behind the hosted chat experience. The saved configuration supplies the model. | WranglesAgent’s `OPENAI_API_KEY`. The Rai configuration ID identifies an agent configuration. [Configuration read][rai-config] · [Conversation creation][rai-session] · [Inference][rai-run] · [WranglesAgent credential][rai-key] |

## GitHub Actions Test Operations

A GitHub test job is a workload. The test operations below include direct provider calls using a job credential and wrangle service runs using a backend credential. A single job can do both. The test code establishes which operations can incur usage. Attribution to an individual run also needs billing evidence.

**Five WranglesPY job definitions run the live suites.** They are CI `pytest` and conditional `test-container`, plus tagged-release `pytest`, `pytest-macos` and `test-container`. A matrix can run the same request more than once. Today those jobs populate `OPENAI_API_KEY` from a GitHub Actions secret. [CI matrix][ci-matrix] · [CI container][ci-container] · [Release matrix][tag-matrix] · [Release macOS][tag-mac] · [Release container][tag-container]

| Test operation | Provider use and credential source | Evidence |
| --- | --- | --- |
| WranglesPY tests of extraction, generation and embeddings | Live tests call OpenAI Responses and embeddings with the job's `OPENAI_API_KEY`. A compatibility test also calls Chat Completions. A saved-extraction fixture uses the `test` role to select a provider model. The job’s key identifies the billed credential, which can be shared by several workloads. | [Extraction][test-extract] · [Chat Completions][test-chat] · [Generation][test-generate] · [Embeddings][test-openai-emb] · [Test model role][test-role] |
| WranglesPY tests of classic search and URL retrieval | Live recipes call SerpAPI classic search with `SERPAPI_API_KEY` and Gemini URL Context with `GEMINI_API_KEY`. The pilot's AI Mode and decision contract tests block network calls and use synthetic credentials. | [Classic search][test-classic] · [URL retrieval][test-gemini] · [Pilot test transport][test-pilot] |
| WranglesPY tests of Jina embeddings | The Jina tests call the provider when `JINAAI_API_KEY` is present and mock HTTP otherwise. Among the five job definitions, only the tagged-release `pytest` matrix explicitly supplies it. | [Conditional Jina test][test-jina] · [Release environment][tag-matrix] |
| WranglesPY tests invoking hosted Classify, semantic lookup and translation | Tests train and run saved Classify and semantic lookup models and request hosted translation under the test account. The `run` and `edit` services trigger provider requests under credentials selected by the corresponding backend. For example, a semantic lookup training charge follows the trainer’s embedding credential. Correlating it with the GitHub job requires both run and billing evidence. | [Train Classify][test-classify-build] · [Saved Classify][test-classify] · [Train semantic lookup][test-py-lookup-build] · [Query semantic lookup][test-lookup] · [Translation][test-translate] |
| Lookup-DIY training tests | Main and tagged training jobs supply `OPENAI_API_KEY` and run vector-upload tests against the trainer. The corresponding serving jobs also list a key but select only CORS preflight tests. | [Training job][test-lookup-wf] · [Tagged training][test-lookup-tag] · [Vector test][test-lookup-build] · [Serving job][test-lookup-serve] · [CORS test][test-lookup-cors] |
| Translate run service tests | CI and production deployment workflows run the backend tests with a test user and fallback `DEEPL_AUTH_KEY`. Response-format cases mock DeepL. Batch-length and performance cases exercise the translation path without that mock. | [CI][deepl-ci] · [Deploy tests][deepl-deploy] · [Mocked and live cases][deepl-tests] |
| Standalone Extract-AI repository tests | Build and tagged jobs run the Lambda handler with a test user's token and internal backend credential. Saved-model integration cases resolve `OPENAI_API_KEY` through Core and can call OpenAI independently of Web user traffic. | [Main job][old-ci] · [Tagged job][old-ci-tag] · [Handler integration tests][old-tests] · [Key resolution][old-key] |

The WranglesPY workflows also expose `HUGGINGFACE_TOKEN`. The Hugging Face tests found here mock the HTTP request. Likewise, Core's Notes tests mock the runner, and the inspected Map Headings and Classify serving image builds establish no inference call. These workflows alone are insufficient evidence of a provider charge. [Hugging Face test][test-hf] · [Notes mocks][notes-tests] · [Map build][map-ci] · [Classify build][classify-ci]

[WranglesPY #1301][test-credential] tracks OIDC delivery of a designated test credential for the five WranglesPY jobs. [#1016][test-billing] tracks verifying that test spend can be distinguished from production in the cost report. Neither issue establishes the billed identity for backend-triggered CI calls.

## Backend Retirements

| Deployed component | Recorded intent | What still matters |
| --- | --- | --- |
| Dedicated OpenAI embeddings proxy (`openai.wrangle.works`) | **Open.** Classify #13 explicitly calls for redirecting classifier training so the proxy can be deleted. The infrastructure runbook records an alternative of moving the proxy to ECS and asks operators to identify all applications and backends that contact the proxy before removing the old route. | Lookup-DIY still names the proxy in its training recipe. Classify training and serving accept an endpoint override. The dated infrastructure snapshot confirms the trainer's override. Current traffic, the serving target and the upstream billed key still need reconciliation. [Classify #13][proxy-issue] · [Proxy runbook][proxy-plan] · [Lookup caller][lookup-build] |
| Standalone Wrangles-Extract-AI | **Open.** Extract-AI #14 tracks retirement and archival. Its README identifies Web via WranglesJS as the last application using the Lambda. Current XL uses the recipe runner for standalone saved extraction and Core for Notes. | Web’s version-notes and wrangle-list components still use WranglesJS to call the legacy Lambda directly. Wrangles-Routing also retains saved-model dispatch for the AI extraction variants. The repository’s CI invokes the Lambda handler in the test process. Traffic evidence is still needed to identify which applications reach the deployed Lambda. [Retirement issue][extract-retirement] · [Service README][old-readme] · [Web version notes][web-version] · [Web wrangle notes][web-notes] · [WranglesJS call][old-js] · [Routing table][router] · [Web migration][web-issue] · [SDK cleanup][js-issue] |

## Coverage and Remaining Evidence

- **Gateway embeddings route.** The source inventory identifies `POST /wrangles/create/embeddings` as a separate Lambda, `routeCreateEmbeddings`. Its downstream target and credential are unverified. The separate Embeddings backend runs its own MRO-BERT model and returns an OpenAI-shaped result. A matching response format alone cannot identify the Lambda's backend. [Gateway route][gateway-embeddings] · [MRO-BERT handler][mro]
- **Neighboring operations.** Map table detection loads a local TensorFlow model. Extract Attributes uses Quantulum3, and Extract Properties describes a tokenizer and index. The Registry’s Anthropic provider entry has no model or operation. The sources establish no external inference charge for those paths. [Table detector][map-table] · [Extract Attributes][attributes] · [Extract Properties][properties] · [Anthropic entry][anthropic]
- **Broader organization usage.** Product Research has a separate SerpAPI client and the PDF project passes document text from Google Document AI to OpenAI Chat Completions. Their source establishes provider use independently of the stock Wrangles operations above. Customer-specific classifiers, arbitrary recipe HTTP/connectors and provider billing collectors have their own destinations and credentials. Their traffic cannot be assigned to a stock operation from the provider name alone. [Product Research search][research-search] · [PDF extraction][pdf] · [Billing collector][costs]
- **For the joint review.** Confirm deployment-specific public key IDs for lookup training and serving, Classify training and serving, heading suggestions, Notes, Rai, the DeepL fallback and live CI. Check which billed IDs are shared and whether CI-triggered backend calls can be distinguished. Record the environment and evidence for each confirmed ID. The inventory and the two backend retirement issues establish source paths and intent. A matching cost record can confirm the billed ID even when multiple operations use the same model.

[py-config]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/ai_defaults.yml#L193-L317
[extract-model-fields]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/extract.py#L198-L205
[public-choice]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/api_config/resolver.py#L45-L59
[catalog-export]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/api_config/catalog.py#L14-L34
[run-resolution]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/api_config/resolver.py#L225-L244
[run-search]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/search/__init__.py#L52-L70
[gemini-model-arg]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/search/__init__.py#L119-L136
[py-callers]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/ai_defaults.yml#L319-L329
[caller-plan]: https://github.com/wrangleworks/WranglesPY/issues/1206
[caller-schema]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/api_config/structure.py#L43-L50
[costs]: https://github.com/wrangleworks/System-Recipes/blob/0011208a2563cd8eaf6c5e5da3989d6785bc6263/recipes/provider_usage_costs/docs/technical.md#L41-L54
[py-extract]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/extract.py#L239-L269
[py-web-tool]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/extract.py#L103-L120
[xl-extract]: https://github.com/wrangleworks/WranglesXL/blob/10f58362dc7f39e83c9ffd55bd4cf390d3c4d485/src/taskpane/components/buttons/RunCustomWrangle/standaloneExtractAI.ts#L30-L64
[decision-routes]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/ai_defaults.yml#L133-L160
[decision-key]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/ai/_decisions.py#L345-L374
[decision-ops]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/ai/__init__.py#L33-L108
[decision-settings]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/ai_defaults.yml#L193-L240
[serp-classic]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/clients/serp_api.py#L191-L205
[serp-key]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/clients/serp_api.py#L167-L185
[serp-routes]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/ai_defaults.yml#L165-L173
[serp-ai]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/clients/serp_api.py#L241-L262
[gemini]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/clients/gemini.py#L44-L79
[gemini-tool]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/clients/gemini.py#L140-L187
[gemini-model]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/ai_defaults.yml#L77-L91
[lookup-submit]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/train.py#L222-L247
[lookup-build]: https://github.com/wrangleworks/Wrangles-Lookup-DIY/blob/2ae87c4bd8593c2e3f0d9a2cab839e6c2b64da76/train/src/model.py#L325-L333
[lookup-dispatch]: https://github.com/wrangleworks/Wrangles-Lookup-DIY/blob/2ae87c4bd8593c2e3f0d9a2cab839e6c2b64da76/serve/src/app.py#L135-L155
[lookup-query]: https://github.com/wrangleworks/Wrangles-Lookup-DIY/blob/2ae87c4bd8593c2e3f0d9a2cab839e6c2b64da76/serve/src/model.py#L224-L234
[lookup-bespoke]: https://github.com/wrangleworks/Wrangles-Lookup-DIY/blob/2ae87c4bd8593c2e3f0d9a2cab839e6c2b64da76/serve/src/model.py#L355-L375
[lookup-key]: https://github.com/wrangleworks/Wrangles-Lookup-DIY/blob/2ae87c4bd8593c2e3f0d9a2cab839e6c2b64da76/serve/src/config.py#L1-L7
[classify-submit]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/train.py#L57-L84
[classify-train]: https://github.com/wrangleworks/Wrangles-Classify/blob/300b10457511071dac0434df64cf9c17a254b228/train/src/model.py#L193-L238
[classify-train-key]: https://github.com/wrangleworks/Wrangles-Classify/blob/300b10457511071dac0434df64cf9c17a254b228/train/src/config.py#L7-L10
[proxy-infra]: https://github.com/wrangleworks/API-Core/blob/aa9ef4dded740cc30c4c4bfb4c7b6ef6ee543460/docs/gateway/current-state.md#L340-L348
[classify-py]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/classify.py#L41-L56
[classify-serve]: https://github.com/wrangleworks/Wrangles-Classify/blob/300b10457511071dac0434df64cf9c17a254b228/serve/src/model.py#L24-L41
[classify-serve-key]: https://github.com/wrangleworks/Wrangles-Classify/blob/300b10457511071dac0434df64cf9c17a254b228/serve/src/config.py#L5-L8
[classify-pin]: https://github.com/wrangleworks/Wrangles-Classify/blob/300b10457511071dac0434df64cf9c17a254b228/serve/requirements.txt#L1-L3
[old-embeddings]: https://github.com/wrangleworks/WranglesPY/blob/9aa2753c54f36bfdf20c18980566343bf1781760/wrangles/openai.py#L197-L205
[router]: https://github.com/wrangleworks/Wrangles-Routing/blob/d29d7fc69cd40036f3ccd7b3bc993b69ef02f3ae/src/app.py#L16-L25
[map-xl]: https://github.com/wrangleworks/WranglesXL/blob/10f58362dc7f39e83c9ffd55bd4cf390d3c4d485/src/taskpane/components/elements/MapTools.tsx#L96-L106
[map-web]: https://github.com/wrangleworks/WranglesWeb/blob/6592933de64f58285229574b13dfd1b008bf2126/src/taskpane/components/elements/MapTools.tsx#L70-L79
[map-js]: https://github.com/wrangleworks/WranglesJS/blob/6f53965ea6167f3bd9a1d7c73371c6169e006b4e/src/Wrangles.ts#L1542-L1566
[map-call]: https://github.com/wrangleworks/map-headings/blob/b97cc90c27e7180da062f8e5bf0cb664b2265514/src/model.py#L37-L57
[map-predict]: https://github.com/wrangleworks/map-headings/blob/b97cc90c27e7180da062f8e5bf0cb664b2265514/src/model.py#L86-L117
[map-dims]: https://github.com/wrangleworks/map-headings/blob/b97cc90c27e7180da062f8e5bf0cb664b2265514/src/model.py#L7-L10
[map-save]: https://github.com/wrangleworks/map-headings/blob/b97cc90c27e7180da062f8e5bf0cb664b2265514/src/app.py#L90-L136
[notes-kinds]: https://github.com/wrangleworks/API-Core/blob/aa9ef4dded740cc30c4c4bfb4c7b6ef6ee543460/docs/notes-api.md#L100-L110
[notes-input]: https://github.com/wrangleworks/API-Core/blob/aa9ef4dded740cc30c4c4bfb4c7b6ef6ee543460/src/routes/notes.py#L90-L122
[notes-binding]: https://github.com/wrangleworks/API-Core/blob/aa9ef4dded740cc30c4c4bfb4c7b6ef6ee543460/docs/notes-api.md#L207-L233
[notes-recipe]: https://github.com/wrangleworks/API-Core/blob/aa9ef4dded740cc30c4c4bfb4c7b6ef6ee543460/tests/fixtures/notes_writer/recipe.yaml#L1-L22
[translate-py]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/translate.py#L104-L120
[translate-key]: https://github.com/wrangleworks/Wrangles-Translate/blob/275a3229ad152329d478762ecce0a0a830263e9b/src/app.py#L63-L79
[translate-fallback]: https://github.com/wrangleworks/Wrangles-Translate/blob/275a3229ad152329d478762ecce0a0a830263e9b/src/config.py#L4-L6
[translate-wire]: https://github.com/wrangleworks/Wrangles-Translate/blob/275a3229ad152329d478762ecce0a0a830263e9b/src/deepl.py#L69-L95
[embeddings-api]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/recipe_wrangles/create.py#L200-L240
[embeddings-wire]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/openai.py#L325-L352
[jina]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/ai_defaults.yml#L116-L130
[generate]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/generate.py#L195-L213
[ddg]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/generate.py#L18-L38
[ddg-use]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/generate.py#L259-L265
[hf]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/recipe_wrangles/main.py#L836-L865
[local-agent-ops]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/ai/__init__.py#L16-L30
[local-agent]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/ai/agents/runtime.py#L60-L74
[local-agent-key]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/ai/agents/runtime.py#L123-L150
[rai-config]: https://github.com/wrangleworks/WranglesAgent/blob/caf2d90ee0a6dd497e3bba9e3608354510a69630/src/app/responses_runtime.py#L295-L312
[rai-session]: https://github.com/wrangleworks/WranglesAgent/blob/caf2d90ee0a6dd497e3bba9e3608354510a69630/src/app/responses_runtime.py#L342-L354
[rai-run]: https://github.com/wrangleworks/WranglesAgent/blob/caf2d90ee0a6dd497e3bba9e3608354510a69630/src/app/responses_runtime.py#L391-L407
[rai-key]: https://github.com/wrangleworks/WranglesAgent/blob/caf2d90ee0a6dd497e3bba9e3608354510a69630/README.md#L360-L365
[ci-matrix]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/.github/workflows/ci.yml#L113-L123
[ci-container]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/.github/workflows/ci.yml#L260-L294
[tag-matrix]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/.github/workflows/publish-tagged.yml#L114-L125
[tag-mac]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/.github/workflows/publish-tagged.yml#L176-L186
[tag-container]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/.github/workflows/publish-tagged.yml#L251-L279
[test-extract]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/tests/recipes/wrangles/test_extract.py#L3668-L3685
[test-chat]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/tests/recipes/wrangles/test_extract.py#L4318-L4346
[test-py-lookup-build]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/tests/connectors/test_train.py#L1161-L1188
[test-generate]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/tests/recipes/wrangles/test_generate.py#L7-L38
[test-openai-emb]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/tests/test_wrangles.py#L324-L344
[test-role]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/tests/conftest.py#L17-L27
[test-classic]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/tests/recipes/wrangles/test_search.py#L18-L43
[test-gemini]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/tests/recipes/wrangles/test_search.py#L423-L445
[test-pilot]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/tests/test_api_catalog.py#L35-L46
[test-jina]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/tests/recipes/wrangles/test_create.py#L1823-L1852
[test-classify]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/tests/recipes/wrangles/test_main.py#L31-L53
[test-classify-build]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/tests/connectors/test_train.py#L286-L327
[test-lookup]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/tests/recipes/wrangles/test_main.py#L6897-L6922
[test-translate]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/tests/recipes/wrangles/test_main.py#L3671-L3688
[test-lookup-wf]: https://github.com/wrangleworks/Wrangles-Lookup-DIY/blob/2ae87c4bd8593c2e3f0d9a2cab839e6c2b64da76/.github/workflows/publish-main-train.yml#L37-L47
[test-lookup-tag]: https://github.com/wrangleworks/Wrangles-Lookup-DIY/blob/2ae87c4bd8593c2e3f0d9a2cab839e6c2b64da76/.github/workflows/publish-tagged-train.yml#L30-L40
[test-lookup-build]: https://github.com/wrangleworks/Wrangles-Lookup-DIY/blob/2ae87c4bd8593c2e3f0d9a2cab839e6c2b64da76/train/test_train/test_train.py#L77-L98
[test-lookup-serve]: https://github.com/wrangleworks/Wrangles-Lookup-DIY/blob/2ae87c4bd8593c2e3f0d9a2cab839e6c2b64da76/.github/workflows/publish-main-serve.yml#L38-L49
[test-lookup-cors]: https://github.com/wrangleworks/Wrangles-Lookup-DIY/blob/2ae87c4bd8593c2e3f0d9a2cab839e6c2b64da76/serve/test_serve/test_cors.py#L32-L48
[deepl-ci]: https://github.com/wrangleworks/Wrangles-Translate/blob/275a3229ad152329d478762ecce0a0a830263e9b/.github/workflows/ci.yml#L64-L73
[deepl-deploy]: https://github.com/wrangleworks/Wrangles-Translate/blob/275a3229ad152329d478762ecce0a0a830263e9b/.github/workflows/deploy-prod.yml#L76-L84
[deepl-tests]: https://github.com/wrangleworks/Wrangles-Translate/blob/275a3229ad152329d478762ecce0a0a830263e9b/src/tests/test_api.py#L83-L142
[old-ci]: https://github.com/wrangleworks/Wrangles-Extract-AI/blob/d8513f6238455c548baa0e758e46d5e1370d96d2/.github/workflows/build-main.yml#L29-L41
[old-ci-tag]: https://github.com/wrangleworks/Wrangles-Extract-AI/blob/d8513f6238455c548baa0e758e46d5e1370d96d2/.github/workflows/publish-tagged-versions.yml#L29-L40
[old-tests]: https://github.com/wrangleworks/Wrangles-Extract-AI/blob/d8513f6238455c548baa0e758e46d5e1370d96d2/tests/test_main.py#L87-L116
[old-key]: https://github.com/wrangleworks/Wrangles-Extract-AI/blob/d8513f6238455c548baa0e758e46d5e1370d96d2/src/app.py#L120-L136
[test-hf]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/tests/recipes/wrangles/test_huggingface_config.py#L35-L52
[notes-tests]: https://github.com/wrangleworks/API-Core/blob/aa9ef4dded740cc30c4c4bfb4c7b6ef6ee543460/tests/test_notes.py#L91-L116
[map-ci]: https://github.com/wrangleworks/map-headings/blob/b97cc90c27e7180da062f8e5bf0cb664b2265514/.github/workflows/build-main.yml#L33-L46
[classify-ci]: https://github.com/wrangleworks/Wrangles-Classify/blob/300b10457511071dac0434df64cf9c17a254b228/.github/workflows/build-main-serve.yml#L42-L53
[proxy-plan]: https://github.com/wrangleworks/API-Core/blob/aa9ef4dded740cc30c4c4bfb4c7b6ef6ee543460/docs/gateway/decommissioning.md#L53-L56
[old-readme]: https://github.com/wrangleworks/Wrangles-Extract-AI/blob/d8513f6238455c548baa0e758e46d5e1370d96d2/README.md#L1-L2
[web-version]: https://github.com/wrangleworks/WranglesWeb/blob/6592933de64f58285229574b13dfd1b008bf2126/src/taskpane/components/dialog/NotesDialog.tsx#L59-L74
[web-notes]: https://github.com/wrangleworks/WranglesWeb/blob/6592933de64f58285229574b13dfd1b008bf2126/src/taskpane/components/elements/UpdateWrangleListItem.tsx#L114-L130
[old-js]: https://github.com/wrangleworks/WranglesJS/blob/6f53965ea6167f3bd9a1d7c73371c6169e006b4e/src/Methods/Extract.ts#L136-L156
[gateway-embeddings]: https://github.com/wrangleworks/API-Core/blob/aa9ef4dded740cc30c4c4bfb4c7b6ef6ee543460/docs/gateway/current-state.md#L339-L346
[mro]: https://github.com/wrangleworks/Embeddings/blob/fbd43bb5bfd60bf789b8b517d4ccfcf03e3a3f39/serve/src/app.py#L57-L83
[map-table]: https://github.com/wrangleworks/Ingest-Spreadsheet/blob/bf3058c08b156c61abd5633a72e96ac8c271f0c4/serve/src/model.py#L94-L141
[attributes]: https://github.com/wrangleworks/Extract-Attributes/blob/739818f54a4474c8b018fee8347b8847bf59e85b/README.md#L1-L7
[properties]: https://github.com/wrangleworks/Wrangles-Extract-Properties/blob/b8fecbe99c024f10ffbc78c86530074b864f90ac/README.md#L1-L7
[anthropic]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/ai_defaults.yml#L181-L191
[research-search]: https://github.com/wrangleworks/LLM-Product-Research/blob/4f2a3a24c15aaec3471a92ad3417cfa52f28cba1/PRA/search/serpapi.py#L23-L55
[pdf]: https://github.com/wrangleworks/PDF/blob/cdb14928fc5dafb780dce02bd556bcc2b889a0ae/main.py#L58-L121
[responses-pr]: https://github.com/wrangleworks/WranglesPY/pull/1251
[static-plan]: https://github.com/wrangleworks/WranglesPY/issues/1206#fixed-keys-for-service-managed-operations
[test-credential]: https://github.com/wrangleworks/WranglesPY/issues/1301
[test-billing]: https://github.com/wrangleworks/WranglesPY/issues/1016
[proxy-issue]: https://github.com/wrangleworks/Wrangles-Classify/issues/13
[extract-retirement]: https://github.com/wrangleworks/Wrangles-Extract-AI/issues/14
[web-issue]: https://github.com/wrangleworks/WranglesWeb/issues/125
[js-issue]: https://github.com/wrangleworks/WranglesJS/issues/124
