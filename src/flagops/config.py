"""Read and validate FlagOps configuration from environment variables."""

import ipaddress
import os
import re
from collections.abc import Mapping
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator

DEFAULT_BASE_URL = "http://localhost:8000"

_ENVIRONMENT_KEY_VARIABLES = {
    "development": "FLAGOPS_ENVIRONMENT_DEVELOPMENT_KEY",
    "production": "FLAGOPS_ENVIRONMENT_PRODUCTION_KEY",
}
_HOSTNAME_LABEL = re.compile(r"^(?!-)[A-Za-z0-9-]{1,63}(?<!-)$")


class ConfigurationError(ValueError):
    """A safe-to-display configuration error that never includes credentials."""


def resolve_environment_alias(alias: str) -> str:
    """Return a supported canonical environment alias, case-insensitively."""

    if not isinstance(alias, str):
        raise ConfigurationError("Environment alias must be a string.")

    normalized_alias = alias.strip().casefold()
    if normalized_alias not in _ENVIRONMENT_KEY_VARIABLES:
        raise ConfigurationError(
            "Unsupported environment alias. Supported aliases: development, production."
        )
    return normalized_alias


def _has_valid_hostname(hostname: str) -> bool:
    """Validate localhost, IP addresses, and DNS hostnames without DNS lookups."""

    if hostname.casefold() == "localhost":
        return True

    try:
        ipaddress.ip_address(hostname)
        return True
    except ValueError:
        pass

    try:
        ascii_hostname = hostname.encode("idna").decode("ascii")
    except UnicodeError:
        return False

    normalized_hostname = ascii_hostname.rstrip(".")
    if not normalized_hostname or len(normalized_hostname) > 253:
        return False

    return all(
        _HOSTNAME_LABEL.fullmatch(label) is not None
        for label in normalized_hostname.split(".")
    )


class FlagOpsConfig(BaseModel):
    """Immutable configuration required to read Flagsmith feature states."""

    model_config = ConfigDict(frozen=True)

    base_url: str
    api_key: SecretStr = Field(repr=False)
    environment_keys: tuple[tuple[str, SecretStr], ...] = Field(repr=False)

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        """Require a query-free HTTP(S) base URL and remove trailing slashes."""

        normalized_url = value.strip().rstrip("/")
        try:
            parts = urlsplit(normalized_url)
            port = parts.port
        except (TypeError, ValueError) as error:
            raise ValueError("must be a valid HTTP or HTTPS URL with a hostname") from error

        if (
            parts.scheme not in {"http", "https"}
            or not parts.hostname
            or not _has_valid_hostname(parts.hostname)
            or port is not None and not 0 < port < 65536
            or parts.username is not None
            or parts.password is not None
            or "?" in normalized_url
            or "#" in normalized_url
        ):
            raise ValueError("must be a valid HTTP or HTTPS URL with a hostname")

        return normalized_url

    @classmethod
    def from_environment(
        cls, environment: Mapping[str, str] | None = None
    ) -> "FlagOpsConfig":
        """Load configuration without reading files or making network requests."""

        source = os.environ if environment is None else environment
        api_key = source.get("FLAGSMITH_API_KEY")
        if not api_key or not api_key.strip():
            raise ConfigurationError("FLAGSMITH_API_KEY is required.")

        environment_keys = tuple(
            (alias, SecretStr(value))
            for alias, variable_name in _ENVIRONMENT_KEY_VARIABLES.items()
            if (value := source.get(variable_name)) and value.strip()
        )

        try:
            return cls(
                base_url=source.get("FLAGOPS_BASE_URL", DEFAULT_BASE_URL),
                api_key=SecretStr(api_key),
                environment_keys=environment_keys,
            )
        except ValidationError as error:
            raise ConfigurationError(
                "FLAGOPS_BASE_URL must be an HTTP or HTTPS URL with a valid hostname."
            ) from error

    def environment_key_for(self, alias: str) -> SecretStr:
        """Return the SDK key for a requested environment alias."""

        normalized_alias = resolve_environment_alias(alias)
        configured_keys = dict(self.environment_keys)
        if key := configured_keys.get(normalized_alias):
            return key

        variable_name = _ENVIRONMENT_KEY_VARIABLES[normalized_alias]
        raise ConfigurationError(f"{variable_name} is required for {normalized_alias}.")
