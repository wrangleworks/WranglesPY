# Temporary models in development

Tests that create temporary models use the function-scoped `dev_model_api`
fixture in `tests/conftest.py`. Creation, model reads and deletion all use
`https://internal-api.wrangle.works`. Authentication uses dev Keycloak at
`https://sso-dev.wrangle.works`, realm `wrwx`, client `services`.

Connect to the VPN and use your existing `WRANGLES_USER` and `WRANGLES_PASSWORD`
login credentials (or call `wrangles.authenticate()` in the test process).
No separate development credential variables are required. Then run:

```sh
python -m pytest tests/connectors/test_train.py --dev-model-api \
  -q
```

Without the flag or login credentials, those cases skip before making requests.
There is no production fallback. Authentication caches and API/SSO settings are
restored after each test, including when a test fails. Existing cleanup remains
inside the fixture's scope, so it deletes from the same dev database.

## Seeded models for retraining and mutations

`dev_model_factory(family, content, variant=..., settings=...)` creates a model
with a unique name and returns its ID. Each model gets a separate teardown
finalizer: every cleanup is attempted even when a test or another cleanup
fails, and cleanup errors remain visible. Seed data and settings are copied
before passing them to the SDK, so one model cannot change another's input.

Cleanup is registered before waiting for the seed. `dev_model_ready` polls for
`Ready` metadata and readable processed content, with a 120-second polling
budget and one-second intervals. Pending/Processing states, transient metadata
or content failures, and stale content are retried. Error/Failed states and
authentication/authorization errors fail immediately. A readiness timeout still
leaves the model registered for cleanup.

Update/readback cases supply a content predicate to the same helper, so a
response containing old rows cannot satisfy the test before processing finishes.

Small per-test fixtures seed classify, pattern/AI extract, standardize, key
lookup and embedding lookup models. Lookup seeds cover a single existing key,
key/city rows, and city/country rows with known matching keys. UPDATE and UPSERT
counts therefore do not depend on earlier tests or shared production data.

The training connector module uses these fixtures for reads, retraining,
lookup mutations and model-dependent validation. Metadata reads and a live
metadata write/read round trip use a temporary lookup. The old metadata
`setup_method` write is removed; mocked metadata and validation tests run
offline without creating a model. Explicit synthetic metadata still covers
the legacy extract variant fallback.

The module rejects unmocked HTTP outside dev Core/SSO, even when the opt-in
flag is supplied. Incidental permission-group lookup during recipe loading is
stubbed in this connector-focused module; API operations still authenticate
normally against dev SSO.

The five create-then-infer regression cases are explicitly skipped until a dev
inference service is available. Dev Core has no `/wrangles/*` execution routes;
the documented gateway still forwards these inference paths to production
backends. Do not re-enable these cases by sending dev model IDs to production.

Other test modules retain their existing configuration; this change does not
move the entire legacy live suite to dev.
Default CI runners do not opt in to VPN-only dev calls, so these integration
cases skip there. `tests/test_dev_model_api.py` verifies opt-in behavior,
authenticated creation/read/cleanup routing, and restoration offline using
simulated HTTP. It also runs all 94 active training cases against a simulated
Core API that responds 202 and delays seed/update processing across metadata
polls, retaining stale content during updates. It verifies cleanup after every
case, plus timeout/error cleanup and fail-fast authentication behavior. These simulations
do not establish live dev database, storage or worker readiness.

The mixed training module is now included in `pytest-local.ini`: its mocked
cases run and its dev-only cases skip without the flag. Run the offline checks
with `python -m pytest -c pytest-local.ini`.

`tests/test_extract_codes_errors.py` runs the real live sort-order assertion
against simulated HTTP errors, including older lists of supported modes and
the current list containing `longest_core`. The assertion requires the 400
sort_order diagnostic and recipe context, without freezing the list of valid
modes. Wrong-parameter and non-400 errors must still fail it.
