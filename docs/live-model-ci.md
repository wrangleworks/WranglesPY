# Live Lookup and Training Tests in CI

## Scheduling

For pull requests targeting `main`, Ubuntu with Python 3.13 runs all tests.
Ubuntu 3.14 and Windows 3.13 and 3.14 use `-m "not live_ai and not live_model"`.
The three `live_model` tests below run once each, saving nine repeated test
executions per PR. The [24 live AI tests](ci-performance.md) follow the same
schedule. These counts describe tests, not provider calls.

Pushes to `main` run all three model tests on all four combinations. This
preserves cross-platform timing observations after merge. Container tests,
the single Ubuntu 3.13 job for PRs targeting `dev`, and local selections are
unchanged. See [the workflow](../.github/workflows/ci.yml) and issue #1305.

## Explicit Inventory

| Node ID | Traits | Reason for once-per-main-PR scheduling |
| --- | --- | --- |
| `tests/recipes/wrangles/test_main.py::TestLookup::test_lookup_by_dataframe_faster_than_by_row` | positive, integration, performance | Compares relative elapsed time of repeated remote semantic lookups for the same 500-row data, using warmup and three timed repetitions. The inspected path uses pandas transforms, unique-value mapping, model metadata and batched HTTP requests. Retain this service benchmark on every push combination. |
| `tests/connectors/test_train.py::test_lookup_name_creates_working_model` | positive, integration, regression, destructive | Covers #972 by creating a model, polling for readiness and verifying inference for two fruit values. UUID name, 300-second readiness budget and checked finally-block deletion are retained. |
| `tests/connectors/test_train.py::test_standardize_name_creates_working_model` | positive, integration, regression, destructive | Covers #972 by creating a model, polling for readiness and checking both replacements. UUID name, 300-second readiness budget and checked finally-block deletion are retained. |

## Coverage Retained on Every PR Combination

- `tests/test_lookup_variants.py::test_recipe_variants_execute_existing_modes`
  covers the by_row/by_dataframe/by_matrix input dispatch and mapped results
  with model metadata and HTTP batching mocked and real network access blocked.
- `tests/recipes/wrangles/test_main.py::TestLookup::test_lookup_mode_by_dataframe_optimization_verification`
  still verifies 1000 versus three processed items and equal mapped outputs.
  This partially mocked test still fetches real metadata and remains
  selected on all four combinations.
- `tests/connectors/test_train.py::test_create_model_with_content_posts_training_payload`,
  `TestTrainLookup::test_lookup_write_name_posts_payload`, and
  `test_standardize_write_name_posts_payload` retain deterministic POST-payload
  checks. Validation, permissions and all eight `TestTrainDelete` cleanup/error
  cases remain selected. Other live training/lookup cases are also unchanged.
- The launcher process-recipe check, concurrent read/run multiprocess checks,
  matrix safe-worker/order check, batch-error multiprocess check and concurrent
  wrangle multiprocess check remain in their existing OS/Python selections.
  The explicit Python 3.13 process-check step is unchanged on both OSes.

## Verification and Rollback

Both [setup.cfg](../setup.cfg) and [pytest-local.ini](../pytest-local.ini)
register the two markers. Verify that the 27 deselections on each reduced
job are exactly the 24 AI and three model cases. Check the retained payload,
cleanup and process tests and compare the slowest cases on Ubuntu 3.13 using
`--durations=25`. Record timing comparisons in the PR.

To restore the three tests on every PR job, remove `and not live_model` from
the marker expression while keeping `not live_ai`. The decorators alone do
not change test selection.
