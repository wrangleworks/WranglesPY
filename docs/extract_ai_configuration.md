# `extract.ai` Configuration

For a task-oriented introduction to defining attributes in Excel or directly
in recipe YAML, see [`extract_ai_user_guide.md`](extract_ai_user_guide.md).

The **External API Registry** (ExAPI Registry) supplies the packaged defaults and base prompt. Set `WRANGLES_AI_CONFIG` to a complete v5 replacement to customize them. [Registry YAML](../external_api_config/external_api_registry.yml) · [AI model configuration](ai_configuration.md)

## Runtime Defaults

- Provider: `openai`
- Protocol: `responses`
- Model: `gpt-6-luna`
- Default worker concurrency (`default_concurrency`): 32 per `extract.ai` call
- Network timeout per HTTP attempt: 12 seconds
- Retries: 1 additional attempt per row after a retryable failure
- Reasoning effort: `none`
- Response storage: enabled

Recipes and Python calls can override these settings individually. Saved XL
models and recipe outputs use the same compiler. An explicit `model` overrides the saved model for one call. Omission selects the saved model first and the caller default next. `timeout` must be positive and finite.

For each provider option, the call's value takes precedence over the configured default. On the Responses API,
`max_tokens` and `max_completion_tokens` map to `max_output_tokens`. WranglesPY checks the resulting value
against the applicable ExAPI Registry schemas before sending any rows.
Use `defaults.parameters` for provider options such as `tools` and `tool_choice`.
For example, setting `tools: [{type: web_search}]` and `tool_choice: required` there
sends both fields on the Responses request. Keep Wrangles controls such as `request_timeout_seconds`
and `retries` separate from provider options.

When `threads` is omitted, the call uses
`operations.extract.ai.actions.run.defaults.default_concurrency` from the ExAPI Registry.
An explicit `threads` value can raise or lower concurrency for that call.

Each retry receives the full configured timeout. Queued rows and retry delays
do not consume that timeout, so a complete batch can take much longer than one
request. Long-running Python and GitHub jobs can process rows in successive
waves; WranglesXL batches must still fit within XL's approximately 20-second
request window. See [`extract_ai/README.md`](extract_ai/README.md) for timing
and batch-size guidance.

## Response Storage and OpenAI Logs

The packaged default is `store: true`. Responses API requests retain their
inputs and outputs at OpenAI for later inspection in the project's **Logs >
Responses** view. No `protocol` or `url` override is needed with the packaged
Responses defaults. OpenAI's standard policy retains stored response data for
at least 30 days; see its [data controls](https://developers.openai.com/api/docs/guides/your-data#v1responses)
for retention exceptions and project controls.

Set `store: false` on an individual recipe step to disable response storage:

```yaml
wrangles:
  - extract.ai:
      input: Description
      api_key: ${OPENAI_API_KEY}
      store: false
      output:
        Product Type:
          type: string
```

Direct Python calls can likewise pass `store=False`. A per-call value overrides
the default when the deployment permits it. To require storage to stay off in
a replacement ExAPI Registry, set `operations.extract.ai.actions.run.defaults.store`
to `false` and add `store: {const: false}` to that action's
`parameter_schema.properties`. The External API Catalog compiler rejects a conflicting
default. Python and recipe calls reject `store: true` before contacting OpenAI.

Response storage is separate from the local result cache. Cache hits do not
send another OpenAI request or create another stored response. Changing
`store` changes the effective cache key, so stored and unstored calls do not
reuse each other's cached results. Use `cache: false` only when a fresh
request is needed for diagnosis, and keep caching enabled for normal runs.

The `store` option applies to the Responses path and does not select the API
protocol or create Agents SDK workflow traces. The packaged ExAPI Registry retires Chat Completions.

## Recipe and user labels in OpenAI logs

`extract.ai` automatically adds available recipe and user labels to the
request's `metadata`:

| Label | Automatic source |
| --- | --- |
| `recipe_name` | Saved recipe title, local recipe file basename, or the caller's `recipe_name` run variable |
| `wrangles_user` | `WRANGLES_USER` from run variables or the environment, then XL's `user_email`, then the configured Wrangles login |

Once the companion WranglesXL and WranglesPY updates are both deployed,
WranglesXL supplies the Recipe editor's displayed name and its existing user
email automatically. Existing recipes need no edits. With an older XL client,
provide `recipe_name` as a run variable or set `metadata.recipe_name` on the
step. Python callers can likewise pass
`variables={"recipe_name": "Product classification"}` to `recipe.run` for an
inline recipe. Anonymous nested recipe steps inherit the enclosing name.

Direct `wrangles.extract.ai` calls use the configured Wrangles login; when
called from inside a recipe, they also use that recipe's context. Missing
labels are omitted. Only these selected labels are added automatically, using
already available context without another authentication request. They help
diagnose runs and are not authenticated audit identities.

Use explicit `metadata` to override either label or attach other labels:

```yaml
wrangles:
  - extract.ai:
      input: Description
      api_key: ${OPENAI_API_KEY}
      metadata:
        recipe_name: Product classification
        wrangles_user: ${WRANGLES_USER}
        batch: trial-01
      output:
        Product Type:
          type: string
```

For an explicit user override in XL, `${user_email}` is also available.
`metadata: {}` disables all automatic labels for that step. Otherwise,
explicit values take precedence and available automatic labels fill the
remaining slots. OpenAI permits up to 16 string pairs, with keys up to 64
characters and values up to 512 characters; see the
[Responses API reference](https://developers.openai.com/api/reference/cli/resources/responses/methods/create).
Automatically discovered labels are shortened to 512 characters if needed;
invalid explicit metadata fails before any OpenAI request.

The Responses request carries metadata separately from its model instructions. Stored Responses logs show the labels
when response storage is enabled. Effective metadata is part of the local
result-cache identity, so changing a label causes a cache miss. It does not
change the OpenAI prompt-cache key or enable workflow tracing.

## Instructions

Use `instructions` for guidance that applies to every input row:

```yaml
wrangles:
  - extract.ai:
      input: Description
      api_key: ${OPENAI_API_KEY}
      instructions:
        - Prefer explicit evidence over inferred evidence.
        - Normalize dimensions to inches.
      output:
        Product Type:
          type: string
```

Instructions are useful for decision rules, evidence priorities,
normalization requirements, or other behavior that applies to the complete
extraction. The former `messages` parameter remains available as a compatibility
alias but is no longer advertised in the recipe schema. Do not provide both.

## Nullable Output Fields

Defined output keys remain required so strict Structured Outputs always return
the complete response shape. Top-level values are nullable by default, allowing
the model to return JSON `null` when the input does not support a value. Named
nested properties are non-null by default. A direct Python call returns `None`
for a null field. Recipe output in `columns` format uses an empty string for
that field and preserves a returned array as a list. WranglesXL may display
the missing value as an empty cell.

Nullable enums automatically include JSON `null`. In an Excel Enum cell, an
unquoted `null` token means JSON `null`; combining it with `Nullable: FALSE` is
rejected. Use an explicit JSON string list such as `["null"]` only when the
literal word is an intended enum value. A future or existing saved-model
`Nullable` column is supported: blank or `true` uses the nullable default,
while `false` explicitly opts out.

Saved-model Examples cells accept strict JSON or restricted, human-friendly
YAML-like values. Pipe-delimited lists are preferred; comma-delimited values
remain compatible. For example, these are compiled into structured examples:

```text
{value: 12, uom: VDC},{value: 110, uom: VAC}
Ceramic Tile | Slate
```

The compiler uses JSON-compatible scalar rules and rejects YAML tags, anchors,
aliases, duplicate keys, and non-JSON values. Users do not need to quote every
object key and value.

## Examples

Definitions support both field-specific and record examples. They compile to
the same stable prompt representation and precede each row's dynamic input.

For saved models, the field grid supports:

| Column | Behavior |
| --- | --- |
| `Examples` | Existing output-only value guidance; remains backward compatible |
| `Example - Input` | Source text or data for one field-specific example |
| `Example - Output` | Expected value for that field; output-only guidance when input is blank |

When `Example - Input` is populated, `Example - Output` is required. The
expected output may be human-friendly JSON/YAML-like syntax. Use explicit list
syntax for an array-valued paired output, such as `[Ceramic Tile, Slate]`.
An explicit `null` is valid because output fields are nullable by default.
Plain, multiline Example Input text remains text even when its lines use a
`Label: value` format. Use an explicitly bracketed object such as
`{Title: drill, Voltage: 20V}` only when the runtime input is itself structured.

An object-valued expected output must include every named nested property that
does not allow null. Omitted nullable properties are filled with JSON `null`.
For example, `{value: 120}` is incomplete for the default
`value: number | uom: string` schema; either supply `uom` or define that child
with `nullable: true` in a complete property schema.

Field-specific examples teach only the named field. Paired field examples may
include optional `name` and `notes` metadata. Definitions may also provide
`record_examples` that pair one input with a multi-field output:

```yaml
wrangles:
  - extract.ai:
      input: Description
      api_key: ${OPENAI_API_KEY}
      output:
        Power Source:
          type: string
          examples:
            - name: cordless tool
              notes: Voltage without a cord indicates a battery.
              input: 18V cordless drill
              output: Battery
            - Corded
        Voltage:
          type: number
      record_examples:
        - name: corded saw
          notes: Use both fields from this complete example.
          input: 120V corded jig saw
          output:
            Power Source: Corded
            Voltage: 120
```

The first `Power Source` item is a paired field example; `Corded` remains
output-only value guidance. Top-level `record_examples` demonstrate the complete
record. Their output may omit nullable top-level fields: the compiler inserts
`null` so every example demonstrates the complete required response shape.
Required non-null nested properties must still be supplied. Unknown fields and
values that do not match the output schema fail during compilation. Optional
`name` and `notes` metadata are included in model guidance at both levels.

Saved-model content may likewise include a top-level `Examples` array of
record pairs. A dedicated WranglesXL interface for those examples can be
added later without changing the compiler or runtime contract.

## Result cache

The result cache is local to a warm Python or Lambda process. It stores only
successful result values; cache keys contain hashes rather than raw API keys,
prompts, or input rows.

Default limits:

- TTL: 3,600 seconds
- Maximum entries: 512
- Maximum serialized value: 65,536 bytes
- Concurrent duplicate suppression: enabled

The effective key includes the provider, protocol, API credential hash, model,
prompt, schema, model options, endpoint, response storage, effective metadata,
and exact serialized input. A change to any of these produces a cache miss.
Errors, timeouts, invalid structured responses, and oversized values are not
cached.

Use `cache: false` in a recipe or `cache=False` in Python to bypass the cache
for one call. `cache_ttl` overrides the TTL for one call.

Operational environment controls:

| Variable | Purpose |
| --- | --- |
| `WRANGLES_EXTRACT_AI_CACHE_ENABLED` | Global kill switch |
| `WRANGLES_EXTRACT_AI_CACHE_TTL_SECONDS` | Override entry TTL |
| `WRANGLES_EXTRACT_AI_CACHE_MAX_ENTRIES` | Bound warm-process entry count; `0` disables |
| `WRANGLES_EXTRACT_AI_CACHE_MAX_VALUE_BYTES` | Bound individual result size; `0` disables |
| `WRANGLES_EXTRACT_AI_CACHE_SINGLE_FLIGHT` | Enable concurrent duplicate suppression |
| `WRANGLES_EXTRACT_AI_CACHE_LOG_EVERY` | Emit aggregate counters every N lookups; `0` disables logs |

Cache telemetry contains only aggregate counters and sizes. It does not log
cache keys or values. `wrangles.ai.cache.stats()` returns the current counters,
and `wrangles.ai.cache.clear()` clears the warm-process cache. The existing
`wrangles.ai_cache` import shares the same cache and counters.

## Dynamic object schemas

Fixed object definitions use strict structured outputs. An object with
`additionalProperties: true`, a schema-valued `additionalProperties`, or no
named properties is treated as a dynamic dictionary. Dynamic definitions use
non-strict provider mode and are validated locally so unknown keys can be
preserved without opening the top-level response object.
