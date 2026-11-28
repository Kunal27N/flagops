"""Tests for environment-only FlagOps configuration."""

import pytest
from pydantic import ValidationError

from flagops.config import DEFAULT_BASE_URL, ConfigurationError, FlagOpsConfig


def test_valid_configuration_loads(
    valid_config: FlagOpsConfig,
    management_api_key: str,
) -> None:
    assert valid_config.base_url == DEFAULT_BASE_URL
    assert valid_config.api_key.get_secret_value() == management_api_key


def test_default_base_url_is_used(
    configuration_environment: dict[str, str],
) -> None:
    config = FlagOpsConfig.from_environment(configuration_environment)

    assert config.base_url == "http://localhost:8000"


def test_trailing_base_url_slashes_are_normalized(
    configuration_environment: dict[str, str],
) -> None:
    environment = {**configuration_environment, "FLAGOPS_BASE_URL": "https://flagsmith.example.com///"}

    config = FlagOpsConfig.from_environment(environment)

    assert config.base_url == "https://flagsmith.example.com"


def test_explicit_custom_base_url_is_used(
    configuration_environment: dict[str, str],
) -> None:
    environment = {**configuration_environment, "FLAGOPS_BASE_URL": "https://flagsmith.example.com/api"}

    config = FlagOpsConfig.from_environment(environment)

    assert config.base_url == "https://flagsmith.example.com/api"


def test_configuration_is_frozen(valid_config: FlagOpsConfig) -> None:
    with pytest.raises(ValidationError):
        valid_config.base_url = "https://other.example.com"  # type: ignore[misc]


@pytest.mark.parametrize("value", [None, "", "   "])
def test_missing_or_blank_management_api_key_is_rejected(
    configuration_environment: dict[str, str],
    value: str | None,
) -> None:
    environment = dict(configuration_environment)
    if value is None:
        del environment["FLAGSMITH_API_KEY"]
    else:
        environment["FLAGSMITH_API_KEY"] = value

    with pytest.raises(ConfigurationError, match="FLAGSMITH_API_KEY is required"):
        FlagOpsConfig.from_environment(environment)


def test_both_environment_sdk_keys_are_configured(
    valid_config: FlagOpsConfig,
    development_sdk_key: str,
    production_sdk_key: str,
) -> None:
    assert valid_config.environment_key_for("development").get_secret_value() == development_sdk_key
    assert valid_config.environment_key_for("production").get_secret_value() == production_sdk_key


@pytest.mark.parametrize(
    ("variable_name", "alias", "value"),
    [
        ("FLAGOPS_ENVIRONMENT_DEVELOPMENT_KEY", "development", None),
        ("FLAGOPS_ENVIRONMENT_PRODUCTION_KEY", "production", None),
        ("FLAGOPS_ENVIRONMENT_DEVELOPMENT_KEY", "development", ""),
        ("FLAGOPS_ENVIRONMENT_PRODUCTION_KEY", "production", "   "),
    ],
)
def test_missing_or_blank_environment_sdk_key_is_rejected_when_requested(
    configuration_environment: dict[str, str],
    variable_name: str,
    alias: str,
    value: str | None,
) -> None:
    environment = dict(configuration_environment)
    if value is None:
        del environment[variable_name]
    else:
        environment[variable_name] = value

    config = FlagOpsConfig.from_environment(environment)

    with pytest.raises(ConfigurationError, match=variable_name):
        config.environment_key_for(alias)


@pytest.mark.parametrize(
    ("alias", "expected_key"),
    [
        ("DEVELOPMENT", "development"),
        (" Production ", "production"),
    ],
)
def test_environment_aliases_are_case_insensitive_and_trimmed(
    valid_config: FlagOpsConfig,
    alias: str,
    expected_key: str,
    development_sdk_key: str,
    production_sdk_key: str,
) -> None:
    expected_value = {
        "development": development_sdk_key,
        "production": production_sdk_key,
    }[expected_key]

    assert valid_config.environment_key_for(alias).get_secret_value() == expected_value


def test_unsupported_environment_alias_is_rejected(valid_config: FlagOpsConfig) -> None:
    with pytest.raises(ConfigurationError, match="Unsupported environment alias"):
        valid_config.environment_key_for("staging")


@pytest.mark.parametrize(
    "base_url",
    [
        "http://localhost:8000",
        "https://flagsmith.example.com",
        "http://localhost",
        "http://127.0.0.1:8000",
        "https://api.flagsmith.example.com",
        "https://flagsmith.example.com/",
    ],
)
def test_valid_base_urls_are_accepted(
    configuration_environment: dict[str, str],
    base_url: str,
) -> None:
    config = FlagOpsConfig.from_environment(
        {**configuration_environment, "FLAGOPS_BASE_URL": base_url}
    )

    assert config.base_url == base_url.rstrip("/")


@pytest.mark.parametrize(
    "base_url",
    [
        "ftp://flagsmith.example.com",
        "file:///tmp/flagsmith",
        "http://",
        "http:///flagsmith",
        "http://bad host",
        "http://localhost:not-a-port",
        "http://localhost:0",
        "http://localhost:65536",
        "http://localhost:8000?debug=true",
        "http://localhost:8000?",
        "http://localhost:8000#section",
        "http://localhost:8000#",
        "http://localhost:8000?debug=true#section",
        "http://[::1",
        "http://user:password@localhost:8000",
        "http://admin@localhost:8000",
    ],
)
def test_invalid_base_urls_are_rejected_without_echoing_the_url(
    configuration_environment: dict[str, str],
    base_url: str,
) -> None:
    with pytest.raises(ConfigurationError) as error:
        FlagOpsConfig.from_environment(
            {**configuration_environment, "FLAGOPS_BASE_URL": base_url}
        )

    assert "FLAGOPS_BASE_URL" in str(error.value)
    assert base_url not in str(error.value)


def test_secrets_are_hidden_from_configuration_representation(
    valid_config: FlagOpsConfig,
    management_api_key: str,
    development_sdk_key: str,
    production_sdk_key: str,
) -> None:
    representation = repr(valid_config)

    for secret in (management_api_key, development_sdk_key, production_sdk_key):
        assert secret not in representation


def test_secrets_are_hidden_from_configuration_and_missing_key_errors(
    configuration_environment: dict[str, str],
    management_api_key: str,
    development_sdk_key: str,
    production_sdk_key: str,
) -> None:
    invalid_base_environment = {
        **configuration_environment,
        "FLAGOPS_BASE_URL": "https://flagsmith.example.com?token=not-a-secret",
    }
    with pytest.raises(ConfigurationError) as invalid_base_error:
        FlagOpsConfig.from_environment(invalid_base_environment)

    missing_key_environment = dict(configuration_environment)
    del missing_key_environment["FLAGOPS_ENVIRONMENT_DEVELOPMENT_KEY"]
    config = FlagOpsConfig.from_environment(missing_key_environment)
    with pytest.raises(ConfigurationError) as missing_key_error:
        config.environment_key_for("development")

    for error in (invalid_base_error.value, missing_key_error.value):
        for secret in (management_api_key, development_sdk_key, production_sdk_key):
            assert secret not in str(error)
