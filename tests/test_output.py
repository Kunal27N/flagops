"""Tests for JSON output serialization (Phase 2)."""

import json
from collections.abc import Callable
from typing import Any
from unittest.mock import MagicMock

import pytest
from typer.testing import CliRunner

from flagops import __version__
from flagops.cli import app
from flagops.diff import (
    ComparisonStatus,
    DiffResult,
    FeatureStateComparison,
    compare_feature_states,
)
from flagops.models import FeatureState
from flagops.output import (
    JSON_SCHEMA_VERSION,
    build_json_output,
    serialise_json_output,
    _enabled_to_state,
)


runner = CliRunner()


# ---------------------------------------------------------------------------
# Helpers shared with test_cli.py style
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


def _make_result(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> DiffResult:
    development = [
        _state(feature_state_payload, 10, True),
        _state(feature_state_payload, 20, True),
        _state(feature_state_payload, 40, False),
    ]
    production = [
        _state(feature_state_payload, 10, True),
        _state(feature_state_payload, 20, False),
        _state(feature_state_payload, 30, True),
    ]
    return compare_feature_states(development, production)


# ---------------------------------------------------------------------------
# output.py unit tests
# ---------------------------------------------------------------------------


def test_build_json_output_schema_version(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    result = _make_result(feature_state_payload)
    data = build_json_output(result, source="development", target="production", validation_mode="comparison")
    assert data["schema_version"] == JSON_SCHEMA_VERSION


def test_build_json_output_contains_flagops_version(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    result = _make_result(feature_state_payload)
    data = build_json_output(result, source="development", target="production", validation_mode="comparison")
    assert data["flagops_version"] == __version__


def test_build_json_output_source_and_target(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    result = _make_result(feature_state_payload)
    data = build_json_output(result, source="development", target="production", validation_mode="comparison")
    assert data["source"] == "development"
    assert data["target"] == "production"


def test_build_json_output_validation_mode_comparison(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    result = _make_result(feature_state_payload)
    data = build_json_output(result, source="development", target="production", validation_mode="comparison")
    assert data["validation_mode"] == "comparison"
    assert "validation_result" not in data


def test_build_json_output_validation_mode_strict_passed(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    dev = [_state(feature_state_payload, 1, True)]
    prod = [_state(feature_state_payload, 1, True)]
    result = compare_feature_states(dev, prod)
    data = build_json_output(
        result, source="development", target="production",
        validation_mode="strict", validation_result="passed"
    )
    assert data["validation_mode"] == "strict"
    assert data["validation_result"] == "passed"


def test_build_json_output_validation_mode_strict_failed(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    dev = [_state(feature_state_payload, 1, True)]
    prod = [_state(feature_state_payload, 1, False)]
    result = compare_feature_states(dev, prod)
    data = build_json_output(
        result, source="development", target="production",
        validation_mode="strict", validation_result="failed"
    )
    assert data["validation_result"] == "failed"


def test_build_json_output_summary_counts(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    result = _make_result(feature_state_payload)
    data = build_json_output(result, source="development", target="production", validation_mode="comparison")
    summary = data["summary"]
    assert summary["total"] == 4
    assert summary["matching"] == 1
    assert summary["different"] == 1
    assert summary["missing_in_development"] == 1
    assert summary["missing_in_production"] == 1


def test_build_json_output_comparisons_contain_feature_ids(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    result = _make_result(feature_state_payload)
    data = build_json_output(result, source="development", target="production", validation_mode="comparison")
    ids = [c["feature_id"] for c in data["comparisons"]]
    assert ids == [10, 20, 30, 40]


def test_build_json_output_comparisons_contain_states(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    result = _make_result(feature_state_payload)
    data = build_json_output(result, source="development", target="production", validation_mode="comparison")
    by_id = {c["feature_id"]: c for c in data["comparisons"]}

    assert by_id[10]["development"] == "enabled"
    assert by_id[10]["production"] == "enabled"
    assert by_id[10]["status"] == "matching"

    assert by_id[20]["development"] == "enabled"
    assert by_id[20]["production"] == "disabled"
    assert by_id[20]["status"] == "different"

    assert by_id[30]["development"] == "missing"
    assert by_id[30]["production"] == "enabled"
    assert by_id[30]["status"] == "missing_in_development"

    assert by_id[40]["development"] == "disabled"
    assert by_id[40]["production"] == "missing"
    assert by_id[40]["status"] == "missing_in_production"


def test_build_json_output_comparisons_statuses_match_enum_values(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    result = _make_result(feature_state_payload)
    data = build_json_output(result, source="development", target="production", validation_mode="comparison")
    valid_statuses = {s.value for s in ComparisonStatus}
    for comparison in data["comparisons"]:
        assert comparison["status"] in valid_statuses


def test_build_json_output_requires_validation_result_in_strict_mode(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    result = _make_result(feature_state_payload)
    with pytest.raises(ValueError, match="validation_result is required"):
        build_json_output(
            result, source="development", target="production",
            validation_mode="strict"
        )


def test_build_json_output_disallows_validation_result_in_comparison_mode(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    result = _make_result(feature_state_payload)
    with pytest.raises(ValueError, match="validation_result must be None"):
        build_json_output(
            result, source="development", target="production",
            validation_mode="comparison", validation_result="passed"
        )


def test_serialise_json_output_produces_valid_json(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    result = _make_result(feature_state_payload)
    data = build_json_output(result, source="development", target="production", validation_mode="comparison")
    raw = serialise_json_output(data)
    parsed = json.loads(raw)
    assert parsed == data


def test_serialise_json_output_has_no_trailing_whitespace(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    result = _make_result(feature_state_payload)
    data = build_json_output(result, source="development", target="production", validation_mode="comparison")
    raw = serialise_json_output(data)
    for line in raw.splitlines():
        assert line == line.rstrip()


def test_enabled_to_state_values() -> None:
    assert _enabled_to_state(True) == "enabled"
    assert _enabled_to_state(False) == "disabled"
    assert _enabled_to_state(None) == "missing"


# ---------------------------------------------------------------------------
# CLI --format json tests (comparison mode)
# ---------------------------------------------------------------------------


def test_format_json_comparison_mode_exit_zero(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    _configure_environment(monkeypatch)
    dev = [_state(feature_state_payload, 1, True)]
    prod = [_state(feature_state_payload, 1, True)]
    _mock_client(monkeypatch, dev, prod)

    result = runner.invoke(app, ["diff", "development", "production", "--format", "json"])

    assert result.exit_code == 0
    parsed = json.loads(result.output.strip())
    assert parsed["schema_version"] == JSON_SCHEMA_VERSION
    assert parsed["validation_mode"] == "comparison"
    assert "validation_result" not in parsed


def test_format_json_comparison_mode_has_no_rich_markup(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    _configure_environment(monkeypatch)
    dev = [_state(feature_state_payload, 1, True)]
    prod = [_state(feature_state_payload, 1, False)]
    _mock_client(monkeypatch, dev, prod)

    result = runner.invoke(app, ["diff", "development", "production", "--format", "json"])

    assert result.exit_code == 0
    output = result.output.strip()
    # Must be pure JSON — no Rich markup, no banner lines
    parsed = json.loads(output)
    assert isinstance(parsed, dict)
    # The whole stdout must be valid JSON (single object, no extra text)
    assert json.dumps(parsed, separators=(",", ":"), sort_keys=False) == output


def test_format_json_comparison_mode_correct_summary(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    _configure_environment(monkeypatch)
    development = [
        _state(feature_state_payload, 10, True),
        _state(feature_state_payload, 20, True),
        _state(feature_state_payload, 40, False),
    ]
    production = [
        _state(feature_state_payload, 10, True),
        _state(feature_state_payload, 20, False),
        _state(feature_state_payload, 30, True),
    ]
    _mock_client(monkeypatch, development, production)

    result = runner.invoke(app, ["diff", "development", "production", "--format", "json"])

    assert result.exit_code == 0
    parsed = json.loads(result.output.strip())
    assert parsed["summary"]["total"] == 4
    assert parsed["summary"]["matching"] == 1
    assert parsed["summary"]["different"] == 1
    assert parsed["summary"]["missing_in_development"] == 1
    assert parsed["summary"]["missing_in_production"] == 1


def test_format_json_different_states_are_reported_correctly(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    _configure_environment(monkeypatch)
    dev = [_state(feature_state_payload, 99, True)]
    prod = [_state(feature_state_payload, 99, False)]
    _mock_client(monkeypatch, dev, prod)

    result = runner.invoke(app, ["diff", "development", "production", "--format", "json"])

    assert result.exit_code == 0
    parsed = json.loads(result.output.strip())
    comparison = parsed["comparisons"][0]
    assert comparison["feature_id"] == 99
    assert comparison["development"] == "enabled"
    assert comparison["production"] == "disabled"
    assert comparison["status"] == "different"


def test_format_json_empty_environments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_environment(monkeypatch)
    _mock_client(monkeypatch, [], [])

    result = runner.invoke(app, ["diff", "development", "production", "--format", "json"])

    assert result.exit_code == 0
    parsed = json.loads(result.output.strip())
    assert parsed["summary"]["total"] == 0
    assert parsed["comparisons"] == []


def test_format_table_is_default_and_shows_rich_output(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    _configure_environment(monkeypatch)
    state = [_state(feature_state_payload, 7, True)]
    _mock_client(monkeypatch, state, state)

    result = runner.invoke(app, ["diff", "development", "production"])

    assert result.exit_code == 0
    # Table output should contain feature ID and human-readable labels
    assert "7" in result.output
    assert "Matching" in result.output
    # Must not be JSON
    with pytest.raises((json.JSONDecodeError, ValueError)):
        json.loads(result.output.strip())


def test_invalid_format_option_exits_with_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_environment(monkeypatch)
    _mock_client(monkeypatch, [], [])

    result = runner.invoke(app, ["diff", "development", "production", "--format", "xml"])

    assert result.exit_code == 1


# ---------------------------------------------------------------------------
# CLI --format json in strict mode (Phase 3 preview)
# ---------------------------------------------------------------------------


def test_format_json_strict_mode_no_diffs_exit_zero(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    _configure_environment(monkeypatch)
    state = [_state(feature_state_payload, 5, True)]
    _mock_client(monkeypatch, state, state)

    result = runner.invoke(
        app, ["diff", "development", "production", "--fail-on-diff", "--format", "json"]
    )

    assert result.exit_code == 0
    parsed = json.loads(result.output.strip())
    assert parsed["validation_mode"] == "strict"
    assert parsed["validation_result"] == "passed"


def test_format_json_strict_mode_with_diffs_exit_two(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    _configure_environment(monkeypatch)
    dev = [_state(feature_state_payload, 5, True)]
    prod = [_state(feature_state_payload, 5, False)]
    _mock_client(monkeypatch, dev, prod)

    result = runner.invoke(
        app, ["diff", "development", "production", "--fail-on-diff", "--format", "json"]
    )

    assert result.exit_code == 2
    parsed = json.loads(result.output.strip())
    assert parsed["validation_mode"] == "strict"
    assert parsed["validation_result"] == "failed"
