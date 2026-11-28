"""Tests for TOML-based policy validation (Phase 4)."""

import json
import textwrap
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from typer.testing import CliRunner

from flagops.cli import app
from flagops.diff import compare_feature_states
from flagops.models import FeatureState
from flagops.policy import (
    PolicyConfig,
    PolicyError,
    PolicyOutcome,
    PolicyRule,
    load_policy,
    validate_against_policy,
)


runner = CliRunner()


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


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
) -> None:
    client = MagicMock()
    client.__enter__.return_value = client
    client.__exit__.return_value = False

    def get_feature_states(alias: str) -> list[FeatureState]:
        return development_states if alias == "development" else production_states

    client.get_feature_states.side_effect = get_feature_states
    monkeypatch.setattr("flagops.cli.FlagsmithClient", MagicMock(return_value=client))


def _write_policy(tmp_path: Path, content: str) -> str:
    path = tmp_path / "policy.toml"
    path.write_text(textwrap.dedent(content), encoding="utf-8")
    return str(path)


# ---------------------------------------------------------------------------
# load_policy — valid cases
# ---------------------------------------------------------------------------


def test_load_policy_valid_single_rule(tmp_path: Path) -> None:
    path = _write_policy(
        tmp_path,
        """
        version = 1

        [[expected_differences]]
        feature_id = 101
        development = "enabled"
        production = "disabled"
        reason = "Beta restricted to development"
        """,
    )

    config = load_policy(path)

    assert config.version == 1
    assert len(config.rules) == 1
    rule = config.rules[0]
    assert rule.feature_id == 101
    assert rule.development == "enabled"
    assert rule.production == "disabled"
    assert rule.reason == "Beta restricted to development"


def test_load_policy_valid_multiple_rules(tmp_path: Path) -> None:
    path = _write_policy(
        tmp_path,
        """
        version = 1

        [[expected_differences]]
        feature_id = 101
        development = "enabled"
        production = "disabled"
        reason = "Beta"

        [[expected_differences]]
        feature_id = 205
        development = "enabled"
        production = "missing"
        reason = "Not in production yet"
        """,
    )

    config = load_policy(path)

    assert len(config.rules) == 2
    assert config.rules[0].feature_id == 101
    assert config.rules[1].feature_id == 205


def test_load_policy_empty_expected_differences(tmp_path: Path) -> None:
    path = _write_policy(tmp_path, "version = 1\n")

    config = load_policy(path)

    assert config.version == 1
    assert config.rules == ()


def test_load_policy_all_valid_state_combinations(tmp_path: Path) -> None:
    path = _write_policy(
        tmp_path,
        """
        version = 1

        [[expected_differences]]
        feature_id = 1
        development = "enabled"
        production = "disabled"
        reason = "r1"

        [[expected_differences]]
        feature_id = 2
        development = "disabled"
        production = "enabled"
        reason = "r2"

        [[expected_differences]]
        feature_id = 3
        development = "enabled"
        production = "missing"
        reason = "r3"

        [[expected_differences]]
        feature_id = 4
        development = "missing"
        production = "enabled"
        reason = "r4"
        """,
    )

    config = load_policy(path)

    assert len(config.rules) == 4


# ---------------------------------------------------------------------------
# load_policy — file errors
# ---------------------------------------------------------------------------


def test_load_policy_missing_file_raises_policy_error() -> None:
    with pytest.raises(PolicyError, match="not found"):
        load_policy("/nonexistent/path/policy.toml")


def test_load_policy_invalid_toml_raises_policy_error(tmp_path: Path) -> None:
    path = tmp_path / "bad.toml"
    path.write_text("version = [unclosed", encoding="utf-8")

    with pytest.raises(PolicyError, match="not valid TOML"):
        load_policy(str(path))


# ---------------------------------------------------------------------------
# load_policy — version validation
# ---------------------------------------------------------------------------


def test_load_policy_missing_version_raises_policy_error(tmp_path: Path) -> None:
    path = _write_policy(tmp_path, "")
    with pytest.raises(PolicyError, match="version"):
        load_policy(path)


def test_load_policy_unsupported_version_raises_policy_error(tmp_path: Path) -> None:
    path = _write_policy(tmp_path, "version = 99\n")
    with pytest.raises(PolicyError, match="Unsupported policy version"):
        load_policy(path)


def test_load_policy_non_integer_version_raises_policy_error(tmp_path: Path) -> None:
    path = _write_policy(tmp_path, 'version = "1"\n')
    with pytest.raises(PolicyError, match="version"):
        load_policy(path)


# ---------------------------------------------------------------------------
# load_policy — unknown fields
# ---------------------------------------------------------------------------


def test_load_policy_unknown_top_level_field_raises_policy_error(tmp_path: Path) -> None:
    path = _write_policy(
        tmp_path,
        """
        version = 1
        unknown_field = "oops"
        """,
    )
    with pytest.raises(PolicyError, match="Unknown fields"):
        load_policy(path)


def test_load_policy_unknown_rule_field_raises_policy_error(tmp_path: Path) -> None:
    path = _write_policy(
        tmp_path,
        """
        version = 1

        [[expected_differences]]
        feature_id = 1
        development = "enabled"
        production = "disabled"
        reason = "ok"
        unknown_rule_field = "oops"
        """,
    )
    with pytest.raises(PolicyError, match="Unknown fields"):
        load_policy(path)


# ---------------------------------------------------------------------------
# load_policy — rule field validation
# ---------------------------------------------------------------------------


def test_load_policy_missing_feature_id_raises_policy_error(tmp_path: Path) -> None:
    path = _write_policy(
        tmp_path,
        """
        version = 1

        [[expected_differences]]
        development = "enabled"
        production = "disabled"
        reason = "r"
        """,
    )
    with pytest.raises(PolicyError, match="feature_id"):
        load_policy(path)


def test_load_policy_zero_feature_id_raises_policy_error(tmp_path: Path) -> None:
    path = _write_policy(
        tmp_path,
        """
        version = 1

        [[expected_differences]]
        feature_id = 0
        development = "enabled"
        production = "disabled"
        reason = "r"
        """,
    )
    with pytest.raises(PolicyError, match="positive integer"):
        load_policy(path)


def test_load_policy_negative_feature_id_raises_policy_error(tmp_path: Path) -> None:
    path = _write_policy(
        tmp_path,
        """
        version = 1

        [[expected_differences]]
        feature_id = -5
        development = "enabled"
        production = "disabled"
        reason = "r"
        """,
    )
    with pytest.raises(PolicyError, match="positive integer"):
        load_policy(path)


def test_load_policy_duplicate_feature_id_raises_policy_error(tmp_path: Path) -> None:
    path = _write_policy(
        tmp_path,
        """
        version = 1

        [[expected_differences]]
        feature_id = 1
        development = "enabled"
        production = "disabled"
        reason = "first"

        [[expected_differences]]
        feature_id = 1
        development = "disabled"
        production = "enabled"
        reason = "second"
        """,
    )
    with pytest.raises(PolicyError, match="Duplicate policy rule"):
        load_policy(path)


@pytest.mark.parametrize(
    "state_field",
    ["development", "production"],
)
def test_load_policy_invalid_state_value_raises_policy_error(
    tmp_path: Path, state_field: str
) -> None:
    toml_content = f"""
    version = 1

    [[expected_differences]]
    feature_id = 1
    development = "enabled"
    production = "disabled"
    reason = "r"
    """
    # Replace the targeted field with an invalid value.
    toml_content = toml_content.replace(f'{state_field} = "enabled"', f'{state_field} = "unknown"')
    toml_content = toml_content.replace(f'{state_field} = "disabled"', f'{state_field} = "unknown"')
    path = _write_policy(tmp_path, toml_content)
    with pytest.raises(PolicyError):
        load_policy(path)


def test_load_policy_empty_reason_raises_policy_error(tmp_path: Path) -> None:
    path = _write_policy(
        tmp_path,
        """
        version = 1

        [[expected_differences]]
        feature_id = 1
        development = "enabled"
        production = "disabled"
        reason = "   "
        """,
    )
    with pytest.raises(PolicyError, match="reason"):
        load_policy(path)


def test_load_policy_missing_reason_raises_policy_error(tmp_path: Path) -> None:
    path = _write_policy(
        tmp_path,
        """
        version = 1

        [[expected_differences]]
        feature_id = 1
        development = "enabled"
        production = "disabled"
        """,
    )
    with pytest.raises(PolicyError, match="reason"):
        load_policy(path)


def test_load_policy_missing_development_raises_policy_error(tmp_path: Path) -> None:
    path = _write_policy(
        tmp_path,
        """
        version = 1

        [[expected_differences]]
        feature_id = 1
        production = "disabled"
        reason = "r"
        """,
    )
    with pytest.raises(PolicyError, match="development"):
        load_policy(path)


def test_load_policy_missing_production_raises_policy_error(tmp_path: Path) -> None:
    path = _write_policy(
        tmp_path,
        """
        version = 1

        [[expected_differences]]
        feature_id = 1
        development = "enabled"
        reason = "r"
        """,
    )
    with pytest.raises(PolicyError, match="production"):
        load_policy(path)


# ---------------------------------------------------------------------------
# validate_against_policy — engine tests
# ---------------------------------------------------------------------------


def test_policy_validation_passes_when_all_differences_are_accepted(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    dev = [_state(feature_state_payload, 101, True)]
    prod = [_state(feature_state_payload, 101, False)]
    result = compare_feature_states(dev, prod)

    config = PolicyConfig(
        version=1,
        rules=(
            PolicyRule(
                feature_id=101,
                development="enabled",
                production="disabled",
                reason="Beta",
            ),
        ),
    )

    outcome = validate_against_policy(result, config)

    assert outcome.passed is True
    assert outcome.unexpected_difference_ids == frozenset()
    assert outcome.stale_rule_ids == frozenset()


def test_policy_validation_fails_on_unexpected_difference(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    dev = [_state(feature_state_payload, 50, True)]
    prod = [_state(feature_state_payload, 50, False)]
    result = compare_feature_states(dev, prod)

    config = PolicyConfig(version=1, rules=())

    outcome = validate_against_policy(result, config)

    assert outcome.passed is False
    assert 50 in outcome.unexpected_difference_ids


def test_policy_validation_fails_on_stale_rule(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    dev = [_state(feature_state_payload, 1, True)]
    prod = [_state(feature_state_payload, 1, True)]
    result = compare_feature_states(dev, prod)

    config = PolicyConfig(
        version=1,
        rules=(
            PolicyRule(
                feature_id=1,
                development="enabled",
                production="disabled",
                reason="No longer different",
            ),
        ),
    )

    outcome = validate_against_policy(result, config)

    assert outcome.passed is False
    assert 1 in outcome.stale_rule_ids


def test_policy_validation_fails_when_rule_states_do_not_match_actual(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    """Rule says enabled/disabled but actual is disabled/enabled."""

    dev = [_state(feature_state_payload, 10, False)]
    prod = [_state(feature_state_payload, 10, True)]
    result = compare_feature_states(dev, prod)

    config = PolicyConfig(
        version=1,
        rules=(
            PolicyRule(
                feature_id=10,
                development="enabled",   # actual is "disabled"
                production="disabled",   # actual is "enabled"
                reason="Wrong direction",
            ),
        ),
    )

    outcome = validate_against_policy(result, config)

    assert outcome.passed is False
    assert 10 in outcome.unexpected_difference_ids


def test_policy_validation_accepts_missing_in_development(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    prod = [_state(feature_state_payload, 20, True)]
    result = compare_feature_states([], prod)

    config = PolicyConfig(
        version=1,
        rules=(
            PolicyRule(
                feature_id=20,
                development="missing",
                production="enabled",
                reason="Not deployed to dev yet",
            ),
        ),
    )

    outcome = validate_against_policy(result, config)

    assert outcome.passed is True


def test_policy_validation_accepts_missing_in_production(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    dev = [_state(feature_state_payload, 30, True)]
    result = compare_feature_states(dev, [])

    config = PolicyConfig(
        version=1,
        rules=(
            PolicyRule(
                feature_id=30,
                development="enabled",
                production="missing",
                reason="Canary in dev only",
            ),
        ),
    )

    outcome = validate_against_policy(result, config)

    assert outcome.passed is True


def test_policy_validation_matching_features_do_not_require_rules(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    """Matching features must not be counted as stale or unexpected."""

    dev = [_state(feature_state_payload, 1, True)]
    prod = [_state(feature_state_payload, 1, True)]
    result = compare_feature_states(dev, prod)

    config = PolicyConfig(version=1, rules=())

    outcome = validate_against_policy(result, config)

    assert outcome.passed is True


def test_policy_validation_mixed_outcome(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    """One accepted difference, one unexpected, one stale rule."""

    dev = [
        _state(feature_state_payload, 101, True),
        _state(feature_state_payload, 202, True),
    ]
    prod = [
        _state(feature_state_payload, 101, False),
    ]
    # 101: different (accepted), 202: missing_in_production (unexpected)
    result = compare_feature_states(dev, prod)

    config = PolicyConfig(
        version=1,
        rules=(
            PolicyRule(
                feature_id=101,
                development="enabled",
                production="disabled",
                reason="Beta",
            ),
            PolicyRule(
                feature_id=999,  # stale — does not correspond to any actual difference
                development="enabled",
                production="disabled",
                reason="Old rule",
            ),
        ),
    )

    outcome = validate_against_policy(result, config)

    assert outcome.passed is False
    assert 202 in outcome.unexpected_difference_ids
    assert 999 in outcome.stale_rule_ids
    assert 101 not in outcome.unexpected_difference_ids
    assert 101 not in outcome.stale_rule_ids


# ---------------------------------------------------------------------------
# CLI --policy integration tests
# ---------------------------------------------------------------------------


def test_cli_policy_all_differences_accepted_exit_zero(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
    tmp_path: Path,
) -> None:
    _configure_environment(monkeypatch)
    dev = [_state(feature_state_payload, 101, True)]
    prod = [_state(feature_state_payload, 101, False)]
    _mock_client(monkeypatch, dev, prod)

    policy_path = _write_policy(
        tmp_path,
        """
        version = 1

        [[expected_differences]]
        feature_id = 101
        development = "enabled"
        production = "disabled"
        reason = "Beta"
        """,
    )

    result = runner.invoke(
        app, ["diff", "development", "production", "--policy", policy_path]
    )

    assert result.exit_code == 0


def test_cli_policy_unexpected_difference_exits_two(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
    tmp_path: Path,
) -> None:
    _configure_environment(monkeypatch)
    dev = [_state(feature_state_payload, 50, True)]
    prod = [_state(feature_state_payload, 50, False)]
    _mock_client(monkeypatch, dev, prod)

    policy_path = _write_policy(tmp_path, "version = 1\n")

    result = runner.invoke(
        app, ["diff", "development", "production", "--policy", policy_path]
    )

    assert result.exit_code == 2


def test_cli_policy_stale_rule_exits_two(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
    tmp_path: Path,
) -> None:
    _configure_environment(monkeypatch)
    state = [_state(feature_state_payload, 1, True)]
    _mock_client(monkeypatch, state, state)

    policy_path = _write_policy(
        tmp_path,
        """
        version = 1

        [[expected_differences]]
        feature_id = 1
        development = "enabled"
        production = "disabled"
        reason = "Now matching — this rule is stale"
        """,
    )

    result = runner.invoke(
        app, ["diff", "development", "production", "--policy", policy_path]
    )

    assert result.exit_code == 2


def test_cli_policy_missing_file_exits_one(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    _configure_environment(monkeypatch)
    _mock_client(monkeypatch, [], [])

    result = runner.invoke(
        app,
        ["diff", "development", "production", "--policy", "/nonexistent/policy.toml"],
    )

    assert result.exit_code == 1
    assert "Policy error" in result.output


def test_cli_policy_invalid_toml_exits_one(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
    tmp_path: Path,
) -> None:
    _configure_environment(monkeypatch)
    _mock_client(monkeypatch, [], [])

    bad_path = tmp_path / "bad.toml"
    bad_path.write_text("version = [unclosed", encoding="utf-8")

    result = runner.invoke(
        app, ["diff", "development", "production", "--policy", str(bad_path)]
    )

    assert result.exit_code == 1


def test_cli_policy_api_error_exits_one(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
    tmp_path: Path,
) -> None:
    _configure_environment(monkeypatch)
    from flagops.client import FlagsmithClientError

    client = MagicMock()
    client.__enter__.return_value = client
    client.__exit__.return_value = False
    client.get_feature_states.side_effect = FlagsmithClientError("timeout")
    monkeypatch.setattr("flagops.cli.FlagsmithClient", MagicMock(return_value=client))

    policy_path = _write_policy(tmp_path, "version = 1\n")

    result = runner.invoke(
        app, ["diff", "development", "production", "--policy", policy_path]
    )

    assert result.exit_code == 1


# ---------------------------------------------------------------------------
# CLI --policy + --format json
# ---------------------------------------------------------------------------


def test_cli_policy_json_all_accepted_exit_zero(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
    tmp_path: Path,
) -> None:
    _configure_environment(monkeypatch)
    dev = [_state(feature_state_payload, 101, True)]
    prod = [_state(feature_state_payload, 101, False)]
    _mock_client(monkeypatch, dev, prod)

    policy_path = _write_policy(
        tmp_path,
        """
        version = 1

        [[expected_differences]]
        feature_id = 101
        development = "enabled"
        production = "disabled"
        reason = "Beta"
        """,
    )

    result = runner.invoke(
        app,
        [
            "diff",
            "development",
            "production",
            "--policy",
            policy_path,
            "--format",
            "json",
        ],
    )

    assert result.exit_code == 0
    parsed = json.loads(result.output.strip())
    assert parsed["validation_mode"] == "policy"
    assert parsed["validation_result"] == "passed"
    assert parsed["summary"]["different"] == 1


def test_cli_policy_json_unexpected_difference_exit_two(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
    tmp_path: Path,
) -> None:
    _configure_environment(monkeypatch)
    dev = [_state(feature_state_payload, 50, True)]
    prod = [_state(feature_state_payload, 50, False)]
    _mock_client(monkeypatch, dev, prod)

    policy_path = _write_policy(tmp_path, "version = 1\n")

    result = runner.invoke(
        app,
        [
            "diff",
            "development",
            "production",
            "--policy",
            policy_path,
            "--format",
            "json",
        ],
    )

    assert result.exit_code == 2
    parsed = json.loads(result.output.strip())
    assert parsed["validation_mode"] == "policy"
    assert parsed["validation_result"] == "failed"
    assert 50 in parsed["unexpected_difference_feature_ids"]


def test_cli_policy_json_stale_rule_exit_two(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
    tmp_path: Path,
) -> None:
    _configure_environment(monkeypatch)
    state = [_state(feature_state_payload, 1, True)]
    _mock_client(monkeypatch, state, state)

    policy_path = _write_policy(
        tmp_path,
        """
        version = 1

        [[expected_differences]]
        feature_id = 1
        development = "enabled"
        production = "disabled"
        reason = "Stale"
        """,
    )

    result = runner.invoke(
        app,
        [
            "diff",
            "development",
            "production",
            "--policy",
            policy_path,
            "--format",
            "json",
        ],
    )

    assert result.exit_code == 2
    parsed = json.loads(result.output.strip())
    assert parsed["validation_result"] == "failed"
    assert 1 in parsed["stale_rule_feature_ids"]


def test_cli_policy_json_output_has_no_rich_markup(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
    tmp_path: Path,
) -> None:
    _configure_environment(monkeypatch)
    # Feature 50 differs but no rule covers it — produces an unexpected difference (exit 2).
    dev = [_state(feature_state_payload, 50, True)]
    prod = [_state(feature_state_payload, 50, False)]
    _mock_client(monkeypatch, dev, prod)

    policy_path = _write_policy(tmp_path, "version = 1\n")

    result = runner.invoke(
        app,
        [
            "diff",
            "development",
            "production",
            "--policy",
            policy_path,
            "--format",
            "json",
        ],
    )

    # Even on failure, stdout must be pure JSON.
    assert result.exit_code == 2
    parsed = json.loads(result.output.strip())
    assert isinstance(parsed, dict)


# ---------------------------------------------------------------------------
# Mutual exclusion is preserved from Phase 3
# ---------------------------------------------------------------------------


def test_policy_and_fail_on_diff_mutually_exclusive(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _configure_environment(monkeypatch)
    _mock_client(monkeypatch, [], [])
    policy_path = _write_policy(tmp_path, "version = 1\n")

    result = runner.invoke(
        app,
        [
            "diff",
            "development",
            "production",
            "--fail-on-diff",
            "--policy",
            policy_path,
        ],
    )

    assert result.exit_code == 1
    assert "mutually exclusive" in result.output.lower()


# ---------------------------------------------------------------------------
# Policy loading before API calls
# ---------------------------------------------------------------------------


def test_invalid_policy_file_does_not_trigger_api_calls(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A missing policy file must exit 1 before any Flagsmith request is made."""

    _configure_environment(monkeypatch)

    # Install a tracking client; if it is ever instantiated we can detect it.
    client_class = MagicMock()
    monkeypatch.setattr("flagops.cli.FlagsmithClient", client_class)

    result = runner.invoke(
        app,
        ["diff", "development", "production", "--policy", "/no/such/file.toml"],
    )

    assert result.exit_code == 1
    assert "Policy error" in result.output
    client_class.assert_not_called()


def test_malformed_toml_policy_does_not_trigger_api_calls(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A TOML parse error must exit 1 before any Flagsmith request is made."""

    _configure_environment(monkeypatch)
    client_class = MagicMock()
    monkeypatch.setattr("flagops.cli.FlagsmithClient", client_class)

    bad_path = tmp_path / "broken.toml"
    bad_path.write_text("version = [unclosed", encoding="utf-8")

    result = runner.invoke(
        app, ["diff", "development", "production", "--policy", str(bad_path)]
    )

    assert result.exit_code == 1
    assert "Policy error" in result.output
    client_class.assert_not_called()


def test_structurally_invalid_policy_does_not_trigger_api_calls(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """An invalid policy structure (bad version) must exit 1 before any API call."""

    _configure_environment(monkeypatch)
    client_class = MagicMock()
    monkeypatch.setattr("flagops.cli.FlagsmithClient", client_class)

    bad_path = _write_policy(tmp_path, "version = 99\n")

    result = runner.invoke(
        app, ["diff", "development", "production", "--policy", bad_path]
    )

    assert result.exit_code == 1
    client_class.assert_not_called()


# ---------------------------------------------------------------------------
# Policy JSON always contains both arrays
# ---------------------------------------------------------------------------


def test_policy_json_passed_always_has_both_empty_arrays(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
    tmp_path: Path,
) -> None:
    """On a clean pass, both ID arrays must be present and empty."""

    _configure_environment(monkeypatch)
    dev = [_state(feature_state_payload, 101, True)]
    prod = [_state(feature_state_payload, 101, False)]
    _mock_client(monkeypatch, dev, prod)

    policy_path = _write_policy(
        tmp_path,
        """
        version = 1

        [[expected_differences]]
        feature_id = 101
        development = "enabled"
        production = "disabled"
        reason = "Beta"
        """,
    )

    result = runner.invoke(
        app,
        ["diff", "development", "production", "--policy", policy_path, "--format", "json"],
    )

    assert result.exit_code == 0
    parsed = json.loads(result.output.strip())
    assert parsed["validation_result"] == "passed"
    assert "stale_rule_feature_ids" in parsed
    assert "unexpected_difference_feature_ids" in parsed
    assert parsed["stale_rule_feature_ids"] == []
    assert parsed["unexpected_difference_feature_ids"] == []


def test_policy_json_failed_unexpected_contains_both_arrays(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
    tmp_path: Path,
) -> None:
    """Failed run with unexpected difference: unexpected IDs populated, stale empty."""

    _configure_environment(monkeypatch)
    dev = [_state(feature_state_payload, 50, True)]
    prod = [_state(feature_state_payload, 50, False)]
    _mock_client(monkeypatch, dev, prod)

    policy_path = _write_policy(tmp_path, "version = 1\n")

    result = runner.invoke(
        app,
        ["diff", "development", "production", "--policy", policy_path, "--format", "json"],
    )

    assert result.exit_code == 2
    parsed = json.loads(result.output.strip())
    assert parsed["validation_result"] == "failed"
    assert "stale_rule_feature_ids" in parsed
    assert "unexpected_difference_feature_ids" in parsed
    assert parsed["stale_rule_feature_ids"] == []
    assert 50 in parsed["unexpected_difference_feature_ids"]


def test_policy_json_failed_stale_contains_both_arrays(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
    tmp_path: Path,
) -> None:
    """Failed run with stale rule: stale IDs populated, unexpected empty."""

    _configure_environment(monkeypatch)
    state = [_state(feature_state_payload, 1, True)]
    _mock_client(monkeypatch, state, state)

    policy_path = _write_policy(
        tmp_path,
        """
        version = 1

        [[expected_differences]]
        feature_id = 1
        development = "enabled"
        production = "disabled"
        reason = "Now matching — stale"
        """,
    )

    result = runner.invoke(
        app,
        ["diff", "development", "production", "--policy", policy_path, "--format", "json"],
    )

    assert result.exit_code == 2
    parsed = json.loads(result.output.strip())
    assert parsed["validation_result"] == "failed"
    assert "stale_rule_feature_ids" in parsed
    assert "unexpected_difference_feature_ids" in parsed
    assert 1 in parsed["stale_rule_feature_ids"]
    assert parsed["unexpected_difference_feature_ids"] == []


def test_policy_json_failed_mixed_both_arrays_populated(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
    tmp_path: Path,
) -> None:
    """Failed run with both stale and unexpected: both arrays populated."""

    _configure_environment(monkeypatch)
    # Feature 50: unexpected difference (no rule).
    # Feature 999: stale rule (matches no actual difference).
    dev = [_state(feature_state_payload, 50, True)]
    prod = [_state(feature_state_payload, 50, False)]
    _mock_client(monkeypatch, dev, prod)

    policy_path = _write_policy(
        tmp_path,
        """
        version = 1

        [[expected_differences]]
        feature_id = 999
        development = "enabled"
        production = "disabled"
        reason = "Old stale rule"
        """,
    )

    result = runner.invoke(
        app,
        ["diff", "development", "production", "--policy", policy_path, "--format", "json"],
    )

    assert result.exit_code == 2
    parsed = json.loads(result.output.strip())
    assert parsed["validation_result"] == "failed"
    assert 50 in parsed["unexpected_difference_feature_ids"]
    assert 999 in parsed["stale_rule_feature_ids"]


def test_policy_json_arrays_are_sorted(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
    tmp_path: Path,
) -> None:
    """Feature ID arrays in JSON output must be in ascending numeric order."""

    _configure_environment(monkeypatch)
    dev = [
        _state(feature_state_payload, 300, True),
        _state(feature_state_payload, 100, True),
        _state(feature_state_payload, 200, True),
    ]
    prod = [
        _state(feature_state_payload, 300, False),
        _state(feature_state_payload, 100, False),
        _state(feature_state_payload, 200, False),
    ]
    _mock_client(monkeypatch, dev, prod)

    policy_path = _write_policy(tmp_path, "version = 1\n")

    result = runner.invoke(
        app,
        ["diff", "development", "production", "--policy", policy_path, "--format", "json"],
    )

    assert result.exit_code == 2
    parsed = json.loads(result.output.strip())
    ids = parsed["unexpected_difference_feature_ids"]
    assert ids == sorted(ids)
