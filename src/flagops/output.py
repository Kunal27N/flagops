"""Stable JSON serialization for FlagOps comparison results.

This module is intentionally separate from comparison logic and Rich/terminal
formatting. It must never import from cli.py or produce Rich markup.
"""

from __future__ import annotations

import json
from typing import Any, Literal

from flagops import __version__
from flagops.diff import ComparisonStatus, DiffResult

# Increment when the schema changes in a backward-incompatible way.
JSON_SCHEMA_VERSION = "1"

ValidationMode = Literal["comparison", "strict", "policy"]
ValidationResult = Literal["passed", "failed"]


def build_json_output(
    result: DiffResult,
    *,
    source: str,
    target: str,
    validation_mode: ValidationMode,
    validation_result: ValidationResult | None = None,
    extra_fields: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return a stable JSON-serializable dict representing one comparison run.

    ``validation_result`` must be provided when ``validation_mode`` is not
    ``"comparison"``.  It must be ``None`` for ``"comparison"`` mode.
    ``extra_fields`` can carry policy-specific keys (e.g. stale rules) without
    changing the base schema.
    """

    if validation_mode == "comparison" and validation_result is not None:
        raise ValueError(
            "validation_result must be None when validation_mode is 'comparison'."
        )
    if validation_mode != "comparison" and validation_result is None:
        raise ValueError(
            "validation_result is required when validation_mode is not 'comparison'."
        )

    comparisons: list[dict[str, Any]] = []
    for comparison in result.comparisons:
        comparisons.append(
            {
                "feature_id": comparison.feature_id,
                "development": _enabled_to_state(comparison.development_enabled),
                "production": _enabled_to_state(comparison.production_enabled),
                "status": comparison.status.value,
            }
        )

    output: dict[str, Any] = {
        "schema_version": JSON_SCHEMA_VERSION,
        "flagops_version": __version__,
        "source": source,
        "target": target,
        "validation_mode": validation_mode,
        "summary": {
            "total": len(result.comparisons),
            "matching": len(result.matching),
            "different": len(result.different),
            "missing_in_development": len(result.missing_in_development),
            "missing_in_production": len(result.missing_in_production),
        },
        "comparisons": comparisons,
    }

    if validation_result is not None:
        output["validation_result"] = validation_result

    if extra_fields is not None:
        output.update(extra_fields)

    return output


def serialise_json_output(data: dict[str, Any]) -> str:
    """Return compact, deterministic JSON without trailing whitespace."""

    return json.dumps(data, separators=(",", ":"), sort_keys=False)


def _enabled_to_state(enabled: bool | None) -> str:
    """Convert a nullable boolean enabled value to a policy-compatible state string."""

    if enabled is None:
        return "missing"
    return "enabled" if enabled else "disabled"
