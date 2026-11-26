import os
from collections.abc import Callable
from typing import Any
from unittest.mock import MagicMock

import pytest
from typer.testing import CliRunner

from flagops import __version__
from flagops.cli import app
from flagops.diff import ComparisonError
from flagops.models import FeatureState


runner = CliRunner()


def _configure_environment(
    monkeypatch: pytest.MonkeyPatch,
    *,
    management_api_key: str = "test-management-api-key",
    development_sdk_key: str = "test-development-sdk-key",
    production_sdk_key: str = "test-production-sdk-key",
) -> None:
    monkeypatch.setenv("FLAGSMITH_API_KEY", management_api_key)
    monkeypatch.setenv(
        "FLAGOPS_ENVIRONMENT_DEVELOPMENT_KEY", development_sdk_key
    )
    monkeypatch.setenv(
        "FLAGOPS_ENVIRONMENT_PRODUCTION_KEY", production_sdk_key
    )
    monkeypatch.delenv("FLAGOPS_BASE_URL", raising=False)


def _state(
    feature_state_payload: Callable[..., dict[str, Any]],
    feature_id: int,
    enabled: bool,
) -> FeatureState:
    return FeatureState.model_validate(
        feature_state_payload(
            id=feature_id + 100,
            feature=feature_id,
            enabled=enabled,
        )
    )


def _mock_client(
    monkeypatch: pytest.MonkeyPatch,
    development_states: list[FeatureState] | None = None,
    production_states: list[FeatureState] | None = None,
) -> tuple[MagicMock, MagicMock]:
    development_states = [] if development_states is None else development_states
    production_states = [] if production_states is None else production_states

    client = MagicMock()
    client.__enter__.return_value = client
    client.__exit__.return_value = False

    def get_feature_states(alias: str) -> list[FeatureState]:
        if alias == "development":
            return development_states
        return production_states

    client.get_feature_states.side_effect = get_feature_states
    client_class = MagicMock(return_value=client)
    monkeypatch.setattr("flagops.cli.FlagsmithClient", client_class)
    return client_class, client


def _assert_credentials_hidden(
    output: str,
    management_api_key: str,
    development_sdk_key: str,
    production_sdk_key: str,
) -> None:
    assert management_api_key not in output
    assert development_sdk_key not in output
    assert production_sdk_key not in output


def _assert_summary(
    output: str,
    *,
    total: int,
    matching: int,
    different: int,
    missing_in_development: int,
    missing_in_production: int,
) -> None:
    normalized = " ".join(output.split())
    assert f"Total features {total}" in normalized
    assert f"Matching {matching}" in normalized
    assert f"Different {different}" in normalized
    assert f"Missing in Development {missing_in_development}" in normalized
    assert f"Missing in Production {missing_in_production}" in normalized


def test_version_exits_successfully_without_initializing_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client_class = MagicMock()
    monkeypatch.setattr("flagops.cli.FlagsmithClient", client_class)

    result = runner.invoke(app, ["--version"])

    assert result.exit_code == 0
    assert f"flagops {__version__}" in result.output
    client_class.assert_not_called()


def test_successful_diff_fetches_both_aliases_and_renders_summary(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
    management_api_key: str,
    development_sdk_key: str,
    production_sdk_key: str,
) -> None:
    _configure_environment(
        monkeypatch,
        management_api_key=management_api_key,
        development_sdk_key=development_sdk_key,
        production_sdk_key=production_sdk_key,
    )
    development = [_state(feature_state_payload, 12, True)]
    production = [_state(feature_state_payload, 12, True)]
    client_class, client = _mock_client(monkeypatch, development, production)

    result = runner.invoke(app, ["diff", "development", "production"])

    assert result.exit_code == 0
    assert "12" in result.output
    assert "Matching" in result.output
    _assert_summary(
        result.output,
        total=1,
        matching=1,
        different=0,
        missing_in_development=0,
        missing_in_production=0,
    )
    client_class.assert_called_once()
    config = client_class.call_args.args[0]
    assert config.api_key.get_secret_value() == management_api_key
    assert config.environment_key_for("development").get_secret_value() == development_sdk_key
    assert config.environment_key_for("production").get_secret_value() == production_sdk_key
    assert client.get_feature_states.call_args_list[0].args == ("development",)
    assert client.get_feature_states.call_args_list[1].args == ("production",)
    client.__exit__.assert_called_once()
    _assert_credentials_hidden(
        result.output,
        management_api_key,
        development_sdk_key,
        production_sdk_key,
    )


@pytest.mark.parametrize(
    ("development", "production"),
    [
        ("DEVELOPMENT", "PRODUCTION"),
        ("Development", "ProDuCtion"),
        ("  DEVELOPMENT  ", "  PRODUCTION  "),
    ],
)
def test_environment_aliases_are_normalized(
    monkeypatch: pytest.MonkeyPatch,
    configuration_environment: dict[str, str],
    development: str,
    production: str,
) -> None:
    for key, value in configuration_environment.items():
        monkeypatch.setenv(key, value)

    _, client = _mock_client(monkeypatch)

    result = runner.invoke(app, ["diff", development, production])

    assert result.exit_code == 0
    assert [call.args[0] for call in client.get_feature_states.call_args_list] == [
        "development",
        "production",
    ]


@pytest.mark.parametrize(
    "arguments",
    [
        ["diff", "production", "development"],
        ["diff", "development", "development"],
        ["diff", "invalid", "production"],
    ],
)
def test_invalid_environment_arguments_do_not_initialize_client(
    monkeypatch: pytest.MonkeyPatch,
    configuration_environment: dict[str, str],
    arguments: list[str],
) -> None:
    for key, value in configuration_environment.items():
        monkeypatch.setenv(key, value)
    client_class = MagicMock()
    monkeypatch.setattr("flagops.cli.FlagsmithClient", client_class)

    result = runner.invoke(app, arguments)

    assert result.exit_code == 1
    assert "Environment" in result.output or "Unsupported environment" in result.output
    assert "Error:" in result.output
    client_class.assert_not_called()


def test_missing_management_api_key_does_not_initialize_client(
    monkeypatch: pytest.MonkeyPatch,
    configuration_environment: dict[str, str],
    management_api_key: str,
) -> None:
    environment = dict(configuration_environment)
    del environment["FLAGSMITH_API_KEY"]
    for key, value in environment.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("FLAGSMITH_API_KEY", raising=False)
    client_class = MagicMock()
    monkeypatch.setattr("flagops.cli.FlagsmithClient", client_class)

    result = runner.invoke(app, ["diff", "development", "production"])

    assert result.exit_code == 1
    assert "FLAGSMITH_API_KEY is required" in result.output
    _assert_credentials_hidden(
        result.output,
        management_api_key,
        configuration_environment["FLAGOPS_ENVIRONMENT_DEVELOPMENT_KEY"],
        configuration_environment["FLAGOPS_ENVIRONMENT_PRODUCTION_KEY"],
    )
    client_class.assert_not_called()


@pytest.mark.parametrize(
    ("variable_name", "alias", "expected_error"),
    [
        (
            "FLAGOPS_ENVIRONMENT_DEVELOPMENT_KEY",
            "development",
            "FLAGOPS_ENVIRONMENT_DEVELOPMENT_KEY",
        ),
        (
            "FLAGOPS_ENVIRONMENT_PRODUCTION_KEY",
            "production",
            "FLAGOPS_ENVIRONMENT_PRODUCTION_KEY",
        ),
    ],
)
def test_missing_sdk_key_does_not_initialize_client(
    monkeypatch: pytest.MonkeyPatch,
    configuration_environment: dict[str, str],
    variable_name: str,
    alias: str,
    expected_error: str,
    management_api_key: str,
    development_sdk_key: str,
    production_sdk_key: str,
) -> None:
    for key, value in configuration_environment.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv(variable_name)
    client_class = MagicMock()
    monkeypatch.setattr("flagops.cli.FlagsmithClient", client_class)

    arguments = (
        ["diff", "development", "production"]
        if alias == "development"
        else ["diff", "development", "production"]
    )
    result = runner.invoke(app, arguments)

    assert result.exit_code == 1
    assert expected_error in result.output
    _assert_credentials_hidden(
        result.output,
        management_api_key,
        development_sdk_key,
        production_sdk_key,
    )
    client_class.assert_not_called()


def test_invalid_base_url_does_not_initialize_client(
    monkeypatch: pytest.MonkeyPatch,
    configuration_environment: dict[str, str],
) -> None:
    for key, value in configuration_environment.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("FLAGOPS_BASE_URL", "http://bad host")
    client_class = MagicMock()
    monkeypatch.setattr("flagops.cli.FlagsmithClient", client_class)

    result = runner.invoke(app, ["diff", "development", "production"])

    assert result.exit_code == 1
    assert "FLAGOPS_BASE_URL" in result.output
    assert "http://bad host" not in result.output
    client_class.assert_not_called()


def test_flagsmith_api_error_is_safe_and_context_is_exited(
    monkeypatch: pytest.MonkeyPatch,
    configuration_environment: dict[str, str],
) -> None:
    for key, value in configuration_environment.items():
        monkeypatch.setenv(key, value)

    from flagops.client import FlagsmithClientError

    client = MagicMock()
    client.__enter__.return_value = client
    client.__exit__.return_value = False
    error = FlagsmithClientError("Unable to connect to Flagsmith.")
    client.get_feature_states.side_effect = error
    client_class = MagicMock(return_value=client)
    monkeypatch.setattr("flagops.cli.FlagsmithClient", client_class)

    result = runner.invoke(app, ["diff", "development", "production"])

    assert result.exit_code == 1
    assert "Flagsmith API error: Unable to connect to Flagsmith." in result.output
    client.__exit__.assert_called_once()
    for secret in configuration_environment.values():
        assert secret not in result.output


def test_comparison_error_is_safe_and_mocked_separately(
    monkeypatch: pytest.MonkeyPatch,
    configuration_environment: dict[str, str],
) -> None:
    for key, value in configuration_environment.items():
        monkeypatch.setenv(key, value)
    _, client = _mock_client(monkeypatch)
    monkeypatch.setattr(
        "flagops.cli.compare_feature_states",
        MagicMock(side_effect=ComparisonError("duplicate feature ID")),
    )

    result = runner.invoke(app, ["diff", "development", "production"])

    assert result.exit_code == 1
    assert "Comparison error: duplicate feature ID" in result.output
    client.__exit__.assert_called_once()
    for secret in configuration_environment.values():
        assert secret not in result.output


def test_matching_enabled_features_exit_zero(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
    configuration_environment: dict[str, str],
) -> None:
    for key, value in configuration_environment.items():
        monkeypatch.setenv(key, value)
    state = [_state(feature_state_payload, 7, True)]
    _mock_client(monkeypatch, state, state)

    result = runner.invoke(app, ["diff", "development", "production"])

    assert result.exit_code == 0
    assert "7" in result.output
    assert "Enabled" in result.output
    assert "Matching" in result.output


def test_matching_disabled_features_exit_zero(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
    configuration_environment: dict[str, str],
) -> None:
    for key, value in configuration_environment.items():
        monkeypatch.setenv(key, value)
    state = [_state(feature_state_payload, 8, False)]
    _mock_client(monkeypatch, state, state)

    result = runner.invoke(app, ["diff", "development", "production"])

    assert result.exit_code == 0
    assert "8" in result.output
    assert "Disabled" in result.output
    assert "Matching" in result.output


def test_different_feature_state_exit_zero(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
    configuration_environment: dict[str, str],
) -> None:
    for key, value in configuration_environment.items():
        monkeypatch.setenv(key, value)
    development = [_state(feature_state_payload, 9, True)]
    production = [_state(feature_state_payload, 9, False)]
    _mock_client(monkeypatch, development, production)

    result = runner.invoke(app, ["diff", "development", "production"])

    assert result.exit_code == 0
    assert "9" in result.output
    assert "Different" in result.output
    assert "Different" in result.output


def test_feature_missing_in_development_exit_zero(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
    configuration_environment: dict[str, str],
) -> None:
    for key, value in configuration_environment.items():
        monkeypatch.setenv(key, value)
    production = [_state(feature_state_payload, 10, False)]
    _mock_client(monkeypatch, [], production)

    result = runner.invoke(app, ["diff", "development", "production"])

    assert result.exit_code == 0
    assert "10" in result.output
    assert "Missing in Development" in result.output
    assert "Missing in Development" in result.output


def test_feature_missing_in_production_exit_zero(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
    configuration_environment: dict[str, str],
) -> None:
    for key, value in configuration_environment.items():
        monkeypatch.setenv(key, value)
    development = [_state(feature_state_payload, 11, True)]
    _mock_client(monkeypatch, development, [])

    result = runner.invoke(app, ["diff", "development", "production"])

    assert result.exit_code == 0
    assert "11" in result.output
    assert "Missing in Production" in result.output
    assert "Missing in Production" in result.output


def test_empty_environments_exit_zero(
    monkeypatch: pytest.MonkeyPatch,
    configuration_environment: dict[str, str],
) -> None:
    for key, value in configuration_environment.items():
        monkeypatch.setenv(key, value)
    _mock_client(monkeypatch, [], [])

    result = runner.invoke(app, ["diff", "development", "production"])

    assert result.exit_code == 0
    assert "No feature states exist" in result.output
    _assert_summary(
        result.output,
        total=0,
        matching=0,
        different=0,
        missing_in_development=0,
        missing_in_production=0,
    )


def test_multiple_features_render_correct_summary_counts(
    monkeypatch: pytest.MonkeyPatch,
    feature_state_payload: Callable[..., dict[str, Any]],
    configuration_environment: dict[str, str],
) -> None:
    for key, value in configuration_environment.items():
        monkeypatch.setenv(key, value)
    development = [
        _state(feature_state_payload, 10, True),
        _state(feature_state_payload, 20, False),
        _state(feature_state_payload, 40, True),
    ]
    production = [
        _state(feature_state_payload, 10, True),
        _state(feature_state_payload, 20, True),
        _state(feature_state_payload, 30, False),
    ]
    _mock_client(monkeypatch, development, production)

    result = runner.invoke(app, ["diff", "development", "production"])

    assert result.exit_code == 0
    assert "10" in result.output
    assert "20" in result.output
    assert "30" in result.output
    assert "40" in result.output
    _assert_summary(
        result.output,
        total=4,
        matching=1,
        different=1,
        missing_in_development=1,
        missing_in_production=1,
    )


def test_base_url_override_is_passed_without_mutating_environment(
    monkeypatch: pytest.MonkeyPatch,
    configuration_environment: dict[str, str],
) -> None:
    for key, value in configuration_environment.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("OTHER_TEST_VARIABLE", "unchanged")
    before = dict(os.environ)
    client_class, _ = _mock_client(monkeypatch)

    result = runner.invoke(
        app,
        [
            "diff",
            "development",
            "production",
            "--base-url",
            "http://127.0.0.1:9000",
        ],
    )

    assert result.exit_code == 0
    assert dict(os.environ) == before
    config = client_class.call_args.args[0]
    assert config.base_url == "http://127.0.0.1:9000"
    assert os.environ["OTHER_TEST_VARIABLE"] == "unchanged"
