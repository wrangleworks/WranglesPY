# CI performance rollout (#1300)

The first stage preserves the complete test matrix and all live-service tests.
It changes scheduling and dependency setup before changing coverage.

## Scheduling and installation

- `build` keeps the existing PR check name and runs after `config`, alongside
  the test matrices. It builds and loads the CI test image locally, runs the
  existing smoke checks, and has no registry write permission.
- Pushes use `build-push` after pytest, package-install smoke tests, and schema
  validation. `test-container` validates that immutable image, and
  `promote-image` promotes its digest only after validation succeeds.
- The pytest matrix and local-config guard use pinned uv with its download cache.
  Every install targets the interpreter returned by setup-python. Requirements,
  local package installation, test pins, and the Windows 3.14 lxml workaround
  are retained. The Windows 3.14 wheel bootstrap keeps pip because uv cannot
  consume its direct wheel URL through --find-links. Package-install smoke jobs
  continue to use real pip installs.
- Memory tests no longer spend 35 seconds sleeping around synchronous operations.
- Both matrix and container pytest runs report the slowest 25 test durations.

## Measurement before the next stage

Baseline from issue #1300, run #351: about 15m40s total; Windows 3.11 dependency
installation 1m33s; pytest 12m12s; trailing image build/smoke validation 1m31s.
These are historical observations, not a prediction of the new runtime.

Run the same PR commit twice, first with a cold uv cache and then with a warm
cache. Record run URL, runner/Python combination, cache hit, total wall time,
dependency installation, pytest duration, image build/smoke duration, and result.
Compare equivalent event types, test selections, and runner combinations. Use
GitHub Actions timings for wall time; do not add parallel job durations together.
Confirm that all six combinations pass, including the Windows 3.14 wheel install
and the Python 3.13 process-pool checks. Confirm that `build` is still required
by the repository ruleset; this change does not alter repository settings.

No PR test selection changes are included. Before proposing a reduced matrix,
classify the slow tests from the duration logs as live-service, deterministic,
or platform-sensitive. List every case proposed to run only on Ubuntu 3.13 in
PRs and therefore only post-merge on other combinations. Keep deterministic
and platform-sensitive cases (including Windows process pools) in all relevant
PR combinations and retain the full matrix on main pushes.

Revert the workflow changes to restore pip setup and serial PR image validation.
The memory-test sleep removal can be evaluated independently.
