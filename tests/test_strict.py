"""Tests for --fail-on-diff strict validation mode (Phase 3)."""

import json
from collections.abc import Callable
from typing import Any
from unittest.mock import MagicMock

import pytest
from typer.testing import CliRunner

from flagops.cli import app
from flagops.client import FlagsmithClientError
from flagops.diff import ComparisonError
from flagops.models import FeatureState


runner = CliRunner()


def _configure_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FLAGSMITH_API_KEY", "test-mgmt-key")
    monkeypatch.setenv("FLAGOPS_ENVIRONMENT_DEVELOPMENT_KEY", "test-dev-key")
    monkeypatch.setenv("FLAGOPS_ENVIRONMENT_PRODUCTION_KEY", "test-prod-key")
    monkeypatch.delenv("FLAGOPS_BASE_URL", raising=False)


def _state(
    feature_state_payload: Callable[..., dict[str, Any]],
    feature_id: int,
    enabled: bool,
) -> FeatureState:
    return FeatureState.model_validate(
        feature_state_payload(id=feature_id + 100, feature=feature_id, enabled=enabled)
    )


def _mock_client(
    monkeypatch: pytest.MonkeyPatch,
    development_states: list[FeatureState],
    production_states: list[FeatureState],
) -> MagicMock:
    client = MagicMock()
    client.__enter__.return_value = client
    client.__exit__.return_value = False

    def get_feature_states(alias: str) -> list[FeatureState]:
        return development_states if alias == "development" else production_states

    client.get_feature_states.side_effect = get_feature_states
    client_class = MagicMock(return_value=client)
    monkeypatch.setattr("flagops.cli.FlagsmithClient", client_class)
    return client


# ---------------------------------------------------------------------------
# Exit code tests
# ---------------------------------------------------------------------------


def test_strict_no_differences_exits_zero(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    """All features matching: --fail-on-diff exits 0."""

    _configure_environment(monkeypatch)
    state = [_state(feature_state_payload, 1, True)]
    _mock_client(monkeypatch, state, state)

    result = runner.invoke(app, ["diff", "development", "production", "--fail-on-diff"])

    assert result.exit_code == 0


def test_strict_different_enabled_state_exits_two(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    """Differing enabled state: --fail-on-diff exits 2."""

    _configure_environment(monkeypatch)
    dev = [_state(feature_state_payload, 1, True)]
    prod = [_state(feature_state_payload, 1, False)]
    _mock_client(monkeypatch, dev, prod)

    result = runner.invoke(app, ["diff", "development", "production", "--fail-on-diff"])

    assert result.exit_code == 2


def test_strict_missing_in_development_exits_two(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    """Feature missing from development: --fail-on-diff exits 2."""

    _configure_environment(monkeypatch)
    prod = [_state(feature_state_payload, 5, True)]
    _mock_client(monkeypatch, [], prod)

    result = runner.invoke(app, ["diff", "development", "production", "--fail-on-diff"])

    assert result.exit_code == 2


def test_strict_missing_in_production_exits_two(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    """Feature missing from production: --fail-on-diff exits 2."""

    _configure_environment(monkeypatch)
    dev = [_state(feature_state_payload, 5, True)]
    _mock_client(monkeypatch, dev, [])

    result = runner.invoke(app, ["diff", "development", "production", "--fail-on-diff"])

    assert result.exit_code == 2


def test_strict_api_error_exits_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """API error in strict mode must exit 1, not 2."""

    _configure_environment(monkeypatch)
    client = MagicMock()
    client.__enter__.return_value = client
    client.__exit__.return_value = False
    client.get_feature_states.side_effect = FlagsmithClientError("connection failed")
    monkeypatch.setattr("flagops.cli.FlagsmithClient", MagicMock(return_value=client))

    result = runner.invoke(app, ["diff", "development", "production", "--fail-on-diff"])

    assert result.exit_code == 1


def test_strict_comparison_error_exits_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Comparison error in strict mode must exit 1, not 2."""

    _configure_environment(monkeypatch)
    _mock_client(monkeypatch, [], [])
    monkeypatch.setattr(
        "flagops.cli.compare_feature_states",
        MagicMock(side_effect=ComparisonError("duplicate feature")),
    )

    result = runner.invoke(app, ["diff", "development", "production", "--fail-on-diff"])

    assert result.exit_code == 1


def test_strict_configuration_error_exits_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing config in strict mode must exit 1."""

    monkeypatch.delenv("FLAGSMITH_API_KEY", raising=False)
    monkeypatch.setenv("FLAGOPS_ENVIRONMENT_DEVELOPMENT_KEY", "dev-key")
    monkeypatch.setenv("FLAGOPS_ENVIRONMENT_PRODUCTION_KEY", "prod-key")
    monkeypatch.delenv("FLAGOPS_BASE_URL", raising=False)

    result = runner.invoke(app, ["diff", "development", "production", "--fail-on-diff"])

    assert result.exit_code == 1


def test_strict_empty_environments_exit_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both environments empty: no differences, so exit 0 in strict mode."""

    _configure_environment(monkeypatch)
    _mock_client(monkeypatch, [], [])

    result = runner.invoke(app, ["diff", "development", "production", "--fail-on-diff"])

    assert result.exit_code == 0


def test_strict_multiple_differences_exits_two(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    """Multiple difference types: still exits 2."""

    _configure_environment(monkeypatch)
    dev = [
        _state(feature_state_payload, 10, True),
        _state(feature_state_payload, 20, True),
    ]
    prod = [
        _state(feature_state_payload, 10, False),
        _state(feature_state_payload, 30, True),
    ]
    _mock_client(monkeypatch, dev, prod)

    result = runner.invoke(app, ["diff", "development", "production", "--fail-on-diff"])

    assert result.exit_code == 2


# ---------------------------------------------------------------------------
# Default mode exit codes are unchanged
# ---------------------------------------------------------------------------


def test_default_mode_different_state_still_exits_zero(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    """Backward-compat: default comparison mode exits 0 even with differences."""

    _configure_environment(monkeypatch)
    dev = [_state(feature_state_payload, 1, True)]
    prod = [_state(feature_state_payload, 1, False)]
    _mock_client(monkeypatch, dev, prod)

    result = runner.invoke(app, ["diff", "development", "production"])

    assert result.exit_code == 0


def test_default_mode_missing_in_production_still_exits_zero(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    """Backward-compat: default mode exits 0 when features are missing."""

    _configure_environment(monkeypatch)
    dev = [_state(feature_state_payload, 1, True)]
    _mock_client(monkeypatch, dev, [])

    result = runner.invoke(app, ["diff", "development", "production"])

    assert result.exit_code == 0


# ---------------------------------------------------------------------------
# Strict mode output content
# ---------------------------------------------------------------------------


def test_strict_failure_message_in_table_output(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    """Strict failure shows a human-readable error message in table mode."""

    _configure_environment(monkeypatch)
    dev = [_state(feature_state_payload, 1, True)]
    prod = [_state(feature_state_payload, 1, False)]
    _mock_client(monkeypatch, dev, prod)

    result = runner.invoke(app, ["diff", "development", "production", "--fail-on-diff"])

    assert result.exit_code == 2
    assert "Validation failed" in result.output


def test_strict_success_shows_table(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    """Strict success still shows the comparison table."""

    _configure_environment(monkeypatch)
    state = [_state(feature_state_payload, 42, True)]
    _mock_client(monkeypatch, state, state)

    result = runner.invoke(app, ["diff", "development", "production", "--fail-on-diff"])

    assert result.exit_code == 0
    assert "42" in result.output
    assert "Matching" in result.output


# ---------------------------------------------------------------------------
# Strict + JSON combined
# ---------------------------------------------------------------------------


def test_strict_json_no_differences_exit_zero_reports_passed(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    _configure_environment(monkeypatch)
    state = [_state(feature_state_payload, 1, True)]
    _mock_client(monkeypatch, state, state)

    result = runner.invoke(
        app, ["diff", "development", "production", "--fail-on-diff", "--format", "json"]
    )

    assert result.exit_code == 0
    parsed = json.loads(result.output.strip())
    assert parsed["validation_mode"] == "strict"
    assert parsed["validation_result"] == "passed"
    assert parsed["summary"]["total"] == 1
    assert parsed["summary"]["matching"] == 1


def test_strict_json_with_differences_exit_two_reports_failed(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    _configure_environment(monkeypatch)
    dev = [_state(feature_state_payload, 7, True)]
    prod = [_state(feature_state_payload, 7, False)]
    _mock_client(monkeypatch, dev, prod)

    result = runner.invoke(
        app, ["diff", "development", "production", "--fail-on-diff", "--format", "json"]
    )

    assert result.exit_code == 2
    parsed = json.loads(result.output.strip())
    assert parsed["validation_mode"] == "strict"
    assert parsed["validation_result"] == "failed"
    assert parsed["summary"]["different"] == 1


def test_strict_json_missing_feature_exit_two_reports_failed(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    _configure_environment(monkeypatch)
    dev = [_state(feature_state_payload, 99, True)]
    _mock_client(monkeypatch, dev, [])

    result = runner.invoke(
        app, ["diff", "development", "production", "--fail-on-diff", "--format", "json"]
    )

    assert result.exit_code == 2
    parsed = json.loads(result.output.strip())
    assert parsed["validation_result"] == "failed"
    assert parsed["summary"]["missing_in_production"] == 1


# ---------------------------------------------------------------------------
# Mutual exclusion: --fail-on-diff and --policy
# ---------------------------------------------------------------------------


def test_fail_on_diff_and_policy_are_mutually_exclusive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Combining --fail-on-diff and --policy must exit 1 with an error."""

    _configure_environment(monkeypatch)
    _mock_client(monkeypatch, [], [])

    result = runner.invoke(
        app,
        [
            "diff",
            "development",
            "production",
            "--fail-on-diff",
            "--policy",
            "some-policy.toml",
        ],
    )

    assert result.exit_code == 1
    assert "mutually exclusive" in result.output.lower()
