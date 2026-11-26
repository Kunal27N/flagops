"""Pure comparison of persisted Flagsmith environment feature states."""

from dataclasses import dataclass
from enum import StrEnum

from flagops.models import FeatureState


class ComparisonError(ValueError):
    """Raised when feature states cannot be compared safely."""


class ComparisonStatus(StrEnum):
    """The relationship between one feature's Development and Production states."""

    MATCHING = "matching"
    DIFFERENT = "different"
    MISSING_IN_DEVELOPMENT = "missing_in_development"
    MISSING_IN_PRODUCTION = "missing_in_production"


@dataclass(frozen=True)
class FeatureStateComparison:
    """The enabled-state comparison for one numeric feature ID."""

    feature_id: int
    development_enabled: bool | None
    production_enabled: bool | None
    status: ComparisonStatus


@dataclass(frozen=True)
class DiffResult:
    """Deterministically ordered feature-state comparisons."""

    comparisons: tuple[FeatureStateComparison, ...]

    @property
    def matching(self) -> tuple[FeatureStateComparison, ...]:
        """Comparisons whose enabled values match in both environments."""

        return self._with_status(ComparisonStatus.MATCHING)

    @property
    def different(self) -> tuple[FeatureStateComparison, ...]:
        """Comparisons whose enabled values differ between environments."""

        return self._with_status(ComparisonStatus.DIFFERENT)

    @property
    def missing_in_development(self) -> tuple[FeatureStateComparison, ...]:
        """Features present only in Production."""

        return self._with_status(ComparisonStatus.MISSING_IN_DEVELOPMENT)

    @property
    def missing_in_production(self) -> tuple[FeatureStateComparison, ...]:
        """Features present only in Development."""

        return self._with_status(ComparisonStatus.MISSING_IN_PRODUCTION)

    def _with_status(
        self, status: ComparisonStatus
    ) -> tuple[FeatureStateComparison, ...]:
        return tuple(
            comparison
            for comparison in self.comparisons
            if comparison.status is status
        )


def compare_feature_states(
    development: list[FeatureState],
    production: list[FeatureState],
) -> DiffResult:
    """Compare environment-default enabled states by stable numeric feature ID."""

    development_by_feature = _index_environment_defaults(development, "Development")
    production_by_feature = _index_environment_defaults(production, "Production")

    comparisons = tuple(
        _compare_feature(
            feature_id,
            development_by_feature.get(feature_id),
            production_by_feature.get(feature_id),
        )
        for feature_id in sorted(development_by_feature.keys() | production_by_feature.keys())
    )
    return DiffResult(comparisons=comparisons)


def _index_environment_defaults(
    feature_states: list[FeatureState], environment_name: str
) -> dict[int, FeatureState]:
    indexed_states: dict[int, FeatureState] = {}
    for feature_state in feature_states:
        if feature_state.identity is not None or feature_state.feature_segment is not None:
            raise ComparisonError(
                f"{environment_name} input contains a non-environment-default feature state."
            )
        if feature_state.feature in indexed_states:
            raise ComparisonError(
                f"{environment_name} input contains duplicate feature ID {feature_state.feature}."
            )
        indexed_states[feature_state.feature] = feature_state
    return indexed_states


def _compare_feature(
    feature_id: int,
    development: FeatureState | None,
    production: FeatureState | None,
) -> FeatureStateComparison:
    if development is None:
        return FeatureStateComparison(
            feature_id=feature_id,
            development_enabled=None,
            production_enabled=production.enabled,
            status=ComparisonStatus.MISSING_IN_DEVELOPMENT,
        )
    if production is None:
        return FeatureStateComparison(
            feature_id=feature_id,
            development_enabled=development.enabled,
            production_enabled=None,
            status=ComparisonStatus.MISSING_IN_PRODUCTION,
        )

    status = (
        ComparisonStatus.MATCHING
        if development.enabled == production.enabled
        else ComparisonStatus.DIFFERENT
    )
    return FeatureStateComparison(
        feature_id=feature_id,
        development_enabled=development.enabled,
        production_enabled=production.enabled,
        status=status,
    )
