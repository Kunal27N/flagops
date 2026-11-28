"""Read-only client for Flagsmith environment feature states."""

import json
import math
from collections.abc import Mapping
from typing import Self
from urllib.parse import parse_qsl, quote, urljoin, urlsplit

import httpx
from pydantic import ValidationError

from flagops.config import FlagOpsConfig
from flagops.models import FeatureState, FeatureStatePage

DEFAULT_TIMEOUT_SECONDS = 10.0
DEFAULT_MAX_PAGES = 100


class FlagsmithClientError(RuntimeError):
    """Base class for safe-to-display Flagsmith client errors."""


class FlagsmithConnectionError(FlagsmithClientError):
    """Raised when Flagsmith cannot be reached."""


class FlagsmithTimeoutError(FlagsmithClientError):
    """Raised when a Flagsmith request exceeds its timeout."""


class FlagsmithHTTPError(FlagsmithClientError):
    """Raised when Flagsmith returns a non-success HTTP response."""


class FlagsmithResponseError(FlagsmithClientError):
    """Raised when Flagsmith returns an invalid or unsafe response."""


class FlagsmithClient:
    """Retrieve persisted environment-default feature states with GET requests only."""

    def __init__(
        self,
        config: FlagOpsConfig,
        *,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        max_pages: int = DEFAULT_MAX_PAGES,
        http_client: httpx.Client | None = None,
    ) -> None:
        if isinstance(timeout_seconds, bool) or not isinstance(
            timeout_seconds, (int, float)
        ):
            raise ValueError("timeout_seconds must be a finite value greater than zero.")

        try:
            timeout_is_finite = math.isfinite(timeout_seconds)
        except OverflowError:
            timeout_is_finite = False

        if not timeout_is_finite or timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be a finite value greater than zero.")

        if not isinstance(max_pages, int) or isinstance(max_pages, bool) or max_pages < 1:
            raise ValueError("max_pages must be a positive integer.")

        self._config = config
        self._timeout_seconds = timeout_seconds
        self._max_pages = max_pages
        self._owns_http_client = http_client is None
        if http_client is not None:
            self._http = http_client
        else:
            self._http = httpx.Client(
                timeout=httpx.Timeout(timeout_seconds),
                follow_redirects=False,
            )

    def __repr__(self) -> str:
        """Avoid exposing configuration or credentials in diagnostics."""

        return f"{type(self).__name__}(timeout_seconds={self._timeout_seconds!r})"

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: object, exc_value: object, traceback: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the internally owned synchronous HTTP client, if any."""

        if self._owns_http_client:
            self._http.close()

    def get_feature_states(
        self,
        environment_alias: str,
        *,
        feature_name: str | None = None,
    ) -> list[FeatureState]:
        """Return every persisted default feature state for one environment alias."""

        environment_key = self._config.environment_key_for(
            environment_alias
        ).get_secret_value()
        endpoint_url = self._endpoint_url(environment_key)
        params: Mapping[str, str] | None = (
            {"feature_name": feature_name} if feature_name is not None else None
        )

        feature_states: list[FeatureState] = []
        current_url = endpoint_url
        seen_pages: set[
            tuple[tuple[str, str | None, int], str, tuple[tuple[str, str], ...]]
        ] = set()
        pages_fetched = 0

        while True:
            page_key = self._canonical_page_key(current_url, params=params)
            if page_key in seen_pages:
                raise FlagsmithResponseError("Flagsmith pagination repeated a page.")
            seen_pages.add(page_key)

            page = self._get_page(current_url, params=params)
            pages_fetched += 1
            feature_states.extend(page.results)

            if page.next is None:
                return feature_states

            if pages_fetched >= self._max_pages:
                raise FlagsmithResponseError(
                    f"Flagsmith pagination exceeded the page limit ({self._max_pages})."
                )

            current_url = self._validated_pagination_url(
                current_url=current_url,
                next_url=page.next,
                endpoint_url=endpoint_url,
            )
            params = None

    def _endpoint_url(self, environment_key: str) -> str:
        encoded_environment_key = quote(environment_key, safe="")
        return (
            f"{self._config.base_url}/api/v1/environments/"
            f"{encoded_environment_key}/featurestates/"
        )

    def _get_page(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None,
    ) -> FeatureStatePage:
        try:
            response = self._http.get(
                url,
                params=params,
                headers={
                    "Authorization": (
                        f"Api-Key {self._config.api_key.get_secret_value()}"
                    )
                },
                timeout=self._timeout_seconds,
                follow_redirects=False,
            )
        except httpx.TimeoutException:
            raise FlagsmithTimeoutError("Flagsmith request timed out.") from None
        except httpx.RequestError:
            raise FlagsmithConnectionError("Unable to connect to Flagsmith.") from None

        try:
            response.raise_for_status()
        except httpx.HTTPStatusError:
            raise FlagsmithHTTPError("Flagsmith API returned an HTTP error.") from None

        try:
            payload = response.json()
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
            raise FlagsmithResponseError(
                "Flagsmith API returned invalid JSON."
            ) from None

        try:
            return FeatureStatePage.model_validate(payload)
        except ValidationError:
            raise FlagsmithResponseError(
                "Flagsmith API returned an invalid feature-state response."
            ) from None

    @staticmethod
    def _validated_pagination_url(
        *,
        current_url: str,
        next_url: str,
        endpoint_url: str,
    ) -> str:
        """Allow only same-origin pagination links for the original endpoint."""

        if FlagsmithClient._has_control_characters(next_url):
            raise FlagsmithResponseError(
                "Flagsmith API returned an unsafe pagination link."
            )

        candidate_url = urljoin(current_url, next_url)
        try:
            candidate = urlsplit(candidate_url)
            endpoint = urlsplit(endpoint_url)
            candidate_port = candidate.port
            endpoint_port = endpoint.port
        except ValueError:
            raise FlagsmithResponseError(
                "Flagsmith API returned an unsafe pagination link."
            ) from None

        if (
            candidate.scheme not in {"http", "https"}
            or not candidate.netloc
            or candidate.hostname is None
            or candidate.username is not None
            or candidate.password is not None
            or candidate.fragment
            or candidate.path != endpoint.path
            or FlagsmithClient._has_invalid_percent_encoding(candidate.path)
            or FlagsmithClient._has_invalid_percent_encoding(candidate.query)
            or FlagsmithClient._origin(candidate.scheme, candidate.hostname, candidate_port)
            != FlagsmithClient._origin(endpoint.scheme, endpoint.hostname, endpoint_port)
        ):
            raise FlagsmithResponseError(
                "Flagsmith API returned an unsafe pagination link."
            )

        return candidate_url

    @staticmethod
    def _canonical_page_key(
        url: str,
        *,
        params: Mapping[str, str] | None,
    ) -> tuple[tuple[str, str | None, int], str, tuple[tuple[str, str], ...]]:
        """Create a query-order-independent key without changing the request URL."""

        parts = urlsplit(url)
        query_items = parse_qsl(parts.query, keep_blank_values=True)
        if params is not None:
            query_items.extend(params.items())

        return (
            FlagsmithClient._origin(parts.scheme, parts.hostname, parts.port),
            parts.path,
            tuple(sorted(query_items)),
        )

    @staticmethod
    def _has_control_characters(value: str) -> bool:
        return any(ord(character) < 32 or ord(character) == 127 for character in value)

    @staticmethod
    def _has_invalid_percent_encoding(value: str) -> bool:
        """Reject malformed percent escapes before a URL reaches httpx."""

        hexadecimal_characters = frozenset("0123456789abcdefABCDEF")
        percent_index = value.find("%")
        while percent_index != -1:
            if (
                percent_index + 2 >= len(value)
                or value[percent_index + 1] not in hexadecimal_characters
                or value[percent_index + 2] not in hexadecimal_characters
            ):
                return True
            percent_index = value.find("%", percent_index + 1)
        return False

    @staticmethod
    def _origin(
        scheme: str,
        hostname: str | None,
        port: int | None,
    ) -> tuple[str, str | None, int]:
        default_port = 443 if scheme == "https" else 80
        return scheme.casefold(), hostname.casefold() if hostname else None, port or default_port
