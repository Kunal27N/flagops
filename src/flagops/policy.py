"""TOML-based policy configuration for FlagOps policy-based validation.

Policy files declare expected differences between environments. The engine
validates that every actual difference is covered by a rule, and that every
rule still corresponds to an actual difference (no stale rules).

This module must never:
- Make API calls.
- Import from cli.py.
- Modify Flagsmith.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from flagops.diff import ComparisonStatus, DiffResult
from flagops.output import _enabled_to_state

SUPPORTED_POLICY_VERSIONS = {1}

VALID_STATES = frozenset({"enabled", "disabled", "missing"})


class PolicyError(ValueError):
    """Raised when a policy file cannot be loaded or is structurally invalid."""


@dataclass(frozen=True)
class PolicyRule:
    """One expected difference declared in a policy file."""

    feature_id: int
    development: str  # "enabled" | "disabled" | "missing"
    production: str   # "enabled" | "disabled" | "missing"
    reason: str


@dataclass(frozen=True)
class PolicyConfig:
    """Validated policy file contents."""

    version: int
    rules: tuple[PolicyRule, ...]


@dataclass(frozen=True)
class PolicyOutcome:
    """Result of validating a DiffResult against a PolicyConfig."""

    passed: bool
    stale_rule_ids: frozenset[int]
    unexpected_difference_ids: frozenset[int]


def load_policy(path: str) -> PolicyConfig:
    """Read and validate a TOML policy file.

    Raises PolicyError for missing files, parse errors, or invalid structure.
    Does not silently ignore unknown top-level fields.
    """

    try:
        raw_text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        raise PolicyError(f"Policy file not found: {path}") from None
    except OSError as exc:
        raise PolicyError(f"Cannot read policy file: {exc}") from None

    try:
        data = tomllib.loads(raw_text)
    except tomllib.TOMLDecodeError as exc:
        raise PolicyError(f"Policy file is not valid TOML: {exc}") from None

    _reject_unknown_top_level_fields(data)

    version = _parse_version(data)
    rules = _parse_rules(data)

    return PolicyConfig(version=version, rules=rules)


def validate_against_policy(result: DiffResult, config: PolicyConfig) -> PolicyOutcome:
    """Compare actual diff results against policy rules.

    - A rule matches when its declared development and production states match
      the actual states in the comparison.
    - Any non-matching comparison (different, missing_in_development,
      missing_in_production) that is not covered by a matching rule is an
      unexpected difference.
    - Any rule that does not correspond to an actual non-matching comparison
      is stale.

    Returns a PolicyOutcome. Policy validation must not modify Flagsmith.
    """

    rules_by_feature_id: dict[int, PolicyRule] = {r.feature_id: r for r in config.rules}

    # Non-matching comparison statuses that require a policy rule.
    non_matching_statuses = {
        ComparisonStatus.DIFFERENT,
        ComparisonStatus.MISSING_IN_DEVELOPMENT,
        ComparisonStatus.MISSING_IN_PRODUCTION,
    }

    unexpected_difference_ids: set[int] = set()
    matched_rule_ids: set[int] = set()

    for comparison in result.comparisons:
        if comparison.status not in non_matching_statuses:
            continue

        rule = rules_by_feature_id.get(comparison.feature_id)
        if rule is None:
            unexpected_difference_ids.add(comparison.feature_id)
            continue

        actual_development = _enabled_to_state(comparison.development_enabled)
        actual_production = _enabled_to_state(comparison.production_enabled)

        if rule.development == actual_development and rule.production == actual_production:
            matched_rule_ids.add(comparison.feature_id)
        else:
            unexpected_difference_ids.add(comparison.feature_id)

    stale_rule_ids = frozenset(rules_by_feature_id.keys()) - matched_rule_ids

    passed = not unexpected_difference_ids and not stale_rule_ids

    return PolicyOutcome(
        passed=passed,
        stale_rule_ids=stale_rule_ids,
        unexpected_difference_ids=frozenset(unexpected_difference_ids),
    )


# ---------------------------------------------------------------------------
# Internal parsing helpers
# ---------------------------------------------------------------------------

_KNOWN_TOP_LEVEL_FIELDS = frozenset({"version", "expected_differences"})


def _reject_unknown_top_level_fields(data: dict[str, Any]) -> None:
    unknown = set(data.keys()) - _KNOWN_TOP_LEVEL_FIELDS
    if unknown:
        names = ", ".join(sorted(unknown))
        raise PolicyError(f"Unknown fields in policy file: {names}")


def _parse_version(data: dict[str, Any]) -> int:
    if "version" not in data:
        raise PolicyError("Policy file must specify a 'version' field.")

    version = data["version"]
    if not isinstance(version, int) or isinstance(version, bool):
        raise PolicyError("Policy 'version' must be an integer.")

    if version not in SUPPORTED_POLICY_VERSIONS:
        supported = ", ".join(str(v) for v in sorted(SUPPORTED_POLICY_VERSIONS))
        raise PolicyError(
            f"Unsupported policy version {version}. Supported versions: {supported}."
        )

    return version


def _parse_rules(data: dict[str, Any]) -> tuple[PolicyRule, ...]:
    raw_rules = data.get("expected_differences", [])

    if not isinstance(raw_rules, list):
        raise PolicyError("'expected_differences' must be a list of rule tables.")

    seen_feature_ids: set[int] = set()
    parsed_rules: list[PolicyRule] = []
    _KNOWN_RULE_FIELDS = frozenset({"feature_id", "development", "production", "reason"})

    for index, raw_rule in enumerate(raw_rules):
        position = f"rule {index + 1}"

        if not isinstance(raw_rule, dict):
            raise PolicyError(f"Each item in 'expected_differences' must be a table ({position}).")

        unknown_rule_fields = set(raw_rule.keys()) - _KNOWN_RULE_FIELDS
        if unknown_rule_fields:
            names = ", ".join(sorted(unknown_rule_fields))
            raise PolicyError(f"Unknown fields in {position}: {names}")

        feature_id = _parse_feature_id(raw_rule, position)
        development = _parse_state(raw_rule, "development", position)
        production = _parse_state(raw_rule, "production", position)
        reason = _parse_reason(raw_rule, position)

        if feature_id in seen_feature_ids:
            raise PolicyError(
                f"Duplicate policy rule for feature_id {feature_id}."
            )
        seen_feature_ids.add(feature_id)

        parsed_rules.append(
            PolicyRule(
                feature_id=feature_id,
                development=development,
                production=production,
                reason=reason,
            )
        )

    return tuple(parsed_rules)


def _parse_feature_id(rule: dict[str, Any], position: str) -> int:
    if "feature_id" not in rule:
        raise PolicyError(f"'feature_id' is required in {position}.")

    feature_id = rule["feature_id"]
    if not isinstance(feature_id, int) or isinstance(feature_id, bool):
        raise PolicyError(f"'feature_id' must be a positive integer in {position}.")

    if feature_id < 1:
        raise PolicyError(
            f"'feature_id' must be a positive integer in {position}, got {feature_id}."
        )

    return feature_id


def _parse_state(rule: dict[str, Any], field: str, position: str) -> str:
    if field not in rule:
        raise PolicyError(f"'{field}' is required in {position}.")

    value = rule[field]
    if not isinstance(value, str):
        raise PolicyError(f"'{field}' must be a string in {position}.")

    if value not in VALID_STATES:
        valid = ", ".join(sorted(VALID_STATES))
        raise PolicyError(
            f"'{field}' must be one of {valid} in {position}, got '{value}'."
        )

    return value


def _parse_reason(rule: dict[str, Any], position: str) -> str:
    if "reason" not in rule:
        raise PolicyError(f"'reason' is required in {position}.")

    reason = rule["reason"]
    if not isinstance(reason, str):
        raise PolicyError(f"'reason' must be a string in {position}.")

    if not reason.strip():
        raise PolicyError(f"'reason' must not be empty in {position}.")

    return reason
