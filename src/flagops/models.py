"""Models for the verified Flagsmith environment feature-state response."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict, JsonValue, StrictBool, StrictInt, StrictStr


class FeatureState(BaseModel):
    """One persisted environment feature state returned by Flagsmith."""

    model_config = ConfigDict(extra="allow")

    id: StrictInt
    feature_state_value: JsonValue | None
    multivariate_feature_state_values: list[JsonValue]
    identity: StrictInt | None
    deleted_at: StrictStr | None
    uuid: UUID
    enabled: StrictBool
    feature: StrictInt
    environment: StrictInt
    feature_segment: StrictInt | None


class FeatureStatePage(BaseModel):
    """A paginated response from the environment feature-states endpoint."""

    model_config = ConfigDict(extra="allow")

    count: StrictInt
    next: StrictStr | None
    previous: StrictStr | None
    results: list[FeatureState]
