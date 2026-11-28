# FlagOps

FlagOps is a developer-first command-line toolkit for operating feature flags
in self-hosted Flagsmith environments. The current CLI is a read-only comparison
of persisted environment-default feature enablement between Development and
Production.

## Project status

Pre-alpha. The implemented command is `flagops diff development production`.
APIs and behavior may evolve. License selection is pending.

## The problem

Feature flag configuration is stored per environment. Inspecting Development
and Production independently makes drift easy to miss. FlagOps fetches the
persisted environment-default feature states from both environments and
presents their `enabled` values side by side.

The comparison describes persisted environment defaults. It is not the result
of evaluating a flag for a runtime, identity, or segment.

## Current capabilities

- `flagops diff development production` fetches persisted feature states from
  both environments and compares them by numeric feature ID.
- `flagops diff development production --fail-on-diff` fails with exit code 2
  if any feature states differ or are missing.
- `flagops diff development production --policy flagops-policy.toml` accepts
  explicitly documented differences and fails on unexpected differences or stale
  policy rules.
- `--format json` produces machine-readable JSON output on stdout for all three
  modes. Rich formatting, progress messages, and banners are suppressed. Errors
  go to stderr.
- `--format table` (the default) renders a Rich comparison table and summary.
- `--fail-on-diff` and `--policy` are mutually exclusive.
- Environment aliases are case-insensitive; surrounding whitespace is trimmed.
- Arguments must appear in that order: Development, then Production.
- Output distinguishes Matching, Different, Missing in Development, and Missing
  in Production.
- A summary reports total and per-status counts.
- `--base-url` overrides `FLAGOPS_BASE_URL` for one invocation without mutating
  the process environment.
- `flagops --version` prints the installed package version.
- The client uses read-only HTTP `GET` requests and handles paginated results.
- Pagination is bounded by a configurable page limit (default: 100 pages).
- Base URLs containing username/password userinfo are rejected.

Differences are comparison results, not command failures (in comparison mode).
A completed comparison exits 0 even when features differ, are missing, or both
environments are empty.

## Architecture

The package lives in `src/flagops/`. The console entry point is
`flagops = flagops.cli:app`.

| Module | Responsibility |
| --- | --- |
| `cli.py` | Typer commands, alias ordering, client orchestration, format/mode dispatch, errors, and Rich output. |
| `config.py` | Environment-based configuration, URL validation, alias normalization, and secret handling. |
| `client.py` | Read-only Flagsmith Management API requests, response validation, bounded pagination, and safe client errors. |
| `models.py` | Pydantic models for feature-state and paginated API responses. |
| `diff.py` | Pure comparison of environment-default states and status summaries. |
| `output.py` | Stable JSON serialization for comparison results, independent of Rich formatting. |
| `policy.py` | TOML policy file loading, structural validation, and rule-matching engine. |

## Comparison workflow and semantics

For `flagops diff development production`, the CLI:

1. Normalizes and validates the two aliases in the required order.
2. Loads configuration and validates both environment SDK keys.
3. Fetches persisted feature states from each environment.
4. Compares the states and renders a table and summary.

Features are matched by each state’s numeric `feature` ID, not by name and not
by the feature-state row `id`. Only the persisted boolean `enabled` value is
compared. Rows are ordered by numeric feature ID.

| Status | Meaning |
| --- | --- |
| Matching | Both environments contain the feature and have the same `enabled` value (`true` or `false`). |
| Different | Both contain the feature, but `enabled` differs. |
| Missing in Development | The feature is present only in Production. |
| Missing in Production | The feature is present only in Development. |

Missing is not the same as disabled. A feature that exists with `enabled:
false` is Disabled in that environment. A feature that is absent is Missing.

The CLI does not compare `feature_state_value` or multivariate allocations. If
the API response includes identity-specific or segment overrides, or duplicate
environment-default rows for the same feature ID, comparison fails with a
nonzero exit status rather than treating those rows as ordinary defaults.

Configuration, Flagsmith API, and comparison errors print a safe error message
and exit 1. Successful comparisons—including differences, missing features, and
two empty environments—exit 0.

## Requirements

- Python 3.12 or newer
- Access to a self-hosted Flagsmith Management API
- A Management API key permitted to view both target environments
- The Development and Production environment SDK keys

Runtime dependencies (installed with the package): `httpx`, `pydantic`, `rich`,
and `typer`.

## Installation

The repository URL below is a placeholder. Replace `<YOUR_REPOSITORY_URL>` with
the repository URL before cloning.

```bash
git clone "<YOUR_REPOSITORY_URL>" flagops
cd flagops
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

Use a virtual environment. Do not install FlagOps or its dependencies into the
system Python.

Confirm the command is available:

```bash
flagops --help
```

## Configuration

FlagOps reads configuration from the process environment. It does not load a
`.env` file.

| Variable | Required | Description |
| --- | --- | --- |
| `FLAGSMITH_API_KEY` | Yes | Flagsmith organization Management API key. Sent as `Authorization: Api-Key <key>`. |
| `FLAGOPS_ENVIRONMENT_DEVELOPMENT_KEY` | Yes | Environment SDK key identifying Development in the feature-state endpoint path. |
| `FLAGOPS_ENVIRONMENT_PRODUCTION_KEY` | Yes | Environment SDK key identifying Production in the feature-state endpoint path. |
| `FLAGOPS_BASE_URL` | No | Flagsmith base URL. Defaults to `http://localhost:8000`. Must be HTTP or HTTPS with a valid hostname, and must not include a query string or fragment. Trailing slashes are stripped. |

The Management API key authenticates the request. Environment SDK keys only
identify the environment in the URL path; they are not used as Management API
credentials.

```bash
export FLAGSMITH_API_KEY='<MANAGEMENT_API_KEY>'
export FLAGOPS_ENVIRONMENT_DEVELOPMENT_KEY='<DEVELOPMENT_SDK_KEY>'
export FLAGOPS_ENVIRONMENT_PRODUCTION_KEY='<PRODUCTION_SDK_KEY>'
export FLAGOPS_BASE_URL='http://localhost:8000'
```

Replace the placeholders with credentials from your secret manager or shell
environment. Do not commit credentials or include them in logs, errors, or
documentation examples.

## CLI usage

Compare Development against Production:

```bash
flagops diff development production
```

Fail if any differences exist (strict validation):

```bash
flagops diff development production --fail-on-diff
```

Policy-based validation (accepts documented differences):

```bash
flagops diff development production --policy flagops-policy.toml
```

Machine-readable JSON output (works with all three modes):

```bash
flagops diff development production --format json
flagops diff development production --fail-on-diff --format json
flagops diff development production --policy flagops-policy.toml --format json
```

Override the base URL for one invocation:

```bash
flagops diff development production --base-url http://127.0.0.1:9000
```

Show help or the installed package version (`0.1.0`):

```bash
flagops --help
flagops --version
```

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Comparison completed; or strict/policy validation passed. |
| 1 | Configuration, API, comparison, or policy parsing error. |
| 2 | Strict validation: differences found. Policy validation: unexpected differences or stale rules. |

## Policy file format

Create a TOML file declaring expected differences:

```toml
version = 1

[[expected_differences]]
feature_id = 101
development = "enabled"
production = "disabled"
reason = "Beta rollout is restricted to Development"

[[expected_differences]]
feature_id = 205
development = "enabled"
production = "missing"
reason = "Feature is not registered in Production yet"
```

Valid state values are `enabled`, `disabled`, and `missing`. Each rule requires
a non-empty `reason`. Duplicate feature IDs, unknown fields, and unsupported
versions are rejected. A rule with no corresponding actual difference is
reported as stale and fails validation.

## JSON output schema

The `--format json` output is a single JSON object:

```json
{
  "schema_version": "1",
  "flagops_version": "0.1.0",
  "source": "development",
  "target": "production",
  "validation_mode": "comparison",
  "summary": {
    "total": 2,
    "matching": 1,
    "different": 1,
    "missing_in_development": 0,
    "missing_in_production": 0
  },
  "comparisons": [
    {
      "feature_id": 101,
      "development": "enabled",
      "production": "enabled",
      "status": "matching"
    },
    {
      "feature_id": 202,
      "development": "enabled",
      "production": "disabled",
      "status": "different"
    }
  ]
}
```

`validation_result` (`"passed"` or `"failed"`) is added in strict and policy
modes. In policy mode, `stale_rule_feature_ids` and
`unexpected_difference_feature_ids` are always present, even when empty.

## Example output

Illustrative comparison output:

```text
                 Feature State Comparison
 Feature ID       Development       Production       Status
       101          Enabled           Enabled        Matching
       202          Enabled           Disabled       Different
       303          Missing           Disabled       Missing in Development
       404          Enabled           Missing        Missing in Production

 Total features                  4
 Matching                        1
 Different                       1
 Missing in Development          1
 Missing in Production           1
```

Table spacing and terminal styling can vary. When both environments are empty,
the CLI reports that no feature states exist and still prints a zeroed summary.

## Security and API behavior

- The client reads persisted feature states from
  `/api/v1/environments/{environment_api_key}/featurestates/`.
- Requests use the Management API key in the `Authorization: Api-Key` header.
  The selected environment SDK key is URL-encoded in the endpoint path.
- The client issues `GET` requests only. It does not create, update, delete,
  promote, or roll back flags.
- Redirects are not followed. Pagination links are restricted to the same
  origin and endpoint path. Repeated pagination pages are rejected.
- Responses are validated before comparison. Unsafe or invalid responses
  produce a safe client error that does not echo credentials or raw payloads.
- Configuration stores credentials as secret values. CLI errors avoid printing
  them.
- Use HTTPS for remote Flagsmith instances. Treat the Management API key and
  environment SDK keys as secrets.

## Current limitations

The current CLI is a read-only comparison of persisted environment-default
`enabled` values. It does not:

- Evaluate flags for a user, identity, request, or runtime context
- Include identity-specific or segment-based overrides in the comparison
- Compare remote-config values, multivariate variants, or full runtime
  evaluation
- Promote or roll back features
- Provide a dashboard
- Support GitOps automation
- Compare arbitrary environment pairs (only Development then Production)

## Development and testing

Install the development extra as shown in [Installation](#installation), then
run:

```bash
.venv/bin/python -m pytest
```

The current test suite contains **254 passing automated tests** covering models,
configuration, the Flagsmith client, pagination, comparison semantics, CLI
behavior, JSON output, strict validation, and policy-based validation.
Tests use deterministic fixtures and mocked HTTP/client behavior rather than
real API credentials or a local Flagsmith server.

## Continuous integration

A GitHub Actions workflow (`.github/workflows/ci.yml`) runs the full test suite
automatically on every push to `main` and on every pull request targeting
`main`. The workflow uses `ubuntu-latest` with Python 3.12, installs the package
and its development dependencies with `pip install -e ".[dev]"`, and executes
the tests with `python -m pytest -v`. The workflow runs with read-only
repository permissions.

The workflow configuration is included in the repository, but its
execution on GitHub has not yet been independently verified. Once a push or pull
request triggers it, the status will be visible at:

<https://github.com/Kunal27N/flagops/actions/workflows/ci.yml>

## Roadmap

Planned directions, not implemented functionality:

- Expand comparison coverage beyond persisted environment-default enablement
- Explore guarded, auditable promotion and rollback workflows
- Explore a dashboard for viewing environment state
- Investigate runtime evaluation reporting with explicit identity and segment
  context

None of these items is available in the current CLI.

## License

License selection is pending. No license has been selected yet.
