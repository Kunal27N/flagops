"""Tests for the verified Flagsmith feature-state response models."""

from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError

from flagops.models import FeatureState, FeatureStatePage


def test_valid_feature_state_response(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    state = FeatureState.model_validate(
        feature_state_payload(enabled=True, feature_state_value=False)
    )

    assert state.id == 2
    assert state.feature == 1
    assert state.environment == 2
    assert state.enabled is True
    assert state.feature_state_value is False
    assert isinstance(state.uuid, UUID)


def test_valid_paginated_response(
    paginated_response_payload: Callable[..., dict[str, Any]],
) -> None:
    page = FeatureStatePage.model_validate(paginated_response_payload())

    assert page.count == 1
    assert page.next is None
    assert page.previous is None
    assert len(page.results) == 1
    assert page.results[0].feature == 1


def test_nullable_feature_state_fields(feature_state: FeatureState) -> None:
    assert feature_state.feature_state_value is True
    assert feature_state.identity is None
    assert feature_state.deleted_at is None
    assert feature_state.feature_segment is None


def test_deleted_at_accepts_a_non_null_string(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    state = FeatureState.model_validate(
        feature_state_payload(deleted_at="2026-11-26T12:30:00Z")
    )

    assert state.deleted_at == "2026-11-26T12:30:00Z"


def test_multivariate_feature_state_values_accepts_a_populated_list(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    values = [{"id": 1, "percentage_allocation": 100}]
    state = FeatureState.model_validate(
        feature_state_payload(multivariate_feature_state_values=values)
    )

    assert state.multivariate_feature_state_values == values


def test_multivariate_feature_state_values_rejects_a_non_list(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    with pytest.raises(ValidationError):
        FeatureState.model_validate(
            feature_state_payload(multivariate_feature_state_values={"id": 1})
        )


def test_extra_api_fields_are_allowed(
    feature_state_payload: Callable[..., dict[str, Any]],
    paginated_response_payload: Callable[..., dict[str, Any]],
) -> None:
    state = FeatureState.model_validate(feature_state_payload(api_metadata="future"))
    page = FeatureStatePage.model_validate(
        paginated_response_payload(api_version="future")
    )

    assert state.model_extra == {"api_metadata": "future"}
    assert page.model_extra == {"api_version": "future"}


@pytest.mark.parametrize("missing_field", ["id", "enabled", "feature", "environment"])
def test_missing_required_feature_state_fields_are_rejected(
    feature_state_payload: Callable[..., dict[str, Any]],
    missing_field: str,
) -> None:
    payload = feature_state_payload()
    del payload[missing_field]

    with pytest.raises(ValidationError):
        FeatureState.model_validate(payload)


@pytest.mark.parametrize("missing_field", ["count", "next", "previous", "results"])
def test_missing_required_pagination_fields_are_rejected(
    paginated_response_payload: Callable[..., dict[str, Any]],
    missing_field: str,
) -> None:
    payload = paginated_response_payload()
    del payload[missing_field]

    with pytest.raises(ValidationError):
        FeatureStatePage.model_validate(payload)


@pytest.mark.parametrize(
    ("field", "invalid_value"),
    [
        ("id", "2"),
        ("feature", "1"),
        ("environment", "2"),
        ("enabled", 1),
        ("identity", "3"),
        ("feature_segment", "4"),
    ],
)
def test_strict_feature_state_fields_reject_incorrect_types(
    feature_state_payload: Callable[..., dict[str, Any]],
    field: str,
    invalid_value: Any,
) -> None:
    with pytest.raises(ValidationError):
        FeatureState.model_validate(feature_state_payload(**{field: invalid_value}))


def test_invalid_uuid_is_rejected(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> None:
    with pytest.raises(ValidationError):
        FeatureState.model_validate(feature_state_payload(uuid="not-a-uuid"))


@pytest.mark.parametrize(
    ("field", "invalid_value"),
    [
        ("count", "1"),
        ("next", 1),
        ("previous", {"page": 1}),
        ("results", {"feature": 1}),
    ],
)
def test_invalid_pagination_metadata_is_rejected(
    paginated_response_payload: Callable[..., dict[str, Any]],
    field: str,
    invalid_value: Any,
) -> None:
    with pytest.raises(ValidationError):
        FeatureStatePage.model_validate(
            paginated_response_payload(**{field: invalid_value})
        )


@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        42,
        "remote-config value",
        ["one", 2, False],
        {"nested": "value"},
    ],
)
def test_feature_state_value_accepts_json_values_without_affecting_enabled(
    feature_state_payload: Callable[..., dict[str, Any]],
    value: Any,
) -> None:
    state = FeatureState.model_validate(
        feature_state_payload(enabled=True, feature_state_value=value)
    )

    assert state.enabled is True
    assert state.feature_state_value == value
