"""Tests for pure environment-default feature-state comparison."""

from collections.abc import Callable
from typing import Any

import pytest

from flagops.diff import (
    ComparisonError,
    ComparisonStatus,
    compare_feature_states,
)
from flagops.models import FeatureState


def _state(
    feature_state_payload: Callable[..., dict[str, Any]],
    feature_id: int,
    enabled: bool,
    **overrides: Any,
) -> FeatureState:
    return FeatureState.model_validate(
        feature_state_payload(
            id=feature_id + 100,
            feature=feature_id,
            enabled=enabled,
            **overrides,
        )
    )


@pytest.mark.parametrize(
    ("development_enabled", "production_enabled", "expected_status"),
    [
        (True, True, ComparisonStatus.MATCHING),
        (False, False, ComparisonStatus.MATCHING),
        (True, False, ComparisonStatus.DIFFERENT),
        (False, True, ComparisonStatus.DIFFERENT),
    ],
)
def test_compares_enabled_states_by_feature_id(
    feature_state_payload: Callable[..., dict[str, Any]],
    development_enabled: bool,
    production_enabled: bool,
    expected_status: ComparisonStatus,
) -> None:
    result = compare_feature_states(
        [_state(feature_state_payload, 1, development_enabled)],
        [_state(feature_state_payload, 1, production_enabled)],
    )

    assert len(result.comparisons) == 1
    comparison = result.comparisons[0]
    assert comparison.feature_id == 1
    assert comparison.development_enabled is development_enabled
    assert comparison.production_enabled is production_enabled
    assert comparison.status is expected_status


def test_feature_only_in_development_is_missing_in_production(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    result = compare_feature_states([_state(feature_state_payload, 1, False)], [])

    comparison = result.comparisons[0]
    assert comparison.status is ComparisonStatus.MISSING_IN_PRODUCTION
    assert comparison.development_enabled is False
    assert comparison.production_enabled is None


def test_feature_only_in_production_is_missing_in_development(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    result = compare_feature_states([], [_state(feature_state_payload, 1, False)])

    comparison = result.comparisons[0]
    assert comparison.status is ComparisonStatus.MISSING_IN_DEVELOPMENT
    assert comparison.development_enabled is None
    assert comparison.production_enabled is False


def test_both_empty_inputs_produce_an_empty_result() -> None:
    result = compare_feature_states([], [])

    assert result.comparisons == ()
    assert result.matching == ()
    assert result.different == ()
    assert result.missing_in_development == ()
    assert result.missing_in_production == ()


def test_development_empty_produces_missing_in_development(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    result = compare_feature_states([], [_state(feature_state_payload, 1, True)])

    assert result.comparisons[0].status is ComparisonStatus.MISSING_IN_DEVELOPMENT


def test_production_empty_produces_missing_in_production(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    result = compare_feature_states([_state(feature_state_payload, 1, True)], [])

    assert result.comparisons[0].status is ComparisonStatus.MISSING_IN_PRODUCTION


def test_multiple_features_have_expected_statuses_and_numeric_order(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    development = [
        _state(feature_state_payload, 40, True),
        _state(feature_state_payload, 10, True),
        _state(feature_state_payload, 20, False),
    ]
    production = [
        _state(feature_state_payload, 30, False),
        _state(feature_state_payload, 20, True),
        _state(feature_state_payload, 10, True),
    ]

    result = compare_feature_states(development, production)

    assert [comparison.feature_id for comparison in result.comparisons] == [10, 20, 30, 40]
    assert [comparison.status for comparison in result.comparisons] == [
        ComparisonStatus.MATCHING,
        ComparisonStatus.DIFFERENT,
        ComparisonStatus.MISSING_IN_DEVELOPMENT,
        ComparisonStatus.MISSING_IN_PRODUCTION,
    ]


def test_sorting_is_deterministic_regardless_of_input_order(
    feature_states: list[FeatureState],
) -> None:
    development = list(reversed(feature_states))
    production = list(feature_states)

    first_result = compare_feature_states(development, production)
    second_result = compare_feature_states(
        list(reversed(development)), list(reversed(production))
    )

    assert first_result.comparisons == second_result.comparisons
    assert [comparison.feature_id for comparison in first_result.comparisons] == [1, 2]


def test_duplicate_feature_ids_in_development_are_rejected(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    with pytest.raises(
        ComparisonError,
        match=r"Development input contains duplicate feature ID 1",
    ):
        compare_feature_states(
            [
                _state(feature_state_payload, 1, True),
                _state(feature_state_payload, 1, False),
            ],
            [],
        )


def test_duplicate_feature_ids_in_production_are_rejected(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    with pytest.raises(
        ComparisonError,
        match=r"Production input contains duplicate feature ID 1",
    ):
        compare_feature_states(
            [],
            [
                _state(feature_state_payload, 1, True),
                _state(feature_state_payload, 1, False),
            ],
        )


def test_identity_overrides_are_rejected(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    with pytest.raises(
        ComparisonError,
        match="Development input contains a non-environment-default feature state",
    ):
        compare_feature_states(
            [_state(feature_state_payload, 1, True, identity=9)],
            [],
        )


def test_segment_overrides_are_rejected(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    with pytest.raises(
        ComparisonError,
        match="Production input contains a non-environment-default feature state",
    ):
        compare_feature_states(
            [],
            [_state(feature_state_payload, 1, True, feature_segment=12)],
        )


def test_summary_properties_contain_only_their_status(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    result = compare_feature_states(
        [
            _state(feature_state_payload, 1, True),
            _state(feature_state_payload, 2, True),
            _state(feature_state_payload, 4, False),
        ],
        [
            _state(feature_state_payload, 1, True),
            _state(feature_state_payload, 2, False),
            _state(feature_state_payload, 3, True),
        ],
    )

    assert len(result.matching) == 1
    assert all(item.status is ComparisonStatus.MATCHING for item in result.matching)
    assert len(result.different) == 1
    assert all(item.status is ComparisonStatus.DIFFERENT for item in result.different)
    assert len(result.missing_in_development) == 1
    assert all(
        item.status is ComparisonStatus.MISSING_IN_DEVELOPMENT
        for item in result.missing_in_development
    )
    assert len(result.missing_in_production) == 1
    assert all(
        item.status is ComparisonStatus.MISSING_IN_PRODUCTION
        for item in result.missing_in_production
    )


def test_feature_state_value_does_not_affect_enabled_comparison(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    result = compare_feature_states(
        [_state(feature_state_payload, 1, True, feature_state_value="development")],
        [_state(feature_state_payload, 1, True, feature_state_value="production")],
    )

    assert result.comparisons[0].status is ComparisonStatus.MATCHING
