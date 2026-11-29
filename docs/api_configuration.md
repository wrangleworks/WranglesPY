# External API Registry and External API Catalog

The **External API Registry** (YAML) supplies the choices and defaults WranglesPY resolves when it runs `ai.decisions` (alias: `ai.answers`), `search.ai_mode`, or `translate`. The provider API client sends the outbound request. The **External API Catalog** (JSON) is generated from the same Registry so an editor can display available choices before a run or while someone edits a definition. A direct Python run resolves its configuration from the Registry alone. [Packaged Registry](../wrangles/ai_defaults.yml) · [AI configuration guide](ai_configuration.md) · [Delivery plan](https://github.com/wrangleworks/WranglesPY/issues/1206)

## Using the Python Pilot

The packaged Registry uses `wranglespy` for the `PY` caller. In v4 of the Registry and Catalog, read the default at `callers.wranglespy.operations.<operation>.actions.run.default_selection`. The operation’s `compatible_apis` lists implemented interfaces. A model declares its direct APIs or its route through an intermediary.

| Action \* Operation (wrangle) | Default selection | Request |
| --- | --- | --- |
| `run` \* `ai.decisions` (alias: `ai.answers`) | `typesafe / systemone / jev-1.13.0` | POST to TypeSafe System One with the model, state and questions. An explicit `provider: microsoft` follows the model's `routed_via` to OpenRouter Decisions and sends `model: microsoft/microsoft-decision-1` with the OpenRouter key. Wrangles applies `decimals` to the returned values. |
| `run` \* `search.ai_mode` | `serpapi / google_ai_mode` | GET the configured search endpoint with the API's `engine=google_ai_mode`, the operation's `output=md` and the input query. The separate `serpapi / google` API identifies classic search. AI Mode has no model selection. |
| `run` \* `translate` | `deepl / translate` | POST through `/wrangles/translate` with the selected provider and API. `target_language` is a required request kwarg and `source_language` is optional. Both are strings. Wrangles-Translate validates language codes and calls DeepL. [Service contract](https://github.com/wrangleworks/Wrangles-Translate/pull/20) |

Copy the packaged YAML to create a complete v4 replacement and set `WRANGLES_AI_CONFIG` to its path. Each choice combines defaults from its API, model (if present), operation/action and caller/action in that order. Explicit call values apply last, including `false` and `0`. Nested mappings merge by key and lists replace their predecessors. A missing caller/action is unavailable. A v1 replacement uses the packaged pilot choices. A v2 replacement uses its own roles, endpoints and settings for both names. Omitting the v2 `ai.answers` operation key keeps decisions unavailable. Both older versions retain packaged AI Mode search. V1–v3 files predate translation configuration and inherit its packaged binding for the Python caller. For the two original pilot operations, a v3 replacement keeps its own `wrangle.execute` selections and omissions. The compiler emits these under `run` in the current Catalog. Python also accepts the earlier spelling when calling `resolve()` explicitly.

Inspect the settings that a run would use before sending a provider request.

```python
from wrangles.api_config import load_snapshot, resolve

snapshot = load_snapshot()
decision = resolve("ai.decisions", provider="microsoft", snapshot=snapshot)
print(decision.choice.request_model, decision.provenance["request_model"])
```

To generate the Catalog, use `export_catalog(snapshot)` from `wrangles.api_config` or run the commands below from an installed package. Omitting the source option selects the active configuration. Omitting `--output-dir` writes JSON to standard output.

```powershell
wrangles-api-catalog --packaged --output-dir .data/catalogs
wrangles-api-catalog --config team.yml --output-dir .data/catalogs
```

The Registry and Catalog share a schema version and advance together. The compiler writes that version to `schema_version` and the artifact filename, currently `api-catalog-v4-<package>-<source>-<revision>.json`. The `configuration.version` field records the source YAML version. For example, a v3 replacement produces a v4 Catalog with `configuration.version` set to `3`.

The artifact also identifies the Python package version, configuration source and SHA-256 revision of the YAML bytes. Packaged and replacement exports have distinct paths. Each action lists its default selection and eligible choices with their own resolved public defaults. The routed choice names the intermediary and API. The transport endpoint, provider credentials and wire model stay with the adapter.

For SerpAPI, `public_parameters` opts declared fields into the exported schema. `public_definitions` opts local `$defs` into offline inlining. Wrangles validates the effective parameters against all applicable Draft 2020-12 schemas. Schema defaults are annotations. Private annotations and unrestricted kwargs stay out of the Catalog. Permitted extra kwargs remain usable in Python and recipes. [Generator entry point](../schema/generate_api_catalog.py) · [Request and catalog tests](../tests/test_api_catalog.py)

### Credential Provisioning Policy

Choose the store according to who owns and rotates the provider key. The same wrangle can run in a customer recipe, a WrangleWorks service or a test job.

| Provider key owner | Provisioning policy |
| --- | --- |
| Customer | Use **Wrangles Secrets** for customer-managed credentials, usually for a custom wrangle or recipe. The Account Portal manages closed Secrets stored encrypted in PostgreSQL. The runtime resolves the applicable user, organization or saved-model mapping. [Portal contract][portal-secrets] · [PostgreSQL storage][postgres-secrets] |
| WrangleWorks | **AWS Secrets Manager** is the preferred store for services and their automated test workloads. The owning deployment supplies the key to the client, for example through an environment variable. A shared company key used by a service-owned recipe, such as Notes Writer, follows this policy too. |
| Existing GitHub Actions secrets | **Deprecated for provider keys.** Migrate existing copies in the owning repository. For a job that calls a provider directly, use GitHub OIDC and an AWS role scoped to the designated test secret. A job calling a hosted service uses that service’s credential resolution. [WranglesPY test migration][test-key-migration] |

In the v4 Registry, `credential_sources` accepts `customer: wrangles_secrets` and `service: aws_secrets_manager`. An action declares the applicable owners on each `compatible_apis` binding, including the intermediary for a routed model. An operation still using `provider` and `protocol` declares them alongside those fields. Each owner describes a distinct use of the binding. The order has no effect on runtime lookup.

The field records policy. The inventory records the observed deployment and any migration still needed. Direct Python callers can continue supplying keys through the existing arguments or environment. Earlier v4 replacement files can omit `credential_sources`. The public Catalog exposes only a verified `key_id` for a fixed binding. Secret values, masks, store paths and deployment references belong outside both files. [Provisioning review](api_operation_inventory.md#credential-provisioning-review)

[portal-secrets]: https://github.com/wrangleworks/API-Core/blob/aa9ef4dded740cc30c4c4bfb4c7b6ef6ee543460/src/routes/user.py#L229-L242
[postgres-secrets]: https://github.com/wrangleworks/API-Core/blob/aa9ef4dded740cc30c4c4bfb4c7b6ef6ee543460/src/db/wrangles.py#L1557-L1608
[test-key-migration]: https://github.com/wrangleworks/WranglesPY/issues/1301

### Backend Actions and Fixed Key IDs

The Registry declares `edit` for `lookup.semantic` and `summarize` for Notes (operation ID `notes`). The packaged Python Catalog lists the three `run` operations above. An environment can add a caller selection to export a backend action. Lookup-DIY continues to build the index, and API-Core continues to invoke the Notes Writer.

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

The Catalog puts `"key_id": "key_example_dev"` on the matching entry in `edit.choices`. For a routed model, the binding follows the intermediary providing the API. `key_id` is read-only billing metadata. Before declaring it, the owning service verifies that the deployment consistently uses that key for the choice and that the provider bills its public ID. A binding that also accepts a customer key must omit it. [Operation inventory](api_operation_inventory.md#semantic-lookup-classify-and-map-headings)

## What the Configuration Owns

The [outbound API operation inventory](api_operation_inventory.md) traces product features and GitHub tests to their provider requests and credential sources.

| Owner | Responsibility |
| --- | --- |
| Provider and API | Identify an implemented interface and its parameter schema. A model is optional. When models exist, record lifecycle, capabilities and tuning for each eligible choice. |
| Caller, operation and action | Select the default provider/API/model and apply operation-specific defaults. The target selection lives at `callers.<caller>.operations.<operation>.actions.<action>.default_selection`. Each alternative resolves its own defaults. |
| Shared WranglesPY resolver | Apply caller selection, saved settings and explicit arguments. Preserve which settings were inherited. Validate the effective values before the adapter builds a request. |
| Adapter and runtime | Translate provider parameters, inject credentials and enforce endpoint behavior. Wrangles owns concurrency, retries, deadlines, caching and output presentation. |
| Public catalog generator | Export a caller → operation → action view from the same validated snapshot and resolver. Include supported choices, lifecycle, filtered parameter schemas and resolved defaults. |

The executable Wrangles Registry owns operation identities and aliases. A product can use the operation binding to look up the corresponding API choices. System-Recipes owns provider cost facts and customer mappings. An OpenRouter model listing or an OpenAPI description can supply reviewed, versioned metadata. An entry becomes publicly selectable when its adapter and caller actually support it. Gateway routing and cost reconciliation are independent of local resolution. [Package ownership](https://github.com/wrangleworks/WranglesPY/issues/1284) · [Provider cost reporting](https://github.com/wrangleworks/System-Recipes/tree/main/recipes/provider_usage_costs)

## Resolution

1. Identify the caller (`XL`, `PY` or `Web`), operation and action. A recipe started in XL retains its XL origin through Lambda, workers, batches and nested calls. Carry origin in bounded run context outside editable variables, saved Settings and provider kwargs. Exclude correlation IDs from result-cache keys, and retain cache isolation for settings that change results. Authentication establishes the principal separately. [Caller values and Registry IDs](api_operation_inventory.md#caller)
2. Select the applicable provider, API and optional model. For extraction, explicit call settings take precedence over saved settings, followed by the resolved configuration and then provider behavior for omitted settings. Resolve tuning against the **selected** choice. Preserve explicit `false` and `0`, and leave the saved definition intact.
3. Use `run` to apply a wrangle, `edit` to create or change a saved definition or its data, and `summarize` to generate Notes. For `lookup.semantic`, building the saved index is an `edit` and querying it is a `run`. The Notes Writer delegates inference to `run` \* `extract.ai` under the application’s resolved policy. Saving the returned Notes is an `edit`. An independent step in a nested recipe resolves its own operation with the original caller. [Action values and pilot keys](api_operation_inventory.md#service-and-action)
4. Apply defaults explicitly. Define API/model parameter constraints with JSON Schema Draft 2020-12 in YAML and validate with Python `jsonschema`. Schema `default` is an annotation. Applicable constraints all hold, including when an adapter accepts extra kwargs. Validate partial defaults separately from complete invocation inputs. Preserve the adapter's existing error or warning behavior unless the operation's migration explicitly changes it.

### Worked Cases

| Action \* Operation (wrangle) | Context | Expected behavior |
| --- | --- | --- |
| `run` \* `ai.decisions` (alias: `ai.answers`) | Python recipe with packaged defaults | Select TypeSafe Jev (`jev-1.13.0` at the reviewed baseline). Selecting `openrouter` uses its Microsoft Decision-1 choice through the decisions API. Preserve the legacy `ai.answers` configuration role and cache identity for existing catalogs and recipes. Native probabilities and confidence remain part of the result contract. `decimals: 0` is applied to Wrangles output after validation. |
| `run` \* `search.ai_mode` | Same Python recipe | Select SerpAPI without synthesizing a model or exposing a model dropdown. The adapter fixes `engine=google_ai_mode` and `output=md`. Retain its option checks and handling of permitted extras. |
| `run` \* `extract.ai` | XL runs a saved extraction definition | If the call omits a model, honor the saved model before the XL default. If the call explicitly supplies a different model, honor that choice and resolve its applicable tuning. Resaving, clearing and inheriting settings require distinct editor behavior. Keep the current extraction default of reasoning effort `none`, including for unlisted models, and honor explicit overrides. |
| `run` \* `lookup.semantic` | Query against a saved semantic index | Reuse its persisted provider, API, model, dimensions and task contract. A change to the current embedding default is for new selections. Existing indexes with incomplete metadata need an explicit legacy policy. |
| `summarize` \* Notes | XL requests Notes for a recipe version | Send `kind: recipe_version_notes` to `POST /notes`. Core returns a summary of the changes for review. Saving it is a separate `edit`. [Notes request kinds and provider call](api_operation_inventory.md#notes-and-translation) |

The XL saved-extraction editor offers supported `none` and `low` reasoning choices. Deprecated saved choices remain visible and executable with a warning, and resaving in that editor requires a current model. A user-authored recipe retains the execution contract. OpenAI small embeddings remain the general default and large an alternative. Later, local `ai.agent` and `ai.skill` can use the Registry to select an inference provider. Skills, tools and Copilot session configuration remain the Agent runtime's responsibility.

## Distribution and Compatibility

- Keep the `wrangles.ai_config` import, packaged `wrangles/ai_defaults.yml` and `WRANGLES_AI_CONFIG` replacement path working during migration. Exercise v1–v3 replacements, including customized v2 decision roles and v3 `wrangle.execute` selections. Introduce caller-owned selections for migrated operations and keep other operations on their existing behavior. Specify how legacy replacements handle a newly cataloged operation they never declared.
- Place shared selection and public projection under `wrangles/api_config/` as proposed in #1284, retain a generator entry point under `schema/`, and keep transports in `wrangles/clients/`. A native OpenRouter decisions call, an OpenAI Responses call and a SerpAPI search each retain their own wire contract.
- Export packaged and complete replacement configurations independently. Record package version, schema version and configuration revision/source using public-safe identifiers. Filter values, descriptions, annotations, examples and references. Bundle allowed references so editors and other tools can read the Catalog offline. Keep credentials, internal endpoints, prompts and unrestricted extra parameters out of public views.
- Publish an immutable artifact for the effective build/configuration pair. A DEV or PROD pointer should move only after the matching runtime deployment succeeds. A failed publish retains the prior artifact. An editor must check that its Catalog matches the deployed revision before presenting choices. A delayed publish must recheck the deployed revision. Rollback restores the matching pair.
- A per-attempt timeout and one additional retry, where configured, must fit the hosting request's remaining deadline. Local and hosted budgets can differ. Preserve existing operation-specific settings while the caller matrix is being agreed.

## Migration Order and Open Decisions

The three Python `run` operations share the resolver and Catalog compiler. Saved and inline extraction are the next runtime adoption under #1296. XL needs origin propagation through JS, Core and Lambda for its save → reopen → run trial. Web needs its own caller selections. Backend adoption for semantic lookup and Notes, plus classic search and local Agent inference, can follow as each caller contract is ready.

The Python pilot establishes the source shape and legacy replacement rules above. Extraction next needs saved/inline precedence and editor save/clear semantics. The XL rollout also requires caller propagation, deployment-matched availability and catalog refresh. [Python pilot](https://github.com/wrangleworks/WranglesPY/issues/1295) · [Extraction successor](https://github.com/wrangleworks/WranglesPY/issues/1296) · [Responses-only proposal](https://github.com/wrangleworks/WranglesPY/pull/1251)
