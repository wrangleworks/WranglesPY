# Live lookup and training CI scheduling (#1305)

## Scope and prerequisite

This is the separate follow-up to PR #1306 (replacement for #1304) and #1300.
The branch starts from origin/main, not the unmerged first-part branch. Until
#1306 is integrated, this PR stays Draft: its CI run uses main's existing pip
setup and serial image validation, so its total time is not directly comparable
to #1306's 12m08s run. No first-part changes are copied into this PR.

After #1306 merges, rebase this branch onto main. Resolve the overlapping pytest
marker configuration and workflow selection by preserving both `live_ai` and
`live_model`. On the five reduced main-target PR combinations the combined
expression must be `-m "not live_ai and not live_model"`. Ubuntu 3.13, pushes,
container tests and dev-target PRs must remain unfiltered. Re-run the full matrix
and compare against #1306 before marking this PR Ready.

## Explicit inventory

Only these three methods receive the scheduling marker `live_model`:

| Node ID | Traits | Reason for once-per-main-PR scheduling |
| --- | --- | --- |
| `tests/recipes/wrangles/test_main.py::TestLookup::test_lookup_by_dataframe_faster_than_by_row` | positive, integration, performance | Compares relative elapsed time of repeated remote semantic lookups for the same 500-row data, using warmup and three timed repetitions. The inspected path uses pandas transforms, unique-value mapping, model metadata and batched HTTP requests; it does not assert OS/process/file behavior. Retain this service benchmark on every push combination. |
| `tests/connectors/test_train.py::test_lookup_name_creates_working_model` | positive, integration, regression, destructive | Bug #972 regression: HTTP model creation, readiness polling and inference of two fruit values. The service state is external; the path has no OS-specific branch. UUID name, 300-second readiness budget and checked finally-block deletion are retained. |
| `tests/connectors/test_train.py::test_standardize_name_creates_working_model` | positive, integration, regression, destructive | Bug #972 regression: HTTP model creation, readiness polling and inference of both standardize replacements. No OS-specific branch. UUID name, 300-second readiness budget and checked finally-block deletion are retained. |

Audit denominator: three reviewed moved methods. Traits overlap: positive 3/3,
integration 3/3, performance 1/3, regression 2/3, destructive 2/3. No claim is made
about the classification of the entire suite.

All three run on Ubuntu 3.13 before merge. For main-target PRs only, their
coverage on Ubuntu 3.11, Ubuntu 3.14, Windows 3.11, Windows 3.13 and Windows 3.14
is deferred to the full post-merge main-push matrix. This intentionally defers
OS-specific performance observations for the service benchmark until pushes;
it does not replace platform coverage with a claim that timings are identical.
PRs targeting dev retain their full existing Ubuntu 3.11 selection.

## Coverage retained in every relevant PR combination

Every unmarked case remains selected. In particular:

- `tests/test_lookup_variants.py::test_recipe_variants_execute_existing_modes`
  covers the by_row/by_dataframe/by_matrix input dispatch and mapped results
  with model metadata and HTTP batching mocked and real network access blocked.
- `tests/recipes/wrangles/test_main.py::TestLookup::test_lookup_mode_by_dataframe_optimization_verification`
  still verifies 1000 versus three processed items and equal mapped outputs.
  This partially mocked test still fetches real metadata; it is not advertised
  as fully offline and is not part of this reduced selection.
- `tests/connectors/test_train.py::test_create_model_with_content_posts_training_payload`,
  `TestTrainLookup::test_lookup_write_name_posts_payload`, and
  `test_standardize_write_name_posts_payload` retain deterministic POST-payload
  checks. Validation, permissions and all eight `TestTrainDelete` cleanup/error
  cases remain selected. Other live training/lookup cases are also unchanged.
- The launcher process-recipe check, concurrent read/run multiprocess checks,
  matrix safe-worker/order check, batch-error multiprocess check and concurrent
  wrangle multiprocess check remain in their existing OS/Python selections.
  The explicit Python 3.13 process-check step is unchanged on both OSes.

No assertions, test inputs, benchmark repetitions, waits, retries, temporary
names, cleanup behavior or production code change. No whole class/file is
excluded. A main-target PR executes these methods three times total rather than
18, eliminating 15 repeated service-test executions; this is not an API-call or
token-cost estimate.

## Verification and measurement

Register the marker in both setup.cfg and pytest-local.ini. Verify exact node-ID
sets with strict collection: three live_model cases and every other collected
case under `not live_model`; explicitly check the retained contract, payload,
cleanup and process node IDs. Compare ASTs with marker decorators removed to
prove all test bodies and helpers are unchanged.

Run the existing offline lookup-variant suite and deterministic payload/cleanup
checks with pytest-local.ini. Full live-service execution belongs in GitHub
Actions. Confirm the full Ubuntu 3.13 count and exactly three deselections in
each other main PR combination; include package-install, schema/config and image
checks. Push publication/promotion needs post-merge validation.

Timing evidence before this follow-up: lookup benchmark 75.41s on Windows 3.11
in run 46394831522; lookup training 7.21s there; standardize training 32.56s on
Ubuntu 3.13 in cold attempt 1 of run 46388816942. These are observations under
different service conditions, not guaranteed savings.

Record run URL, commit, cache state, total wall time, Windows 3.11 pytest time,
per-test durations, dependency setup and image build/smoke duration. Distinguish
preintegration measurements from a final comparison after #1306 merges. Report
variation honestly; do not sum parallel job times or attribute all changes to
scheduling. Retain --durations=25 for the matrix.

Rollback: remove the main-PR `live_model` filter (preserving the independent
`live_ai` filter after integration) to restore all three cases to every PR job.
The marker registrations and decorators can remain without changing execution.
