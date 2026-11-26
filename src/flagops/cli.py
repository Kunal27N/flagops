"""Typer command-line interface for read-only FlagOps comparisons."""

import os
from typing import Annotated, NoReturn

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

app = typer.Typer(
    add_completion=False,
    help="Developer-first feature flag operations for self-hosted Flagsmith.",
    no_args_is_help=True,
    invoke_without_command=True,
)
console = Console()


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
) -> None:
    """Compare persisted environment-default feature states."""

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
        _exit_with_error(f"Configuration error: {error}")
    except FlagsmithClientError as error:
        _exit_with_error(f"Flagsmith API error: {error}")
    except ComparisonError as error:
        _exit_with_error(f"Comparison error: {error}")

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


def _exit_with_error(message: str) -> NoReturn:
    console.print(f"[red]Error:[/red] {message}")
    raise typer.Exit(code=1)
