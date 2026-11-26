"""Shared deterministic fixtures for FlagOps tests."""

from collections.abc import Callable
from typing import Any

import pytest

from flagops.config import FlagOpsConfig
from flagops.models import FeatureState


@pytest.fixture
def management_api_key() -> str:
    return "test-management-api-key"


@pytest.fixture
def development_sdk_key() -> str:
    return "test-development-sdk-key"


@pytest.fixture
def production_sdk_key() -> str:
    return "test-production-sdk-key"


@pytest.fixture
def configuration_environment(
    management_api_key: str,
    development_sdk_key: str,
    production_sdk_key: str,
) -> dict[str, str]:
    return {
        "FLAGSMITH_API_KEY": management_api_key,
        "FLAGOPS_ENVIRONMENT_DEVELOPMENT_KEY": development_sdk_key,
        "FLAGOPS_ENVIRONMENT_PRODUCTION_KEY": production_sdk_key,
    }


@pytest.fixture
def valid_config(configuration_environment: dict[str, str]) -> FlagOpsConfig:
    return FlagOpsConfig.from_environment(configuration_environment)


@pytest.fixture
def feature_state_payload() -> Callable[..., dict[str, Any]]:
    def make_feature_state_payload(**overrides: Any) -> dict[str, Any]:
        payload = {
            "id": 2,
            "feature_state_value": True,
            "multivariate_feature_state_values": [],
            "identity": None,
            "deleted_at": None,
            "uuid": "2a2651a2-ce6c-4cfb-ae85-3e0ec8b8eea8",
            "enabled": True,
            "feature": 1,
            "environment": 2,
            "feature_segment": None,
        }
        payload.update(overrides)
        return payload

    return make_feature_state_payload


@pytest.fixture
def paginated_response_payload(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> Callable[..., dict[str, Any]]:
    def make_paginated_response_payload(**overrides: Any) -> dict[str, Any]:
        payload = {
            "count": 1,
            "next": None,
            "previous": None,
            "results": [feature_state_payload()],
        }
        payload.update(overrides)
        return payload

    return make_paginated_response_payload


@pytest.fixture
def feature_state(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> FeatureState:
    return FeatureState.model_validate(feature_state_payload())


@pytest.fixture
def feature_states(
    feature_state_payload: Callable[..., dict[str, Any]],
) -> list[FeatureState]:
    return [
        FeatureState.model_validate(feature_state_payload()),
        FeatureState.model_validate(
            feature_state_payload(
                id=3,
                uuid="b4190d51-05fd-4ed8-879b-4e80d7c4df6a",
                feature=2,
                enabled=False,
                feature_state_value="different remote-config value",
            )
        ),
    ]
