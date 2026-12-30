# CI performance rollout (#1300)

PRs targeting `main` run on Ubuntu and Windows with Python 3.13 and 3.14.
Ubuntu 3.13 runs all tests, including the live AI cases below and the
[three live model tests](live-model-ci.md). Pushes to `main` run the full
suite on all four combinations.

## Scheduling and installation

- `build` keeps the existing PR check name and runs after `config`, alongside
  the test matrices. It builds and loads the CI test image locally, runs the
  existing smoke checks, and has no registry write permission.
- Pushes use `build-push` after pytest, package-install smoke tests, the
  External API Catalog check, and schema validation. The `test-container` job
  removes the checkout's `wrangles` directory so it exercises the installed
  package. It runs the [runtime checks](../scripts/container_smoke.py),
  `pip check`, `pip freeze`, the saved recipe and both local recipe fixtures.
  Only the saved recipe step receives Wrangles credentials.
- `promote-image` promotes the tested digest only after these checks pass.
  The [tagged release](../.github/workflows/publish-tagged.yml) still runs
  the full suite in its container before publishing the package.
- The pytest matrix and local-config guard use pinned uv with its download cache.
  Every install targets the interpreter returned by setup-python. Requirements,
  local package installation, test pins, and the Windows 3.14 lxml workaround
  are retained. The Windows 3.14 wheel bootstrap keeps pip because uv cannot
  consume its direct wheel URL through --find-links. Package-install smoke jobs
  continue to use real pip installs.
- Memory tests no longer spend 35 seconds sleeping around synchronous operations.
- The pytest matrix reports the slowest 25 test durations. On pushes, the
  container job runs smoke checks without installing test dependencies or
  repeating pytest.

## Measurement before the next stage

Baseline from issue #1300, run #351: about 15m40s total; Windows 3.11 dependency
installation 1m33s; pytest 12m12s; trailing image build/smoke validation 1m31s.
These are historical observations, not a prediction of the new runtime.

Run the same PR commit twice, first with a cold uv cache and then with a warm
cache. Record run URL, runner/Python combination, cache hit, total wall time,
dependency installation, pytest duration, image build/smoke duration, and result.
Compare equivalent event types, test selections, and runner combinations. Use
GitHub Actions timings for wall time; do not add parallel job durations together.
Confirm that all four combinations pass, including the Windows 3.14 wheel install
and the Python 3.13 process-pool checks. Confirm that `build` is still required
by the repository ruleset; this change does not alter repository settings.

Before extending the bounded AI selection below to other live-service tests,
classify the slow tests from the duration logs as live-service, deterministic,
or platform-sensitive. List every case proposed to run only on Ubuntu 3.13 in
PRs and therefore only post-merge on other combinations. Keep deterministic
and platform-sensitive cases (including Windows process pools) in all relevant
PR combinations and retain the full matrix on main pushes.

Revert the workflow changes to restore pip setup and serial PR image validation.
The memory-test sleep removal can be evaluated independently.

## AI test selection in PRs

`live_ai` marks individual methods in the list below. On PRs to `main`, the
three jobs other than Ubuntu 3.13 use `-m "not live_ai and not live_model"`.
PRs to `dev` keep their full Ubuntu 3.13 selection. Push matrix jobs and
ordinary local runs have no marker filter.

Running each of the following 24 tests once per PR to `main` saves 72
repeated executions across the three filtered jobs.

- `tests/recipes/wrangles/test_extract.py::TestExtractAI::test_ai`
- `tests/recipes/wrangles/test_extract.py::TestExtractAI::test_ai_array_item_type_specified`
- `tests/recipes/wrangles/test_extract.py::TestExtractAI::test_ai_enum`
- `tests/recipes/wrangles/test_extract.py::TestExtractAI::test_ai_formatted_as_a_list`
- `tests/recipes/wrangles/test_extract.py::TestExtractAI::test_ai_invalid_apikey`
- `tests/recipes/wrangles/test_extract.py::TestExtractAI::test_ai_list_keys_only`
- `tests/recipes/wrangles/test_extract.py::TestExtractAI::test_ai_messages`
- `tests/recipes/wrangles/test_extract.py::TestExtractAI::test_ai_multiple_input`
- `tests/recipes/wrangles/test_extract.py::TestExtractAI::test_ai_multiple_output`
- `tests/recipes/wrangles/test_extract.py::TestExtractAI::test_ai_only_description`
- `tests/recipes/wrangles/test_extract.py::TestExtractAI::test_ai_output_key_only`
- `tests/recipes/wrangles/test_extract.py::TestExtractAI::test_ai_reasoning_and_verbosity`
- `tests/recipes/wrangles/test_extract.py::TestExtractAI::test_ai_reasoning_low_vs_high_complex_data`
- `tests/recipes/wrangles/test_extract.py::TestExtractAI::test_ai_string_examples`
- `tests/recipes/wrangles/test_extract.py::TestExtractAI::test_ai_verbosity_low_vs_high_complex_data`
- `tests/recipes/wrangles/test_extract.py::TestExtractAI::test_ai_where`
- `tests/recipes/wrangles/test_extract.py::TestExtractAI::test_model_id`
- `tests/recipes/wrangles/test_extract.py::TestExtractAI::test_model_id_array_of_objects`
- `tests/recipes/wrangles/test_extract.py::TestExtractAI::test_model_id_named_output_multi_column`
- `tests/recipes/wrangles/test_extract.py::TestExtractAI::test_model_id_named_output_single_column`
- `tests/recipes/wrangles/test_extract.py::TestExtractAI::test_model_id_object_with_properties`
- `tests/recipes/wrangles/test_extract.py::TestExtractAI::test_strict_mode`
- `tests/recipes/wrangles/test_generate.py::test_generate_ai_recipe_without_web_search_real_call`
- `tests/recipes/wrangles/test_generate.py::test_generate_ai_recipe_without_web_search_real_call_chain`

The following TestExtractAI cases stay on every PR combination:

- `test_ai_unavailable_selection_fails_recipe` (three offline parameter cases)
- `test_ai_bad_schema`
- `test_ai_empty`
- `test_ai_output_format_concatenate_with_char`
- `test_ai_output_format_dictionary`
- `test_ai_special_char_column_names`
- `test_ai_timeout`
- `test_ai_timeout_multiple_output`

The two timeout cases continue to make real provider calls on all combinations
because network timing and transport behavior can depend on platform. Mocked
web-search/source-column cases and other unmarked AI unit/adapter tests also
remain in the full PR matrix. No assertions, input examples, retries, or provider
models are changed. This is a bounded first set, not a blanket exclusion of all
AI-related tests or all tests in test_extract.py.

## Integration with current main

The four provider tests removed by #1311 remain deleted. Their replacement,
`test_ai_unavailable_selection_fails_recipe`, stays unmarked and runs all three
parameter cases in every PR combination using an unused API key. The extracted
test module matches main exactly after removing the added `live_ai` decorators;
no test bodies or assertions are restored or changed. The deferred inventory is
22 extract methods plus two generate methods. Historical measurements from the
28-method selection do not establish timings for this updated selection.

The PR image job still depends only on `config`, has no package-write
permission, and never pushes. The push image job requires the catalog check
before publishing, and container validation and digest promotion depend on that
gated push job. Push publication/promotion still needs post-merge validation.
