"""Typer command-line interface for read-only FlagOps comparisons."""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING, Annotated, NoReturn

import typer
from rich.console import Console
from rich.table import Table

from flagops import __version__
from flagops.client import FlagsmithClient, FlagsmithClientError
from flagops.config import (
    ConfigurationError,
    FlagOpsConfig,
    resolve_environment_alias,
)
from flagops.diff import (
    ComparisonError,
    ComparisonStatus,
    DiffResult,
    FeatureStateComparison,
    compare_feature_states,
)
from flagops.output import (
    ValidationMode,
    build_json_output,
    serialise_json_output,
)

if TYPE_CHECKING:
    from flagops.policy import PolicyOutcome

app = typer.Typer(
    add_completion=False,
    help="Developer-first feature flag operations for self-hosted Flagsmith.",
    no_args_is_help=True,
    invoke_without_command=True,
)
console = Console()
err_console = Console(stderr=True)


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            help="Show the FlagOps version and exit.",
        ),
    ] = False,
) -> None:
    """FlagOps command-line application."""

    if version:
        console.print(f"flagops {__version__}")
        raise typer.Exit()


@app.command()
def diff(
    development: Annotated[
        str,
        typer.Argument(help="Source environment alias, for example development."),
    ],
    production: Annotated[
        str,
        typer.Argument(help="Target environment alias, for example production."),
    ],
    base_url: Annotated[
        str | None,
        typer.Option("--base-url", help="Override FLAGOPS_BASE_URL for this command."),
    ] = None,
    format: Annotated[
        str,
        typer.Option("--format", help="Output format: table (default) or json."),
    ] = "table",
    fail_on_diff: Annotated[
        bool,
        typer.Option("--fail-on-diff", help="Exit 2 if any feature states differ or are missing."),
    ] = False,
    policy: Annotated[
        str | None,
        typer.Option("--policy", help="Path to a TOML policy file for policy-based validation."),
    ] = None,
) -> None:
    """Compare persisted environment-default feature states."""

    # Validate format option before making any API calls.
    if format not in {"table", "json"}:
        _exit_with_error("--format must be 'table' or 'json'.", format=format)

    # Strict mode and policy mode are mutually exclusive.
    if fail_on_diff and policy is not None:
        _exit_with_error(
            "--fail-on-diff and --policy are mutually exclusive.", format=format
        )

    use_json = format == "json"

    # Load and structurally validate the policy file before making any API
    # calls.  A missing or malformed file must exit 1 without contacting
    # Flagsmith.
    policy_config = None
    if policy is not None:
        from flagops.policy import PolicyError, load_policy

        try:
            policy_config = load_policy(policy)
        except PolicyError as error:
            _exit_with_error(f"Policy error: {error}", format=format)

    try:
        normalized_development = resolve_environment_alias(development)
        normalized_production = resolve_environment_alias(production)
        if (
            normalized_development != "development"
            or normalized_production != "production"
        ):
            raise ConfigurationError(
                "Environment arguments must be ordered as: "
                "flagops diff development production."
            )

        environment = dict(os.environ)
        if base_url is not None:
            environment["FLAGOPS_BASE_URL"] = base_url

        config = FlagOpsConfig.from_environment(environment)
        config.environment_key_for(normalized_development)
        config.environment_key_for(normalized_production)

        with FlagsmithClient(config) as client:
            development_states = client.get_feature_states(normalized_development)
            production_states = client.get_feature_states(normalized_production)

        result = compare_feature_states(development_states, production_states)
    except ConfigurationError as error:
        _exit_with_error(f"Configuration error: {error}", format=format)
    except FlagsmithClientError as error:
        _exit_with_error(f"Flagsmith API error: {error}", format=format)
    except ComparisonError as error:
        _exit_with_error(f"Comparison error: {error}", format=format)

    # --- Policy mode ---
    if policy_config is not None:
        from flagops.policy import validate_against_policy

        policy_outcome = validate_against_policy(result, policy_config)

        if use_json:
            extra: dict[str, list[int]] = {
                "stale_rule_feature_ids": sorted(policy_outcome.stale_rule_ids),
                "unexpected_difference_feature_ids": sorted(
                    policy_outcome.unexpected_difference_ids
                ),
            }
            data = build_json_output(
                result,
                source=normalized_development,
                target=normalized_production,
                validation_mode="policy",
                validation_result="passed" if policy_outcome.passed else "failed",
                extra_fields=extra,
            )
            sys.stdout.write(serialise_json_output(data) + "\n")
        else:
            if not result.comparisons:
                console.print(
                    "[yellow]No feature states exist in either requested environment.[/yellow]"
                )
            else:
                _render_comparison_table(result)
            _render_summary(result)
            _render_policy_outcome(policy_outcome)

        if not policy_outcome.passed:
            raise typer.Exit(code=2)
        return

    # --- Strict mode ---
    if fail_on_diff:
        has_differences = bool(
            result.different
            or result.missing_in_development
            or result.missing_in_production
        )

        if use_json:
            data = build_json_output(
                result,
                source=normalized_development,
                target=normalized_production,
                validation_mode="strict",
                validation_result="failed" if has_differences else "passed",
            )
            sys.stdout.write(serialise_json_output(data) + "\n")
        else:
            if not result.comparisons:
                console.print(
                    "[yellow]No feature states exist in either requested environment.[/yellow]"
                )
            else:
                _render_comparison_table(result)
            _render_summary(result)
            if has_differences:
                console.print(
                    "[red]Validation failed:[/red] differences exist between environments."
                )

        if has_differences:
            raise typer.Exit(code=2)
        return

    # --- Comparison mode (default) ---
    if use_json:
        data = build_json_output(
            result,
            source=normalized_development,
            target=normalized_production,
            validation_mode="comparison",
        )
        sys.stdout.write(serialise_json_output(data) + "\n")
        return

    if not result.comparisons:
        console.print(
            "[yellow]No feature states exist in either requested environment.[/yellow]"
        )
        _render_summary(result)
        return

    _render_comparison_table(result)
    _render_summary(result)


def _render_comparison_table(result: DiffResult) -> None:
    table = Table(title="Feature State Comparison", show_lines=False)
    table.add_column("Feature ID", justify="right", style="bold")
    table.add_column("Development", justify="center")
    table.add_column("Production", justify="center")
    table.add_column("Status")

    for comparison in result.comparisons:
        table.add_row(
            str(comparison.feature_id),
            _render_enabled(comparison.development_enabled),
            _render_enabled(comparison.production_enabled),
            _render_status(comparison),
        )

    console.print(table)


def _render_summary(result: DiffResult) -> None:
    summary = Table.grid(padding=(0, 2))
    summary.add_column(style="bold")
    summary.add_column(justify="right")
    summary.add_row("Total features", str(len(result.comparisons)))
    summary.add_row("Matching", str(len(result.matching)))
    summary.add_row("Different", str(len(result.different)))
    summary.add_row("Missing in Development", str(len(result.missing_in_development)))
    summary.add_row("Missing in Production", str(len(result.missing_in_production)))
    console.print(summary)


def _render_policy_outcome(policy_outcome: PolicyOutcome) -> None:
    if policy_outcome.passed:
        console.print("[green]Policy validation passed.[/green]")
    else:
        if policy_outcome.unexpected_difference_ids:
            ids = ", ".join(str(i) for i in sorted(policy_outcome.unexpected_difference_ids))
            console.print(
                f"[red]Validation failed:[/red] unexpected differences for feature IDs: {ids}"
            )
        if policy_outcome.stale_rule_ids:
            ids = ", ".join(str(i) for i in sorted(policy_outcome.stale_rule_ids))
            console.print(
                f"[red]Validation failed:[/red] stale policy rules for feature IDs: {ids}"
            )


def _render_enabled(enabled: bool | None) -> str:
    if enabled is None:
        return "[dim]Missing[/dim]"
    if enabled:
        return "[green]Enabled[/green]"
    return "[red]Disabled[/red]"


def _render_status(comparison: FeatureStateComparison) -> str:
    labels = {
        ComparisonStatus.MATCHING: "[green]Matching[/green]",
        ComparisonStatus.DIFFERENT: "[yellow]Different[/yellow]",
        ComparisonStatus.MISSING_IN_DEVELOPMENT: "[magenta]Missing in Development[/magenta]",
        ComparisonStatus.MISSING_IN_PRODUCTION: "[magenta]Missing in Production[/magenta]",
    }
    return labels[comparison.status]


def _exit_with_error(message: str, *, format: str = "table") -> NoReturn:
    if format == "json":
        err_console.print(f"Error: {message}", highlight=False)
    else:
        console.print(f"[red]Error:[/red] {message}")
    raise typer.Exit(code=1)
