# WranglesPY - Copilot Instructions

## Project Overview

**WranglesPY** is a Python library for data wrangling, cleaning, and enrichment. It provides modular transformations (called "Wrangles") optimized for specific tasks, many backed by machine learning models. The library supports both programmatic use (as Python functions) and declarative use (via YAML recipes).

**Key Capabilities:**
- Extract information from messy descriptions
- Predict categories for items
- Standardize text data
- Move data between systems (ETL)
- System-independent data transformations

## Tech Stack

- **Python:** 3.11, 3.12, 3.13, 3.14 (package support); the standard local development environment uses Python 3.13
- **Core Dependencies:** pandas (>=2.0,<3.0), numpy, polars (1.33.0), pyyaml
- **Database Connectors:** sqlalchemy, pymssql, psycopg2-binary, pymysql, pymongo
- **Cloud/External:** boto3 (AWS S3), simple-salesforce, fabric (SFTP)
- **Data Formats:** openpyxl (Excel), xlsxwriter
- **AI/ML:** OpenAI integration, Hugging Face models
- **Testing:** pytest (9.0.2), pytest-mock, lorem (test data generation)
- **Containerization:** The WranglesPY CI test image uses Python 3.13-slim-bookworm with pandas 2.3.3 and NumPy 2.4.6; the development container uses Python 3.13-bookworm. The deployed recipe runtime image is owned by `wrangleworks/Lambda-Recipes`.

## Project Structure

```
WranglesPY/
├── wrangles/                   # Main package
│   ├── __init__.py             # Public API exports
│   ├── recipe.py               # Recipe execution engine (~4800 lines)
│   ├── connectors/             # Data source/destination connectors
│   │   ├── README.md           # Connector implementation guidelines
│   │   └── *.py                # Individual connectors (salesforce, postgres, etc.)
│   ├── recipe_wrangles/        # Recipe-specific transformations
│   │   ├── extract.py          # Extract operations
│   │   ├── convert.py          # Convert operations
│   │   ├── merge.py, split.py, etc.
│   └── *.py                    # Core modules (extract, classify, standardize, etc.)
├── tests/                      # Test suite
│   ├── test_wrangles.py        # Main function tests
│   ├── connectors/             # Connector tests
│   ├── recipes/                # Recipe execution tests
│   │   └── wrangles/           # Individual wrangle tests
│   └── fixtures/               # Test recipes and data files
│       ├── *.wrgl.yml          # Recipe files
│       └── custom_functions.py # Custom function examples
├── schema/                     # JSON schema generation
│   ├── generate_recipe_schema.py
│   └── recipe_base_schema.json
├── setup.py                    # Package setup and release version
├── requirements.txt            # Production dependencies
├── dockerfile                  # Multi-stage CI test-image build
├── main.py                     # CI test-image entry point
└── .github/workflows/          # CI/CD pipelines
```

## Installation & Setup

### Development Installation
```bash
pip install --upgrade pip
pip install pytest==9.0.2 pytest-mock
pip install -r requirements-full.txt
pip install -e .
```

### macOS-specific Requirements
On macOS, install FreeTDS before installing Python dependencies:
```bash
brew update
brew install freetds
pip install -r requirements.txt
```

### Development Container
The project includes a `.devcontainer/devcontainer.json` for VS Code:
- Base image: `mcr.microsoft.com/devcontainers/python:1-3.13-bookworm`
- Auto-installs the full test dependencies and the package in editable mode
- Includes YAML schema validation for `.wrgl.yml` and `.recipe` files
- Configured for pytest test discovery

## Testing

### Running Tests
```bash
# Run all tests
pytest

# Run specific test file
pytest tests/test_wrangles.py

# Run specific test
pytest tests/test_wrangles.py::test_classify -v

# Run tests with coverage
pytest --cov=wrangles
```

### Test Structure
- **tests/test_wrangles.py:** Core function tests (classify, extract, etc.)
- **tests/connectors/:** Connector-specific tests
- **tests/recipes/:** Recipe execution and wrangle tests
- **tests/fixtures/:** Sample data files and recipes for testing

### Authentication for Tests
Some tests require cloud-based ML models and need credentials set as environment variables:
- `WRANGLES_USER` and `WRANGLES_PASSWORD`
- `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`
- `HUGGINGFACE_TOKEN`
- `OPENAI_API_KEY`

Tests that require authentication will fail without these variables but this is expected in local development.

## Building & Packaging

### Local Installation
```bash
pip install .
```

### Test Installation
```bash
pip install .
wrangles.recipe tests/fixtures/generate-data.wrgl.yml
```

### CI Test Image Build
The repository-root Dockerfile builds a GHCR test image used to validate the
installable package and recipes. It is not the deployed production runtime;
`wrangleworks/Lambda-Recipes` owns the AWS Lambda image and its Python version.

The test-image Dockerfile uses multi-stage builds for optimization:
1. Dependency stage: Installs binary wheels under the tracked test-container constraint; no compiler toolchain is installed
2. Build stage: Copies only necessary files (~400MB final image)
3. Special optimizations: Removes unused botocore AWS service definitions, pandas test data

```bash
docker build -t wrangles:test .
```

## Coding Guidelines

### Pull Request Review Policy

- Follow `docs/pull-request-workflow.md`.
- Prioritize correctness, behavioral regressions, compatibility, security,
  missing tests, and unintended scope.
- Label review findings P0 through P3. Request changes for P0-P2 findings.
- Treat P3 improvements as non-blocking and link a follow-up issue when useful.
- Put file-specific findings in inline review threads so the author can reply
  and the reviewer can explicitly resolve them.
- Do not approve a PR with failing required checks, unresolved blocking
  threads, merge conflicts, or unrelated changes.
- Applying a suggestion or pushing a fix does not resolve its review thread;
  verify the fix, resolve the thread, and submit a fresh approval.

### Code Style
- Follow existing patterns in the codebase (no formal linter configured)
- Use descriptive variable names
- Keep functions focused and modular
- Comment sparingly - only for complex logic or non-obvious behavior

### Module Organization
- **wrangles/*.py:** Core transformation functions (extract, classify, standardize, etc.)
- **wrangles/connectors/*.py:** Read/write connectors for external systems
- **wrangles/recipe_wrangles/*.py:** Recipe-specific wrangle implementations
- Each connector should have a `_schema` attribute for documentation

### Reserved Words
The codebase uses `reserved_word_replacements` in `wrangles/config.py` to handle YAML reserved words (e.g., `on` → `input`).

### Error Handling
- Raise `TypeError` for invalid input data types
- Raise `ValueError` for incorrect parameter formats or values
- Include clear, actionable error messages

### Testing Patterns
```python
# Standard test pattern
def test_function_name():
    result = wrangles.function('input')
    assert result == expected_value

# Error testing pattern
def test_function_error():
    with pytest.raises(ValueError) as info:
        raise wrangles.function('bad input')
    assert info.typename == 'ValueError' and 'expected message' in info.value.args[0]
```

## Recipe System

### Recipe File Format
Recipes use YAML with `.wrgl.yml`, `.wrgl.yaml` or `.recipe` extensions:

```yaml
read:
  - connector:
      parameter: value

wrangles:
  - wrangle.name:
      input: column_name
      output: result_column

write:
  - connector:
      parameter: value
```

### Running Recipes
```bash
# From terminal
wrangles.recipe recipe.wrgl.yml

# From Python
import wrangles
wrangles.recipe.run('my_recipe.wrgl.yml')

# With custom functions
wrangles.recipe my_other_recipe.recipe -f custom_functions.py
```

### Custom Functions
Custom functions can be added to recipes:
- Define in a separate Python file
- Pass via `functions` parameter or `-f` flag
- Non-hidden methods (not starting with `_`) are automatically discovered

## CI/CD Pipeline

### Integration and release direction

`main` is the only integration branch for new work. Create each short-lived
feature, fix, or documentation branch from current `main` and target its pull
request directly to `main`.

The DEV environment is a deployment destination, not a Git integration branch.
Do not target new pull requests to `dev`. Freeze the legacy `dev` branch while
wanted work is recovered one logical change at a time on clean branches from
current `main`; never merge `dev` wholesale into `main`.

**Pushing to a feature branch currently runs nothing.** Open a pull request to
`main` (Draft is fine) to trigger `ci.yml`. A PR to `main` runs the full Ubuntu
and Windows, Python 3.11, 3.13, and 3.14 matrix.

PR #1115 established the current workflows, but some triggers still mention the
legacy `dev` branch. That support is transitional compatibility and does not
change the integration policy. Issue #1117 tracks enforcing development
deployments from an explicit `main` SHA and removing the remaining legacy paths.

### Merging never releases anything

Merging to `main` runs CI and, under the current transitional workflow,
publishes a tested GHCR CI image. It does not publish a Python package and
does not deploy to any environment.

| Action | Result |
| --- | --- |
| Merge to `main` | tests, then GHCR test image `:latest` promoted |
| Manually dispatch `deploy-dev.yml` from `main` | `<version>rcN` to CodeArtifact, then DEV deploy in Lambda-Recipes |
| Push a matching `v*` tag from `main` | `:<version>` image, then CodeArtifact, then PyPI |

Both publishing paths are deliberate human actions, not consequences of a merge:

1. **DEV release** — run `deploy-dev.yml` via workflow dispatch from `main`,
   supplying a base version such as `1.20.0`. The `rcN` suffix is
   resolved automatically from the versions already in CodeArtifact. RC builds
   go to CodeArtifact only, never PyPI.
2. **Production release** — bump `version` in `setup.py`, merge to `main`, then
   push a matching `v<version>` tag. `publish-tagged.yml` refuses to run if the
   tag and `setup.py` disagree.

There is no "staging" environment. The environments are DEV (Lambda-Recipes) and
production.

See `docs/release-lifecycle.md` for the current policy and the remaining topics
to define.

### GitHub Actions Workflows
- **ci.yml** (*CI*)**:** PRs into `main` and pushes to `main`; legacy `dev`
  triggers remain temporarily while recovery is completed
  - Pytest on Ubuntu and Windows across Python 3.13 and 3.14 for `main` PRs and pushes
  - Test pip installation across the same matrix
  - Generate and test JSON schema
  - Build the CI test image and, on PRs, run smoke checks and local recipes against that exact image
  - Push the image on merges to `main` under the new policy
  - Smoke-test the installed image before promoting the mutable tag
- **deploy-dev.yml** (*Deploy Dev*)**:** manually dispatch from `main`. The
  workflow still accepts `dev` temporarily; do not use that path for new work.
  Publishes an RC to CodeArtifact, then deploys DEV in Lambda-Recipes.
- **publish-tagged.yml** (*Deploy Prod*)**:** `v*` tag push. GHCR, then
  CodeArtifact, then PyPI. The file name is pinned by PyPI Trusted Publishing
  and cannot be renamed without updating the publisher on PyPI first.
  - Pytest on Ubuntu + macOS across Python 3.13 + 3.14
  - Test pip installation on Ubuntu across Python 3.13 + 3.14
  - Validate the Python 3.13 CI test image before package publication

### Workflow Jobs
1. **pytest:** Run test suite across OS/Python matrix
2. **test-pip-install:** Verify package installs correctly
3. **test-generate-schema:** Generate JSON schema from code
4. **build** validates the PR image locally. On pushes, **build-push** publishes
   the image to GitHub Container Registry.
5. **test-container** checks the installed runtime, dependencies and recipes.
   Tagged releases retain full container pytest coverage.
6. **promote-image:** Retag the tested image; `dev` support is transitional and
   `latest` handling will be hardened under issue #1117

Mutable GHCR test-image tags are only moved after `test-container` passes, and
package publication is gated on that validation. Production Lambda image
publication and deployment remain the responsibility of `Lambda-Recipes`. See
`docs/release-lifecycle.md` for the current release direction.

## Known Issues & Workarounds

### TODO Items in Code
Several areas marked for future enhancement:
- **SFTP Testing:** No SFTP server setup for tests yet (`tests/connectors/test_sftp.py`)
- **Database Connectors:** UPDATE and UPSERT not yet implemented for postgres, mssql, mysql
- **Salesforce:** Need better error handling for bulk operation failures
- **Pricefx:** JWT auth not implemented (uses basic auth)
- **Akeneo:** Pagination and error handling need improvement

### macOS Build Dependencies
On macOS, `freetds` must be installed via Homebrew before pip install to support MSSQL connections:
```bash
brew update
brew install freetds
```

### Pandas Performance Warnings
Performance warnings from pandas are suppressed in `recipe.py` as they appear during recipe execution without actual performance impact. This is a known issue being monitored.

### CI Test Image Size Optimization
- Botocore data reduced to S3-only (removes ~300MB)
- Pandas test data removed from final image
- Test-image data stack constrained to pandas 2.3.3 and NumPy 2.4.6 while the reusable package continues to allow pandas 2.x
- All test-image dependencies install from binary wheels; compiler tools are absent from the runtime image
- Uses slim Debian base image for minimal footprint

## Common Commands

```bash
# Install dependencies
pip install -r requirements.txt

# Run all tests
pytest

# Run tests with specific markers
pytest -v tests/test_wrangles.py

# Generate schema
cd schema && python generate_recipe_schema.py

# Build CI test image
docker build -t wrangles:test .

# Run recipe locally
wrangles.recipe tests/fixtures/recipe-basic.wrgl.yml

# Install package locally
pip install .
```

## Additional Resources

- **Documentation:** https://wrangles.io/python
- **GitHub Repository:** https://github.com/wrangleworks/WranglesPy
- **Bug Tracker:** https://github.com/wrangleworks/WranglesPy/issues
- **User Registration:** https://sso.wrangle.works (for cloud ML models)


### Capability implementation locations

- Public search functions live in `wrangles/search/__init__.py`. Add AI Mode
  normalization in `wrangles/search/_ai_mode.py`, Markdown/source helpers in
  `_content.py`, and row prompt rendering in `_prompt_template.py`. Keep helper
  module names private so `wrangles.search.ai_mode` remains callable.
- Shared Markdown prose cleanup stays in `wrangles/_text_cleanup.py`; search and
  standardization use the same implementation.
- Add provider adapters in `wrangles/clients/`, recipe I/O in
  `wrangles/connectors/`, and YAML/dataframe wrappers in `wrangles/recipe_wrangles/`.
- Add Agent tools in `wrangles/ai/agents/tools.py`, Skill loading in `skills.py`,
  and Copilot session behavior in `runtime.py`.
- AI Mode trial-specific source/offer validation lives beside its runner at
  `tests/fixtures/search_ai_mode/source_validation.py`; it is not a package API.
- Historical private search imports are aliases registered in
  `wrangles/__init__.py`; keep them bound to the relocated modules, not copies.
