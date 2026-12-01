# External API Registry and External API Catalog

WranglesPY reads the **External API Registry** (ExAPI Registry) to select a provider and apply defaults. The provider API client sends the request. Editors can read the **External API Catalog** (ExAPI Catalog) to display the public choices before a run or while someone edits a definition. [AI configuration guide](ai_configuration.md) · [Delivery plan](https://github.com/wrangleworks/WranglesPY/issues/1206)

## File Locations

Both files are tracked in the top-level [external_api_config/ directory](../external_api_config/) and ship together in the Python distribution.

| File | How to use it |
| --- | --- |
| [external_api_registry.yml](../external_api_config/external_api_registry.yml) | Edit the packaged ExAPI Registry here. Set `WRANGLES_AI_CONFIG` to the path of a complete YAML replacement for a deployment. |
| [external_api_catalog.json](../external_api_config/external_api_catalog.json) | Open the generated ExAPI Catalog to see the public choices and defaults for each caller. The JSON records the package version and the SHA-256 revision of the source YAML. |

After changing the ExAPI Registry, compiler or package version, regenerate the ExAPI Catalog from the repository root with this checkout installed in your Python environment. Commit the generated change with its source change. CI regenerates the JSON and compares it byte for byte with the tracked file.

```shell
python -m schema.generate_api_catalog --packaged --output external_api_config/external_api_catalog.json
```

For a deployment with its own ExAPI Registry, export a separate immutable copy using the installed command. The command prints the path it wrote.

```shell
wrangles-api-catalog --config team.yml --output-dir .data/catalogs
```

Each immutable export uses the filename `external_api_catalog.json` in a subdirectory named `v<schema>-<package>-<source>-<revision>`. Omit the source flag to use the runtime’s active ExAPI Registry, or omit the output option to print JSON. In Python, `wrangles.api_config.export_catalog(snapshot)` returns the same content. The YAML `version` and JSON fields `schema_version` and `configuration.version` advance together. DEV and PROD publication is tracked in the [delivery plan](https://github.com/wrangleworks/WranglesPY/issues/1206).

## Caller Selections

The packaged ExAPI Registry uses `wranglespy` for the `PY` caller. In v4 of the ExAPI Registry and ExAPI Catalog, read the default at `callers.wranglespy.operations.<operation>.actions.run.default_selection`. The operation’s `compatible_apis` lists implemented interfaces. A model declares its direct APIs or its route through an intermediary.

| Action \* Operation (wrangle) | Default selection | Request |
| --- | --- | --- |
| `run` \* `ai.decisions` (alias: `ai.answers`) | `typesafe / systemone / jev-1.13.0` | POST to TypeSafe System One with the model, state and questions. An explicit `provider: microsoft` follows the model's `routed_via` to OpenRouter Decisions and sends `model: microsoft/microsoft-decision-1` with the OpenRouter key. Wrangles applies `decimals` to the returned values. |
| `run` \* `search.ai_mode` | `serpapi / google_ai_mode` | GET the configured search endpoint with the API's `engine=google_ai_mode`, the operation's `output=md` and the input query. The separate `serpapi / google` API identifies classic search. AI Mode has no model selection. |
| `run` \* `translate` | `deepl / translate` | POST through `/wrangles/translate` with the selected provider and API. `target_language` is a required request kwarg and `source_language` is optional. Both are strings. Wrangles-Translate validates language codes and calls DeepL. [Service contract](https://github.com/wrangleworks/Wrangles-Translate/pull/20) |
| `run` \* `extract.ai` | `openai / responses / gpt-6-luna` | A Python IDE and a recipe use the same model and reasoning precedence. The ExAPI Catalog lists Responses and Chat Completions choices separately. |
| `edit` \* `extract.ai` | `openai / responses / gpt-6-luna` | The XL editor can read model choices, lifecycle and tuning for a saved definition. Saving the definition makes no inference request. |
| `run` \* `create.embeddings` | `openai / embeddings / text-embedding-3-small` | The `embeddings` operation lists OpenAI small and large, plus Jina with its task options. A saved semantic index retains its original vector contract. |

Copy the packaged YAML to create a complete v4 replacement and set `WRANGLES_AI_CONFIG` to its path. Each choice combines defaults from its API, model and model-specific protocol, operation/action, and caller/action in that order. Explicit call values apply last, including `false` and `0`. Nested mappings merge by key and lists replace their predecessors. A missing caller/action is unavailable. The loader accepts only schema v4. Migrate a service’s replacement file before deploying a package with a new schema.

Inspect the settings that a run would use before sending a provider request.

```python
from wrangles.api_config import load_snapshot, resolve

snapshot = load_snapshot()
decision = resolve("ai.decisions", provider="microsoft", snapshot=snapshot)
print(decision.choice.request_model, decision.provenance["request_model"])
```

For `extract.ai`, the call's explicit model wins over a saved model, followed by the caller's configured selection. Reasoning follows the same order. For example, omitting `model` runs a saved Sol definition with Sol. Passing `model="gpt-6-luna"` uses Luna's tuning for that call. A saved effort of `low` applies in either case until the caller explicitly supplies another effort. The saved definition keeps its original settings.

The packaged ExAPI Catalog has `wranglespy` run selections and `wranglesxl` run and edit selections for extraction. A trusted Python host can wrap a run in `with wrangles.api_config.caller_context("wranglesxl"):`. Batch and concurrent wrangles and the concurrent and matrix connectors carry that caller into both thread and process workers. The XL client, Core and Lambda still need to pass the origin across their service boundaries before XL can use this path. See [XL editor adoption](https://github.com/wrangleworks/WranglesXL/issues/1259).

Each action in the ExAPI Catalog lists its default selection and eligible choices with their own resolved public defaults. A routed choice names the intermediary and API. The transport endpoint, provider credentials and wire model stay with the adapter.

For SerpAPI, `public_parameters` opts declared fields into the exported schema. `public_definitions` opts local `$defs` into offline inlining. Wrangles validates the effective parameters against all applicable Draft 2020-12 schemas. Schema defaults are annotations. Private annotations and unrestricted kwargs stay out of the ExAPI Catalog. Permitted extra kwargs remain usable in Python and recipes. [Generator entry point](../schema/generate_api_catalog.py) · [Request and ExAPI Catalog tests](../tests/test_api_catalog.py)

### Credential Provisioning Policy

Choose the store according to who owns and rotates the provider key. The same wrangle can run in a customer recipe, a WrangleWorks service or a test job.

| Provider key owner | Provisioning policy |
| --- | --- |
| Customer | Use **Wrangles Secrets** for customer-managed credentials, usually for a custom wrangle or recipe. The Account Portal manages closed Secrets stored encrypted in PostgreSQL. The runtime resolves the applicable user, organization or saved-model mapping. [Portal contract][portal-secrets] · [PostgreSQL storage][postgres-secrets] |
| WrangleWorks | **AWS Secrets Manager** is the preferred store for services and their automated test workloads. The owning deployment supplies the key to the client, for example through an environment variable. A shared company key used by a service-owned recipe, such as Notes Writer, follows this policy too. |
| Existing GitHub Actions secrets | **Deprecated for provider keys.** Migrate existing copies in the owning repository. For a job that calls a provider directly, use GitHub OIDC and an AWS role scoped to the designated test secret. A job calling a hosted service uses that service’s credential resolution. [WranglesPY test migration][test-key-migration] |

In the v4 ExAPI Registry, `credential_sources` accepts `customer: wrangles_secrets` and `service: aws_secrets_manager`. An action declares the applicable owners on each `compatible_apis` binding, including the intermediary for a routed model. An operation still using `provider` and `protocol` declares them alongside those fields. Each owner describes a distinct use of the binding. The order has no effect on runtime lookup.

The field records policy. The inventory records the observed deployment and any migration still needed. Direct Python callers can continue supplying keys through the existing arguments or environment. Each binding declares its credential owners. The public ExAPI Catalog exposes only a verified `key_id` for a fixed binding. Secret values, masks, store paths and deployment references belong outside both files. [Provisioning review](api_operation_inventory.md#credential-provisioning-review)

[portal-secrets]: https://github.com/wrangleworks/API-Core/blob/aa9ef4dded740cc30c4c4bfb4c7b6ef6ee543460/src/routes/user.py#L229-L242
[postgres-secrets]: https://github.com/wrangleworks/API-Core/blob/aa9ef4dded740cc30c4c4bfb4c7b6ef6ee543460/src/db/wrangles.py#L1557-L1608
[test-key-migration]: https://github.com/wrangleworks/WranglesPY/issues/1301

### Backend Actions and Fixed Key IDs

The ExAPI Registry declares `edit` for `lookup.semantic` and `summarize` for Notes (operation ID `notes`). The packaged PY ExAPI Catalog lists five `run` operations. The backend bindings restrict their `models` list to the choices each service implements. An environment can add a caller selection to export a backend action. Lookup-DIY continues to build the index, and API-Core continues to invoke the Notes Writer.

For example, the following entries belong in a complete v4 replacement for an environment that has verified its lookup trainer’s public OpenAI key ID. The example ID is synthetic.

```yaml
operations:
  lookup.semantic:
    actions:
      edit:
        compatible_apis:
          - provider: openai
            api: embeddings
            credential_sources: {service: aws_secrets_manager}
            key_id: key_example_dev
callers:
  wranglespy:
    operations:
      lookup.semantic:
        actions:
          edit:
            default_selection: {provider: openai, api: embeddings, model: text-embedding-3-small}
```

The ExAPI Catalog puts `"key_id": "key_example_dev"` on the matching entry in `edit.choices`. For a routed model, the binding follows the intermediary providing the API. `key_id` is read-only billing metadata. Before declaring it, the owning service verifies that the deployment consistently uses that key for the choice and that the provider bills its public ID. A binding that also accepts a customer key must omit it. [Operation inventory](api_operation_inventory.md#semantic-lookup-classify-and-map-headings)

## What the Configuration Owns

The [outbound API operation inventory](api_operation_inventory.md) traces product features and GitHub tests to their provider requests and credential sources.

| Owner | Responsibility |
| --- | --- |
| Provider and API | Identify an implemented interface and its parameter schema. A model is optional. When models exist, record lifecycle, capabilities and tuning for each eligible choice. |
| Caller, operation and action | Select the default provider/API/model and apply operation-specific defaults. The target selection lives at `callers.<caller>.operations.<operation>.actions.<action>.default_selection`. Each alternative resolves its own defaults. |
| Shared WranglesPY resolver | Apply caller selection, saved settings and explicit arguments. Preserve which settings were inherited. Validate the effective values before the adapter builds a request. |
| Adapter and runtime | Translate provider parameters, inject credentials and enforce endpoint behavior. Wrangles owns concurrency, retries, deadlines, caching and output presentation. |
| ExAPI Catalog compiler | Export a caller → operation → action view from the same validated snapshot and resolver. Include supported choices, lifecycle, filtered parameter schemas and resolved defaults. |

The executable Wrangles Registry owns operation identities and aliases. A product can use the operation binding to look up the corresponding API choices. System-Recipes owns provider cost facts and customer mappings. An OpenRouter model listing or an OpenAPI description can supply reviewed, versioned metadata. An entry becomes publicly selectable when its adapter and caller actually support it. Gateway routing and cost reconciliation are independent of local resolution. [Package ownership](https://github.com/wrangleworks/WranglesPY/issues/1284) · [Provider cost reporting](https://github.com/wrangleworks/System-Recipes/tree/main/recipes/provider_usage_costs)

## Resolution

1. Identify the caller (`XL`, `PY` or `Web`), operation and action. A recipe started in XL retains its XL origin through Lambda, workers, batches and nested calls. Carry origin in bounded run context outside editable variables, saved Settings and provider kwargs. Exclude correlation IDs from result-cache keys, and retain cache isolation for settings that change results. Authentication establishes the principal separately. [Caller values and ExAPI Registry IDs](api_operation_inventory.md#caller)
2. Select the applicable provider, API and optional model. For extraction, explicit call settings take precedence over saved settings, followed by the resolved configuration and then provider behavior for omitted settings. Resolve tuning against the **selected** choice. Preserve explicit `false` and `0`, and leave the saved definition intact.
3. Use `run` to apply a wrangle, `edit` to create or change a saved definition or its data, and `summarize` to generate Notes. For `lookup.semantic`, building the saved index is an `edit` and querying it is a `run`. The Notes Writer delegates inference to `run` \* `extract.ai` under the application’s resolved policy. Saving the returned Notes is an `edit`. An independent step in a nested recipe resolves its own operation with the original caller. [Action values and pilot keys](api_operation_inventory.md#service-and-action)
4. Apply defaults explicitly. Define API/model parameter constraints with JSON Schema Draft 2020-12 in YAML and validate with Python `jsonschema`. Schema `default` is an annotation. Applicable constraints all hold, including when an adapter accepts extra kwargs. Validate partial defaults separately from complete invocation inputs. Preserve the adapter's existing error or warning behavior unless the operation's migration explicitly changes it.

### Worked Cases

| Action \* Operation (wrangle) | Context | Expected behavior |
| --- | --- | --- |
| `run` \* `ai.decisions` (alias: `ai.answers`) | Python recipe with packaged defaults | Select TypeSafe Jev (`jev-1.13.0` at the reviewed baseline). Selecting `openrouter` uses its Microsoft Decision-1 choice through the decisions API. Both wrangle names use the same selection and result cache. Native probabilities and confidence remain part of the result contract. `decimals: 0` is applied to Wrangles output after validation. |
| `run` \* `search.ai_mode` | Same Python recipe | Select SerpAPI without synthesizing a model or exposing a model dropdown. The adapter fixes `engine=google_ai_mode` and `output=md`. Retain its option checks and handling of permitted extras. |
| `run` \* `extract.ai` | XL runs a saved extraction definition | If the call omits a model, honor the saved model before the XL default. If the call explicitly supplies a different model, honor that choice and resolve its applicable tuning. Resaving, clearing and inheriting settings require distinct editor behavior. Keep the current extraction default of reasoning effort `none`, including for unlisted models, and honor explicit overrides. |
| `run` \* `lookup.semantic` | Query against a saved semantic index | Reuse its persisted provider, API, model, dimensions and task contract. A change to the current embedding default is for new selections. Existing indexes with incomplete metadata need an explicit legacy policy. |
| `summarize` \* Notes | XL requests Notes for a recipe version | Send `kind: recipe_version_notes` to `POST /notes`. Core returns a summary of the changes for review. Saving it is a separate `edit`. [Notes request kinds and provider call](api_operation_inventory.md#notes-and-translation) |

The XL saved-extraction editor offers supported `none` and `low` reasoning choices. Deprecated saved choices remain visible and executable with a warning, and resaving in that editor requires a current model. A user-authored recipe retains the execution contract. OpenAI small embeddings remain the general default and large an alternative. Later, local `ai.agent` and `ai.skill` can use the ExAPI Registry to select an inference provider. Skills, tools and Copilot session configuration remain the Agent runtime's responsibility.

## Distribution and Compatibility

- Schema v4 is the sole accepted format. Use `wrangles.ai_config.load()` to inspect a copy of the active YAML. Upgrade the owning service and regenerate its ExAPI Catalog together when the format changes. [File locations and export commands](#file-locations)
- Place shared selection and public projection under `wrangles/api_config/` as proposed in #1284, retain a generator entry point under `schema/`, and keep transports in `wrangles/clients/`. A native OpenRouter decisions call, an OpenAI Responses call and a SerpAPI search each retain their own wire contract.
- Export packaged and complete replacement configurations independently. Record package version, schema version and configuration revision/source using public-safe identifiers. Filter values, descriptions, annotations, examples and references. Bundle allowed references so editors and other tools can read the ExAPI Catalog offline. Keep credentials, internal endpoints, prompts and unrestricted extra parameters out of public views.
- Publish an immutable artifact for the effective build/configuration pair. A DEV or PROD pointer should move only after the matching runtime deployment succeeds. A failed publish retains the prior artifact. An editor must check that its ExAPI Catalog matches the deployed revision before presenting choices. A delayed publish must recheck the deployed revision. Rollback restores the matching pair.
- A per-attempt timeout and one additional retry, where configured, must fit the hosting request's remaining deadline. Local and hosted budgets can differ. Preserve existing operation-specific settings while the caller matrix is being agreed.

## Migration Order and Open Decisions

Python now resolves saved and inline extraction and general embeddings through the same configuration used to generate their ExAPI Catalog choices. XL adoption requires origin propagation through JS, Core and Lambda, a deployment-matched ExAPI Catalog, and the editor's save → reopen → run check. The plan tracks editor save/clear behavior and environment publication. [Extraction work](https://github.com/wrangleworks/WranglesPY/issues/1296) · [XL editor](https://github.com/wrangleworks/WranglesXL/issues/1259) · [Delivery plan](https://github.com/wrangleworks/WranglesPY/issues/1206)
