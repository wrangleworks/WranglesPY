# Outbound API Operation Inventory

This inventory traces AI inference, search, embeddings and translation to the code that sends each provider request and selects its credential. The provider inventory dates from November 28, 2026. The PY and XL GitHub Actions test coverage was reviewed on December 2, 2026.

The **External API Registry** (ExAPI Registry) is the YAML we maintain. The packaged v5 ExAPI Registry defines **13** operations. The **External API Catalog** (ExAPI Catalog) is the generated JSON that lists available choices and defaults by caller, operation and action. PY and XL both have `run` selections for `ai.decisions` (alias: `ai.answers`), `embeddings`, `extract.ai`, `search.ai_mode` and `translate`. XL also has `edit` for `extract.ai` and `lookup.semantic`, and `summarize` for Notes. [Registry YAML][py-config] · [Catalog JSON][py-callers] · [Caller selections](api_configuration.md#caller-selections)

An editor can read the ExAPI Catalog when someone opens a saved wrangle for editing. At run time, WranglesPY resolves its selections directly from an ExAPI Registry snapshot. For `search.ai_mode`, WranglesPY passes the resolved settings to its SerpAPI client, which sends the search request. [ExAPI Registry lookup][run-resolution] · [Search run][run-search] · [External request][serp-ai]

Credential names below identify where an application, backend or job gets a key. A provider-issued public `key_id` can be declared on a fixed operation/action’s provider/API binding and exported as choice metadata. Two jobs can use the same variable name for different keys, or share one key across several operations. The deployed key IDs in this inventory still need billing verification. [OpenAI cost dimensions][costs]

## Credential Provisioning Review

The ExAPI Registry distinguishes customer-managed keys in **Wrangles Secrets** from WrangleWorks service and test keys, whose preferred store is **AWS Secrets Manager**. **GitHub Actions secrets are deprecated** for provider keys. An environment-variable name identifies how a process receives a value. Confirm its provisioning store in the owning deployment or workflow. [Credential provisioning policy](api_configuration.md#credential-provisioning-policy)

All 13 packaged operations declare the applicable owners. Customer and service workloads can use `ai.choose`, `ai.score`, `ai.true_false`, `ai.decisions` (alias: `ai.answers`), `search.ai_mode`, `translate`, `extract.ai`, `generate.ai`, `embeddings` (used by `create.embeddings`), `search.retrieve_link_content` and `huggingface`. Lookup training (`edit` \* `lookup.semantic`) and Notes Writer (`summarize` \* Notes) declare only the service owner. The packaged ExAPI Registry has no verified deployment-specific `key_id`. [Packaged ExAPI Registry][py-config]

| Action \* Operation (wrangle) | Observed provisioning | Next change in the owning repository |
| --- | --- | --- |
| `run` \* `translate` | Core resolves customer keys from Wrangles Secrets. A successful lookup without a DeepL mapping selects the shared AWS key. Translate CI uses that same AWS credential. | **Wrangles-Translate.** The ExAPI Catalog selection check is deployed in production revision 16. Verify any remaining company-owned mappings before retiring the former shared key. [Service PR][translate-contract] · [Backend lookup][translate-key] · [ECS task][translate-ecs] · [Test credential][deepl-ci] |
| `summarize` \* Notes | The Notes Writer provisioning contract puts the shared provider key in a closed, recipe-owned Wrangles Secret. Core checks for it and Lambda-Recipes resolves it for the Service User. | **API-Core and Lambda-Recipes.** Move the shared key and its readiness check to an AWS-backed binding scoped to Notes Writer. Verify all three Notes request kinds and keep customer recipes isolated from the service key. [Notes provisioning contract][notes-binding] |
| `edit` \* `lookup.semantic` | The Lookup-DIY trainer receives `OPENAI_API_KEY` and calls a proxy. The environment variable establishes neither its store nor the upstream billed key. | **Wrangles-Lookup-DIY.** Verify the deployed trainer’s source and the proxy’s billing identity. Migrate the service binding if needed before adding a public `key_id`. [Trainer request][lookup-build] · [Deployment evidence][static-plan] |
| `run` \* `extract.ai` and `run` \* `generate.ai` | Five WranglesPY live test job definitions obtain the OpenAI key from GitHub Actions secrets. Other provider-specific jobs are listed under GitHub Actions Test Operations. | **WranglesPY.** Use OIDC to retrieve the designated OpenAI test credential from AWS in [#1301][test-credential]. Review the other provider keys in the workflows that own them. [Live test inventory](#github-actions-test-operations) |

## Terms Used in This Inventory

### Caller

The caller is the Wrangles product where an operation originates. Its choices and defaults apply throughout the run. The current Caller enum has three case-sensitive values. Each maps to a product ID in the ExAPI Registry design. [Caller identity decision][caller-plan]

| Caller | ExAPI Registry ID in the design | Origin |
| --- | --- | --- |
| `XL` | `wranglesxl` | A wrangle or recipe started in WranglesXL, including from its recipe editor. |
| `PY` | `wranglespy` | A direct WranglesPY call or a recipe launched directly from Python, including from a Python IDE. |
| `Web` | `wranglesweb` | A wrangle or recipe started in WranglesWeb. |

The v5 ExAPI Registry and ExAPI Catalog support `PY` and `XL`. The `Web` ID is planned. The XL integration needs to carry `XL` through WranglesJS and Lambda-Recipes when someone runs a recipe in Excel. [Caller schema][caller-schema] · [Caller propagation](api_configuration.md#resolution)

GitHub Actions identifies a test workload. WranglesJS is the JavaScript SDK used by XL and Web. Lambda-Recipes and hosted Rai are backends. For legacy requests, the plan proposes recording a missing origin separately from the Caller enum. [Caller plan][caller-plan] · [GitHub test workloads](#github-actions-test-operations)

### Service and Action

The action names the work the caller requests. Wrangle services usually use `run` or `edit`. Notes uses `summarize` for all three request kinds.

| Action \* Operation (wrangle) | Meaning of the action |
| --- | --- |
| `run` \* `extract.ai` | Apply a wrangle to input data. |
| `edit` \* `lookup.semantic` | Create or change a saved wrangle, its settings, its metadata or its training data. |
| `summarize` \* Notes | Generate a description or a change summary that the caller can review and save. |

The first column pairs the caller’s action with a wrangle name or a product feature such as Notes or Map Headings. Other columns identify the request kind, training connector or test workload where relevant.

The ExAPI Registry and ExAPI Catalog share schema v5 and use `run`, `edit` and `summarize` as action keys. Notes uses the operation ID `notes` and action `summarize` for all three request kinds. [ExAPI Registry and ExAPI Catalog guide](api_configuration.md#backend-actions-and-fixed-key-ids) · [Delivery plan][caller-plan]

### Other Terms

| Term | How we use it |
| --- | --- |
| **UI surface** | Where someone works. In documentation, call the usual XL surfaces **run wrangle**, **edit wrangle** and **recipe editor**. For direct Python work, use **Python IDE**. Several surfaces can belong to one caller. The ExAPI Registry looks up choices by caller, operation and action. [ExAPI Registry lookup][run-resolution] |
| **Operation** | The named task Wrangles performs, such as `extract.ai`, `search.ai_mode` or Notes. One operation may make several provider requests. |
| **Backend and runtime** | The backend is the deployed component handling the work, such as the `train-lookup` Lambda. The runtime is the software that runs an operation, such as WranglesPY inside Lambda-Recipes. |
| **Client** | The code that sends an outbound request to a named external provider API. Our standard practice is to use the provider’s SDK, as WranglesPY does with SerpAPI and Google. For a product reading the ExAPI Catalog, name the product or editor directly, such as “the XL editor reads the ExAPI Catalog.” [SerpAPI client][serp-key] · [Google client][gemini-tool] |
| **Workload** | A service run is the simplest workload. Use **workload** when grouping runs for tracking or billing, such as a GitHub test job that trains a lookup, queries it and runs other wrangles. |

**Model fields.** In a saved `extract.ai` run, `model_id` identifies the saved custom (DIY) wrangle and `model` selects the provider model. Use **provider model** in prose. The ExAPI Registry and ExAPI Catalog already use `model` for that selection. Renaming it to `provider_model` would require a schema migration for the same value. For a routed model, Microsoft supplies Decision-1 and OpenRouter operates the API used to access it. The ExAPI Registry’s `routed_via.request_model` holds the identifier OpenRouter expects in the request. [Extraction arguments][extract-model-fields] · [ExAPI Catalog choice fields][public-choice] · [Microsoft route][decision-routes]

**Provider API, endpoint and request.** The API is the provider interface selected for an operation. The endpoint is the address the client calls. Each HTTP call to it is one request. The ExAPI Registry already stores the URL at `providers.<provider>.apis.<api>.endpoint`. SerpAPI’s `google` and `google_ai_mode` APIs share `https://serpapi.com/search` and have distinct `fixed_query.engine` values. The ExAPI Catalog exposes the API name and its public options. The client uses the endpoint at execution time. [SerpAPI definitions][serp-routes] · [Search request][serp-ai] · [ExAPI Catalog export][catalog-export]

## Extraction and Decisions

For a saved extraction, **run wrangle** and **recipe editor** are two XL surfaces where someone can apply the same definition to data. In inventory terms, both have caller `XL`, operation `extract.ai` and action `run`. Changing the definition on the **edit wrangle** surface is an `edit`. The recipe’s `model_id` identifies the saved definition. A direct `wrangles.extract.ai` call from a **Python IDE** accepts the same `model_id` and an optional provider `model`. [XL run request][xl-extract] · [Python arguments][extract-model-fields]

| Action \* Operation (wrangle) | Service and provider request | Credential and evidence |
| --- | --- | --- |
| `run` \* `extract.ai` | WranglesPY runs inline and saved extraction using the caller’s ExAPI Registry selection. An explicit model wins over the saved model. The packaged default is OpenAI Responses with `gpt-6-luna`. The packaged Registry retires the legacy Chat Completions endpoint and protocol. Optional `web_search` enables OpenAI’s native tool in the Responses request. | The Python call takes `api_key`. XL builds a recipe that references `OPENAI_API_KEY` and passes the saved `model_id` to the recipe runner. [Extraction runtime][py-extract] · [Web search tool][py-web-tool] · [XL run wrangle][xl-extract] · [Responses-only PR #1251][responses-pr] |
| `edit` \* `extract.ai` | The `train.extract` connector creates or updates a saved AI extraction definition, including its columns, data and settings. | The connector submits the definition to Wrangles. The ExAPI Catalog exposes XL edit choices for the editor adoption in [WranglesXL #1259](https://github.com/wrangleworks/WranglesXL/issues/1259). A later run makes the inference request. [Save connector][extract-save] · [Extraction runtime][py-extract] |
| `run` \* `ai.decisions` (alias: `ai.answers`) | The default runs TypeSafe’s Jev (`model` is `jev-1.13.0`) through the `systemone` API at `POST /v1/systemone`. For Microsoft’s `microsoft-decision-1`, `routed_via` selects OpenRouter’s `decisions` API. WranglesPY’s OpenRouter client posts `microsoft/microsoft-decision-1` to `/api/alpha/decisions`. Both operation names use the same resolver and transports. | The run takes an explicit `api_key` or uses the selected transport’s `TYPESAFE_API_KEY` or `OPENROUTER_API_KEY`. [Provider and router definitions][decision-routes] · [Credential selection][decision-key] |
| `run` \* `ai.choose` | Choose among the supplied options. The result includes the choice, confidence and probabilities. | TypeSafe or OpenRouter key for the selected transport. [Public functions][decision-ops] · [Credential selection][decision-key] |
| `run` \* `ai.score` | Score the input against ordered criteria on the provider’s native scale. | TypeSafe or OpenRouter key for the selected transport. [Public functions][decision-ops] · [Per-operation settings][decision-settings] |
| `run` \* `ai.true_false` | Return the probability that each supplied statement is true. | TypeSafe or OpenRouter key for the selected transport. [Public functions][decision-ops] · [Per-operation settings][decision-settings] |

Each typed decision operation has its own ExAPI Registry settings. The generated ExAPI Catalog lists the composite operation, `ai.decisions` (alias: `ai.answers`). [Per-operation settings][decision-settings] · [Caller selections][py-callers]

## Search and Retrieval

| Action \* Operation (wrangle) | Provider API and request | Credential and evidence |
| --- | --- | --- |
| `run` \* `search.find_links` | The SerpAPI client calls the provider SDK’s `search` method with `q`, result count and recipe parameters. SerpAPI defaults to `engine=google` when the request omits the engine. Classic search also accepts extra parameters. | An explicit API key from the recipe or client configuration, or `SERPAPI_API_KEY`. [Classic request][serp-classic] · [Client credential][serp-key] |
| `run` \* `search.ai_mode` | For SerpAPI’s `google_ai_mode` API, WranglesPY’s SerpAPI client uses the SDK’s `request` method to call `GET /search` with fixed `engine=google_ai_mode` and `output=md`, then reads the Markdown response. | An explicit API key from the recipe or client configuration, or `SERPAPI_API_KEY`. [Engine definitions][serp-routes] · [Actual request][serp-ai] |
| `run` \* `search.retrieve_link_content` | The Google Gen AI SDK calls Gemini `generateContent` with the URL Context tool to read the supplied links. The default provider model is `gemini-3.5-flash`. This operation’s existing Python and recipe argument `model_id` selects the Gemini model, an exception to the DIY naming convention. | An explicit API key from the recipe or client configuration, then `GOOGLE_API_KEY` or `GEMINI_API_KEY`. [Gemini credential][gemini] · [URL Context request][gemini-tool] · [Configured model][gemini-model] · [Existing Python argument][gemini-model-arg] |

## Semantic Lookup, Classify and Map Headings

| Action \* Operation (wrangle) | Backend and provider request | Credential and evidence |
| --- | --- | --- |
| `edit` \* `lookup.semantic` | The `train.lookup` connector submits new or revised lookup content to the training backend. The Lookup-DIY trainer embeds the matching text using `text-embedding-3-small`, 512 dimensions, at `openai.wrangle.works/v1/embeddings` before writing the index. | Trainer `OPENAI_API_KEY`. A previous names-only check confirmed the variable on `train-lookup` in `us-east-2`. Which public key the proxy bills remains open. [Python submission][lookup-submit] · [Trainer request][lookup-build] · [Deployment check][static-plan] |
| `run` \* `lookup.semantic` | The legacy `lookup` wrangle also handles embedding-based DIY lookups. Lookup-DIY embeds query text with the same small model and 512 dimensions for stock indexes, then searches the saved vectors. Stock serving passes no endpoint override. The bespoke branch merges saved embedding settings into its request. Key lookup takes its own database path. | The serving process reads its own `OPENAI_API_KEY`. Verify its billed identity independently of the build. [Variant dispatch][lookup-dispatch] · [Stock request][lookup-query] · [Bespoke request][lookup-bespoke] · [Serving credential][lookup-key] |
| `edit` \* `classify` | The `train.classify` connector submits the training examples. The stock Classify trainer embeds training examples with `text-embedding-3-small`, 512 dimensions, and fits the classifier on those vectors. `OPENAI_PROXY` selects the embeddings endpoint. Source defaults to OpenAI directly. The October infrastructure inventory recorded the proxy override on `train-classify`. | Trainer `OPENAI_API_KEY`. [Train connector][classify-submit] · [Training recipe][classify-train] · [Endpoint configuration][classify-train-key] · [Infrastructure snapshot][proxy-infra] |
| `run` \* `classify` | WranglesPY sends the saved classifier’s `model_id` to `/wrangles/classify`. In the inspected stock serving implementation, OpenAI generates the input vectors and the saved Keras classifier predicts labels locally. Serving requests 512 dimensions and inherits the small model default from its pinned WranglesPY dependency. Routing also distinguishes default, v2 and bespoke targets. | The serving process has its own `OPENAI_API_KEY` and `OPENAI_PROXY` settings. Verify bindings per deployed target before attributing all classifiers to one credential. [Python request][classify-py] · [Stock prediction][classify-serve] · [Serve configuration][classify-serve-key] · [Dependency pin][classify-pin] · [Pinned model default][old-embeddings] · [Router][router] |
| `run` \* Map Headings | The XL and Web Map tools call JS `mapHeadings` → `POST /dev/map-headings` to suggest matches. The backend embeds the unique schema and candidate headings with `text-embedding-3-large`. It expects 3,072-dimensional vectors and ranks matches locally. | XL and Web send headings and the map ID to the backend. Its OpenAI SDK client uses the SDK’s default credentials. The deployed credential binding needs verification. [XL caller][map-xl] · [Web caller][map-web] · [JS route][map-js] · [Model and dimensions][map-dims] · [Embedding request][map-call] · [Matching][map-predict] |
| `edit` \* Map Headings | Save or clear a remembered mapping in the backend’s reference data. | Saving the mapping uses the submitted values. Generating suggestions is the step that calls OpenAI. [Save and clear][map-save] |

## Notes and Translation

| Action \* Operation (wrangle) | Request kind or route | What the caller requests | Credential and evidence |
| --- | --- | --- | --- |
| `summarize` \* Notes | `recipe_notes` | XL sends the recipe content and metadata to `POST /notes` for a description of the recipe and its required variables. | Shared Notes Writer credential. [XL request mapping][notes-kinds] |
| `summarize` \* Notes | `wrangle_notes` | XL sends the saved wrangle’s purpose, metadata and content to `POST /notes`. Core samples training data where applicable to generate a purpose-specific description. | Shared Notes Writer credential. [Core input handling][notes-input] |
| `summarize` \* Notes | `recipe_version_notes` | XL’s Notes dialog and Version Details send the reference and new content to `POST /notes` for a summary of recipe or function changes. | Shared Notes Writer credential. [XL request mapping][notes-kinds] |
| `run` \* `translate` | `/wrangles/translate` | WranglesPY sends the `deepl / translate` choice with the per-request language kwargs. Wrangles-Translate validates the codes and selects the Free or Pro host for `POST /v2/translate`. | Core resolves `DEEPL_API_KEY` for the signed-in user and organization. Only a successful lookup without that mapping selects the shared `DEEPL_AUTH_KEY` supplied by ECS. A failed lookup stops the request. The mixed-owner binding has no fixed `key_id`. [Python call][translate-py] · [Service contract][translate-contract] · [Owner lookup order][translate-owners] · [Precedence][translate-precedence] · [Backend lookup][translate-key] · [Fallback variable][translate-fallback] · [ECS task][translate-ecs] · [DeepL request][translate-wire] |

**Shared Notes Writer.** The three `kind` values select the content to summarize. API-Core invokes the saved Notes Writer recipe through Lambda-Recipes as the Service User. The reference recipe delegates inference to `run` \* `extract.ai` using OpenAI Responses, `gpt-6-luna` and reasoning `none`. The ExAPI Registry now selects `gpt-6.2-sol` at `low` for Notes. [#1206][caller-plan] tracks updating the saved writer. Lambda resolves the recipe’s `NOTES_OPENAI_API_KEY`. The selected private recipe version controls the effective settings. `POST /notes` returns the generated text. Saving it to recipe, wrangle or version metadata is a separate `edit` by the caller. Web’s older Notes path appears under [Backend Retirements](#backend-retirements). [Notes request contract][notes-contract] · [Recipe and credential contract][notes-binding] · [Reference recipe][notes-recipe]

**Rotating a shared DeepL key.** Stage the replacement in AWS Secrets Manager and verify the fallback with an identity funded by WrangleWorks. Match the retiring key’s masked identity against user and organization mappings, including the hosted test account. Retire company-owned overrides that shadow the verified fallback and preserve independently owned customer keys. Verify a nonempty translation on each affected path, confirm usage on the replacement key and check for remaining use of the old key before deactivation. The adapter surfaces provider failures and rejects blank translations for nonblank input. [Portal metadata][translate-portal] · [Provider error handling][translate-wire] · [Test workloads](#github-actions-test-operations) · [DeepL per-key usage][translate-usage]

## Other Provider Calls Found in the Review

| Action \* Operation (wrangle) | Provider request | Credential and evidence |
| --- | --- | --- |
| `run` \* `create.embeddings` | The recipe wrangle calls `wrangles.openai.embeddings`. OpenAI `/v1/embeddings` defaults to `text-embedding-3-small`. Jina has its own `/v1/embeddings` payload and task settings. Jina needs an explicit model unless a replacement configuration provides a default. The recipe can specify a compatible endpoint. | Required `api_key` argument for the selected provider. The API call supplies the requested dimensions and task where supported. [Recipe arguments][embeddings-api] · [Provider request][embeddings-wire] · [Jina configuration][jina] |
| `run` \* `generate.ai` | OpenAI Responses with `gpt-6.1-terra` by default. Optional `web_search` performs a separate HTTP GET against DuckDuckGo's HTML search before generation. | Supplied `api_key` for Responses. The DuckDuckGo request supplies no API credential. [Generation policy][generate] · [Search request][ddg] · [Call site][ddg-use] |
| `run` \* `huggingface` | HTTP POST to the Hugging Face inference router for the provider model named in the recipe. | Required `api_token` forwarded as Bearer. [Inference request][hf] |
| `run` \* `ai.agent` | Run inline instructions and optional local skills through the headless Copilot SDK with OpenAI Responses. The local default is `gpt-5-mini`. | A supplied `api_key` or `OPENAI_API_KEY`. [Recipe functions][local-agent-ops] · [Inference transport][local-agent] · [Credential resolution][local-agent-key] |
| `run` \* `ai.skill` | Apply a selected skill through the same local agent runtime and OpenAI Responses. The local default is `gpt-5-mini`. | A supplied `api_key` or `OPENAI_API_KEY`. [Skill function][local-agent-ops] · [Credential resolution][local-agent-key] |
| `run` \* Rai | For the hosted Recipe Writer, WranglesAgent retrieves the saved Rai configuration, creates a provider Conversation and streams OpenAI Responses. These are three provider operations behind the hosted chat experience. The saved configuration supplies the model. | WranglesAgent’s `OPENAI_API_KEY`. The Rai configuration ID identifies an agent configuration. [Configuration read][rai-config] · [Conversation creation][rai-session] · [Inference][rai-run] · [WranglesAgent credential][rai-key] |

## GitHub Actions Test Operations

Each GitHub Actions test job is a workload. Its tests use the same action and operation names as the corresponding product features. A test can call the provider with a job credential, invoke a backend that supplies its own credential, or mock the request. Attribution to an individual job requires both run and billing evidence.

**WranglesPY.** The CI `pytest` matrix runs on Windows and Ubuntu with Python 3.13 and 3.14 for `main`. [Selected live tests](ci-performance.md) run once per PR and on every push combination. The separate Ubuntu job regenerates the packaged ExAPI Catalog offline. On qualifying pushes, `test-container` runs installed-image smoke checks and uses Wrangles credentials only for its saved recipe. The CI `pytest` job and tagged-release `pytest`, `pytest-macos` and `test-container` jobs receive `OPENAI_API_KEY` from GitHub Actions secrets. [PR and push workflow](../.github/workflows/ci.yml) · [Tagged-release workflow](../.github/workflows/publish-tagged.yml)

**WranglesXL.** PR CI and the DEV build run Jest. The extraction editor, run wrangle, recipe editor and Notes tests listed below exercise UI and request contracts with test doubles. The XL test steps require no external model key. The production workflow promotes an existing image. The DEV save → reopen → run check exercises the deployed services separately. [PR workflow][xl-ci-jest] · [DEV Jest results](https://github.com/wrangleworks/WranglesXL/actions/runs/46909218600/job/143559756088) · [DEV build][xl-dev-jest] · [Production promotion](https://github.com/wrangleworks/WranglesXL/blob/3aeaf71b2cef2cdb55239513972e135e2dea7246/.github/workflows/deploy-prod.yml#L3-L8) · [XL acceptance criteria][xl-catalog-adoption]

| Action \* Operation (wrangle) | GitHub test workload | Provider use, credential and evidence |
| --- | --- | --- |
| `run` \* `extract.ai` | WranglesPY live suites | Inline tests that omit the model use the PY action default, `gpt-6-luna`. Saved-schema integration tests using the `test` role substitute `gpt-6.1-terra` on a local copy of the saved definition. Both use OpenAI Responses. Chat Completions retirement and the adapter for explicitly re-enabled deployments have offline coverage. [Extraction tests][test-extract] · [Saved-model fixture][test-role] · [Adapter tests](../tests/test_openai_extract_ai.py) |
| `run` \* `extract.ai` and `run` \* `create.embeddings` | WranglesPY caller contract tests | Set the origin to PY or XL, load the packaged or a replacement ExAPI Registry and compare the generated choices with captured provider payloads. These tests exercise the Python runtime with XL policy. [Catalog choices](../tests/test_api_catalog.py) · [Extraction requests](../tests/test_openai_extract_ai.py) · [Embedding requests](../tests/test_ai_caller_config.py) |
| `edit` \* `extract.ai` | WranglesXL editor tests | The current tests assert a hard-coded Luna/Sol list, `none` and `low`, and saved-model handling. Catalog adoption replaces those list assertions with an XL `edit` fixture, including Terra migration, inheritance and unavailable choices. [Schema tests][xl-schema-tests] · [Editor tests][xl-editor-tests] |
| `run` \* `extract.ai` | WranglesXL run wrangle and recipe editor tests | The standalone test captures `executeRecipe` and checks the saved `model_id` in the generated recipe. The recipe editor tests mock that same SDK call. For Catalog adoption, verify that both carry the XL origin and preserve omitted settings. [Standalone request][xl-run-tests] · [Recipe editor request][xl-recipe-tests] |
| `summarize` \* Notes | WranglesXL Notes tests | The dialog mocks `generateNotes`. Route tests use a mocked HTTP client to check the environment-specific `/notes` request. The backend owns the writer’s provider call. [Generation][xl-notes-tests] · [Routing][xl-notes-route-tests] |
| `run` \* `generate.ai` | WranglesPY live suites | Generation calls OpenAI Responses with the job’s `OPENAI_API_KEY`. Tests that omit the model use the configured `gpt-6.1-terra` default. [Generation][test-generate] |
| `run` \* `create.embeddings` | WranglesPY OpenAI embeddings tests | Calls OpenAI embeddings with the job’s `OPENAI_API_KEY`. [Embeddings][test-openai-emb] |
| `run` \* `search.find_links` | WranglesPY classic search tests | Calls SerpAPI with the job’s `SERPAPI_API_KEY`. [Classic search][test-classic] |
| `run` \* `search.retrieve_link_content` | WranglesPY URL retrieval tests | Calls Gemini URL Context with the job’s `GEMINI_API_KEY`. [URL retrieval][test-gemini] |
| `run` \* `search.ai_mode` | WranglesPY pilot contract tests | Checks the SerpAPI request with a synthetic credential and blocks network calls. [Pilot test transport][test-pilot] |
| `run` \* `ai.decisions` (alias: `ai.answers`) | WranglesPY pilot contract tests | Checks decision requests with synthetic credentials and blocks network calls. [Pilot test transport][test-pilot] |
| `run` \* `create.embeddings` | WranglesPY Jina embeddings tests | Calls Jina when `JINAAI_API_KEY` is present and mocks HTTP otherwise. Only the tagged-release `pytest` matrix explicitly supplies the key. [Conditional Jina test][test-jina] · [Release environment][tag-matrix] |
| `edit` \* `classify` | WranglesPY hosted Classify training tests | Training under the test account can use the trainer’s embedding credential. [Train Classify][test-classify-build] |
| `run` \* `classify` | WranglesPY hosted Classify prediction tests | Predicting with a saved model can use the serving backend’s embedding credential. [Saved Classify][test-classify] |
| `edit` \* `lookup.semantic` | WranglesPY hosted lookup training tests | Building an index under the test account can use the lookup trainer’s embedding credential. [Train semantic lookup][test-py-lookup-build] |
| `run` \* `lookup.semantic` | WranglesPY hosted lookup query tests | Querying a saved semantic index can use the serving backend’s embedding credential. [Query semantic lookup][test-lookup] |
| `run` \* `translate` | WranglesPY hosted translation tests | The test account calls the hosted endpoint. The service uses its resolved account or organization key, or the shared AWS key after a successful lookup without a mapping. [Translation][test-translate] · [Credential resolution](#notes-and-translation) |
| `edit` \* `lookup.semantic` | Lookup-DIY training tests | Main and tagged training jobs supply `OPENAI_API_KEY` and run vector-upload tests against the trainer. [Training job][test-lookup-wf] · [Tagged training][test-lookup-tag] · [Vector test][test-lookup-build] |
| `run` \* `translate` | Wrangles-Translate CI and deployment tests | The suite calls DeepL with the shared AWS key and reports mock fallback when the provider or credential is unavailable. Separate tests exercise errors and invalid responses. [CI credential][deepl-ci] · [Deployment tests][deepl-deploy] · [Live service fixture][deepl-tests] |
| `run` \* `extract.ai` | Standalone Extract-AI build and tagged tests | The Lambda handler runs with a test user’s token and an internal backend credential. Saved-model integration cases resolve `OPENAI_API_KEY` through Core and can call OpenAI independently of Web user traffic. [Main job][old-ci] · [Tagged job][old-ci-tag] · [Handler integration tests][old-tests] · [Key resolution][old-key] |
| `run` \* `huggingface` | WranglesPY Hugging Face tests | The workflows expose `HUGGINGFACE_TOKEN`. The inspected tests mock the HTTP request. [Hugging Face test][test-hf] |
| `summarize` \* Notes | API-Core Notes tests | Core mocks the Notes Writer runner when testing `/notes`. [Notes mocks][notes-tests] |

The inspected Lookup-DIY serving jobs list a key but select only CORS preflight tests. The Map Headings and Classify serving jobs build images. These jobs alone establish no inference call. [Lookup serving job][test-lookup-serve] · [CORS test][test-lookup-cors] · [Map build][map-ci] · [Classify build][classify-ci]

[WranglesPY #1301][test-credential] tracks OIDC delivery of a designated test credential for the five WranglesPY jobs. [#1016][test-billing] tracks verifying that test spend can be distinguished from production in the cost report. Neither issue establishes the billed identity for backend-triggered CI calls.

## Backend Retirements

| Deployed component | Recorded intent | What still matters |
| --- | --- | --- |
| Dedicated OpenAI embeddings proxy (`openai.wrangle.works`) | **Open.** Classify #13 explicitly calls for redirecting classifier training so the proxy can be deleted. The infrastructure runbook records an alternative of moving the proxy to ECS and asks operators to identify all applications and backends that contact the proxy before removing the old route. | Lookup-DIY still names the proxy in its training recipe. Classify training and serving accept an endpoint override. The dated infrastructure snapshot confirms the trainer's override. Current traffic, the serving target and the upstream billed key still need reconciliation. [Classify #13][proxy-issue] · [Proxy runbook][proxy-plan] · [Lookup caller][lookup-build] |
| Standalone Wrangles-Extract-AI | **Open.** Extract-AI #14 tracks retirement and archival. Its README identifies Web via WranglesJS as the last application using the Lambda. Current XL uses the recipe runner for standalone saved extraction and Core for Notes. | Web’s version-notes and wrangle-list components still use WranglesJS to call the legacy Lambda directly. Wrangles-Routing also retains saved-model dispatch for the AI extraction variants. The repository’s CI invokes the Lambda handler in the test process. Traffic evidence is still needed to identify which applications reach the deployed Lambda. [Retirement issue][extract-retirement] · [Service README][old-readme] · [Web version notes][web-version] · [Web wrangle notes][web-notes] · [WranglesJS call][old-js] · [Routing table][router] · [Web migration][web-issue] · [SDK cleanup][js-issue] |

## Coverage and Remaining Evidence

- **Gateway embeddings route.** The source inventory identifies `POST /wrangles/create/embeddings` as a separate Lambda, `routeCreateEmbeddings`. Its downstream target and credential are unverified. The separate Embeddings backend runs its own MRO-BERT model and returns an OpenAI-shaped result. A matching response format alone cannot identify the Lambda's backend. [Gateway route][gateway-embeddings] · [MRO-BERT handler][mro]
- **Neighboring operations.** Map table detection loads a local TensorFlow model. Extract Attributes uses Quantulum3, and Extract Properties describes a tokenizer and index. The ExAPI Registry’s Anthropic provider entry has no model or operation. The sources establish no external inference charge for those paths. [Table detector][map-table] · [Extract Attributes][attributes] · [Extract Properties][properties] · [Anthropic entry][anthropic]
- **Broader organization usage.** Product Research has a separate SerpAPI client and the PDF project passes document text from Google Document AI to OpenAI Chat Completions. Their source establishes provider use independently of the stock Wrangles operations above. Customer-specific classifiers, arbitrary recipe HTTP/connectors and provider billing collectors have their own destinations and credentials. Their traffic cannot be assigned to a stock operation from the provider name alone. [Product Research search][research-search] · [PDF extraction][pdf] · [Billing collector][costs]
- **For the joint review.** Confirm deployment-specific public key IDs for lookup training and serving, Classify training and serving, heading suggestions, Notes, Rai and live CI, including the DeepL test fallback. Check which billed IDs are shared and whether CI-triggered backend calls can be distinguished. Record the environment and evidence for each confirmed ID. The inventory and the two backend retirement issues establish source paths and intent. A matching cost record can confirm the billed ID even when multiple operations use the same model.

[py-config]: ../external_api_config/external_api_registry.yml
[extract-model-fields]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/extract.py#L198-L205
[extract-save]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/connectors/train.py#L180-L196
[public-choice]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/api_config/resolver.py#L45-L59
[catalog-export]: ../wrangles/api_config/catalog.py
[run-resolution]: ../wrangles/api_config/resolver.py
[run-search]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/search/__init__.py#L52-L70
[gemini-model-arg]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/wrangles/search/__init__.py#L119-L136
[py-callers]: ../external_api_config/external_api_catalog.json
[caller-plan]: https://github.com/wrangleworks/WranglesPY/issues/1206
[caller-schema]: ../wrangles/api_config/structure.py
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
[notes-contract]: https://github.com/wrangleworks/API-Core/blob/aa9ef4dded740cc30c4c4bfb4c7b6ef6ee543460/docs/notes-api.md#L1-L20
[notes-input]: https://github.com/wrangleworks/API-Core/blob/aa9ef4dded740cc30c4c4bfb4c7b6ef6ee543460/src/routes/notes.py#L90-L122
[notes-binding]: https://github.com/wrangleworks/API-Core/blob/aa9ef4dded740cc30c4c4bfb4c7b6ef6ee543460/docs/notes-api.md#L207-L233
[notes-recipe]: https://github.com/wrangleworks/API-Core/blob/aa9ef4dded740cc30c4c4bfb4c7b6ef6ee543460/tests/fixtures/notes_writer/recipe.yaml#L1-L22
[translate-py]: ../wrangles/translate.py
[translate-contract]: https://github.com/wrangleworks/Wrangles-Translate/pull/20
[translate-key]: https://github.com/wrangleworks/Wrangles-Translate/blob/42ba69a04fb9651a852e662e7162a7ce1786234d/src/app.py#L50-L85
[translate-fallback]: https://github.com/wrangleworks/Wrangles-Translate/blob/42ba69a04fb9651a852e662e7162a7ce1786234d/src/config.py#L4-L6
[translate-owners]: https://github.com/wrangleworks/API-Core/blob/aa9ef4dded740cc30c4c4bfb4c7b6ef6ee543460/src/routes/user.py#L359-L365
[translate-precedence]: https://github.com/wrangleworks/API-Core/blob/aa9ef4dded740cc30c4c4bfb4c7b6ef6ee543460/src/db/wrangles.py#L1509-L1524
[translate-ecs]: https://github.com/wrangleworks/Wrangles-Translate/blob/42ba69a04fb9651a852e662e7162a7ce1786234d/deploy/prod/main.tf#L195-L199
[translate-portal]: https://github.com/wrangleworks/API-Core/blob/aa9ef4dded740cc30c4c4bfb4c7b6ef6ee543460/src/routes/user.py#L229-L240
[translate-wire]: https://github.com/wrangleworks/Wrangles-Translate/blob/42ba69a04fb9651a852e662e7162a7ce1786234d/src/deepl.py#L69-L98
[translate-usage]: https://developers.deepl.com/docs/admin/quickstart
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
[tag-matrix]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/.github/workflows/publish-tagged.yml#L114-L125
[test-extract]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/tests/recipes/wrangles/test_extract.py#L3668-L3685
[test-py-lookup-build]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/tests/connectors/test_train.py#L1161-L1188
[test-generate]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/tests/recipes/wrangles/test_generate.py#L7-L38
[test-openai-emb]: https://github.com/wrangleworks/WranglesPY/blob/729ccadae299b564793ec986ca72ec92b4fcd25e/tests/test_wrangles.py#L324-L344
[test-role]: ../tests/conftest.py
[xl-catalog-adoption]: https://github.com/wrangleworks/WranglesXL/issues/1259
[xl-ci-jest]: https://github.com/wrangleworks/WranglesXL/blob/3aeaf71b2cef2cdb55239513972e135e2dea7246/.github/workflows/ci.yml#L65-L76
[xl-dev-jest]: https://github.com/wrangleworks/WranglesXL/blob/3aeaf71b2cef2cdb55239513972e135e2dea7246/.github/workflows/deploy-dev.yml#L96-L108
[xl-schema-tests]: https://github.com/wrangleworks/WranglesXL/blob/3aeaf71b2cef2cdb55239513972e135e2dea7246/src/tests/extractAISchema.test.ts#L140-L147
[xl-editor-tests]: https://github.com/wrangleworks/WranglesXL/blob/3aeaf71b2cef2cdb55239513972e135e2dea7246/src/tests/extractAISettingsPanel.test.tsx#L41-L125
[xl-run-tests]: https://github.com/wrangleworks/WranglesXL/blob/3aeaf71b2cef2cdb55239513972e135e2dea7246/src/tests/standaloneExtractAI.test.ts#L47-L93
[xl-recipe-tests]: https://github.com/wrangleworks/WranglesXL/blob/3aeaf71b2cef2cdb55239513972e135e2dea7246/src/tests/runRecipeMetadata.test.tsx#L12-L30
[xl-notes-tests]: https://github.com/wrangleworks/WranglesXL/blob/3aeaf71b2cef2cdb55239513972e135e2dea7246/src/tests/notesGeneration.test.tsx#L150-L161
[xl-notes-route-tests]: https://github.com/wrangleworks/WranglesXL/blob/3aeaf71b2cef2cdb55239513972e135e2dea7246/src/tests/notesRouting.test.ts#L4-L30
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
[deepl-ci]: https://github.com/wrangleworks/Wrangles-Translate/blob/42ba69a04fb9651a852e662e7162a7ce1786234d/.github/actions/test/action.yml
[deepl-deploy]: https://github.com/wrangleworks/Wrangles-Translate/blob/42ba69a04fb9651a852e662e7162a7ce1786234d/.github/workflows/deploy-prod.yml
[deepl-tests]: https://github.com/wrangleworks/Wrangles-Translate/blob/42ba69a04fb9651a852e662e7162a7ce1786234d/src/tests/conftest.py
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
