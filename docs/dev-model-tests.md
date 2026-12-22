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
  -k 'write_logs_new_model_id or upsert_new_model_recipe'
```

Without the flag or login credentials, those cases skip before making requests.
There is no production fallback. Authentication caches and API/SSO settings are
restored after each test, including when a test fails. Existing cleanup remains
inside the fixture's scope, so it deletes from the same dev database.

The five create-then-infer regression cases are explicitly skipped until a dev
inference service is available. Dev Core has no `/wrangles/*` execution routes;
the documented gateway still forwards these inference paths to production
backends. Do not re-enable these cases by sending dev model IDs to production.

Tests using existing shared model IDs retain their current configuration;
this change moves temporary-model creation, not the entire legacy live suite.
Default CI runners do not opt in to VPN-only dev calls, so these integration
cases skip there. `tests/test_dev_model_api.py` verifies opt-in behavior,
authenticated creation/read/cleanup routing, and restoration offline using
simulated HTTP.
