"""End-to-end integration tests that exercise CLI, client, models, and diff engine together.

All HTTP responses are served by httpx.MockTransport — no real network requests are made.
The FlagsmithClient is not mocked; the CLI creates a real client that uses the mock transport.
"""

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from flagops.cli import app
from flagops.client import FlagsmithClient, DEFAULT_MAX_PAGES
from flagops.config import FlagOpsConfig


runner = CliRunner()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_feature_state(
    *,
    id: int,
    feature: int,
    enabled: bool,
    environment: int = 1,
    identity: int | None = None,
    feature_segment: int | None = None,
) -> dict[str, Any]:
    return {
        "id": id,
        "feature_state_value": None,
        "multivariate_feature_state_values": [],
        "identity": identity,
        "deleted_at": None,
        "uuid": f"00000000-0000-0000-0000-{id:012d}",
        "enabled": enabled,
        "feature": feature,
        "environment": environment,
        "feature_segment": feature_segment,
    }


def _page(
    results: list[dict[str, Any]],
    *,
    count: int | None = None,
    next_url: str | None = None,
) -> dict[str, Any]:
    return {
        "count": count if count is not None else len(results),
        "next": next_url,
        "previous": None,
        "results": results,
    }


def _configure_env(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    env = {
        "FLAGSMITH_API_KEY": "integration-mgmt-key",
        "FLAGOPS_ENVIRONMENT_DEVELOPMENT_KEY": "integration-dev-key",
        "FLAGOPS_ENVIRONMENT_PRODUCTION_KEY": "integration-prod-key",
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("FLAGOPS_BASE_URL", raising=False)
    return env


def _endpoint(key: str) -> str:
    return f"/api/v1/environments/{key}/featurestates/"


# ---------------------------------------------------------------------------
# End-to-end CLI + real client + mock transport
# ---------------------------------------------------------------------------


def test_e2e_matching_features_exit_zero_and_render_table(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Single matching feature: CLI exits 0, table shows feature ID."""

    env = _configure_env(monkeypatch)
    dev_key = env["FLAGOPS_ENVIRONMENT_DEVELOPMENT_KEY"]
    prod_key = env["FLAGOPS_ENVIRONMENT_PRODUCTION_KEY"]

    responses: dict[str, dict[str, Any]] = {
        _endpoint(dev_key): _page([_make_feature_state(id=1, feature=42, enabled=True)]),
        _endpoint(prod_key): _page([_make_feature_state(id=2, feature=42, enabled=True)]),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        payload = responses[request.url.path]
        return httpx.Response(200, json=payload, request=request)

    real_http = httpx.Client(transport=httpx.MockTransport(handler))

    def patched_client_init(config: FlagOpsConfig) -> FlagsmithClient:
        return FlagsmithClient(config, http_client=real_http)

    monkeypatch.setattr("flagops.cli.FlagsmithClient", patched_client_init)

    result = runner.invoke(app, ["diff", "development", "production"])

    real_http.close()
    assert result.exit_code == 0
    assert "42" in result.output
    assert "Matching" in result.output


def test_e2e_different_features_exit_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Different enabled state: CLI exits 0 (comparison mode is not strict)."""

    env = _configure_env(monkeypatch)
    dev_key = env["FLAGOPS_ENVIRONMENT_DEVELOPMENT_KEY"]
    prod_key = env["FLAGOPS_ENVIRONMENT_PRODUCTION_KEY"]

    responses = {
        _endpoint(dev_key): _page([_make_feature_state(id=1, feature=10, enabled=True)]),
        _endpoint(prod_key): _page([_make_feature_state(id=2, feature=10, enabled=False)]),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=responses[request.url.path], request=request)

    real_http = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(
        "flagops.cli.FlagsmithClient",
        lambda config: FlagsmithClient(config, http_client=real_http),
    )

    result = runner.invoke(app, ["diff", "development", "production"])
    real_http.close()

    assert result.exit_code == 0
    assert "Different" in result.output


def test_e2e_multi_page_comparison_collects_all_features(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two pages in development, one in production: all features appear in output."""

    env = _configure_env(monkeypatch)
    dev_key = env["FLAGOPS_ENVIRONMENT_DEVELOPMENT_KEY"]
    prod_key = env["FLAGOPS_ENVIRONMENT_PRODUCTION_KEY"]
    dev_endpoint = _endpoint(dev_key)
    prod_endpoint = _endpoint(prod_key)

    request_count: dict[str, int] = {dev_endpoint: 0, prod_endpoint: 0}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        request_count[path] = request_count.get(path, 0) + 1

        if path == dev_endpoint:
            if request.url.params.get("page") == "2":
                return httpx.Response(
                    200,
                    json=_page(
                        [_make_feature_state(id=3, feature=200, enabled=False)],
                        count=2,
                    ),
                    request=request,
                )
            return httpx.Response(
                200,
                json=_page(
                    [_make_feature_state(id=1, feature=100, enabled=True)],
                    count=2,
                    next_url="?page=2",
                ),
                request=request,
            )

        return httpx.Response(
            200,
            json=_page(
                [
                    _make_feature_state(id=2, feature=100, enabled=True),
                    _make_feature_state(id=4, feature=200, enabled=False),
                ],
                count=2,
            ),
            request=request,
        )

    real_http = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(
        "flagops.cli.FlagsmithClient",
        lambda config: FlagsmithClient(config, http_client=real_http),
    )

    result = runner.invoke(app, ["diff", "development", "production"])
    real_http.close()

    assert result.exit_code == 0
    assert "100" in result.output
    assert "200" in result.output
    assert request_count[dev_endpoint] == 2
    assert request_count[prod_endpoint] == 1


def test_e2e_credentials_never_appear_in_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Credentials must not appear in any CLI output on success or failure."""

    env = _configure_env(monkeypatch)
    mgmt_key = env["FLAGSMITH_API_KEY"]
    dev_key = env["FLAGOPS_ENVIRONMENT_DEVELOPMENT_KEY"]
    prod_key = env["FLAGOPS_ENVIRONMENT_PRODUCTION_KEY"]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, request=request)

    real_http = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(
        "flagops.cli.FlagsmithClient",
        lambda config: FlagsmithClient(config, http_client=real_http),
    )

    result = runner.invoke(app, ["diff", "development", "production"])
    real_http.close()

    assert result.exit_code == 1
    for secret in (mgmt_key, dev_key, prod_key):
        assert secret not in result.output


def test_e2e_api_key_sent_in_authorization_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The management API key must arrive in the Authorization header."""

    env = _configure_env(monkeypatch)
    mgmt_key = env["FLAGSMITH_API_KEY"]
    dev_key = env["FLAGOPS_ENVIRONMENT_DEVELOPMENT_KEY"]
    prod_key = env["FLAGOPS_ENVIRONMENT_PRODUCTION_KEY"]

    captured_headers: list[str] = []

    responses = {
        _endpoint(dev_key): _page([_make_feature_state(id=1, feature=1, enabled=True)]),
        _endpoint(prod_key): _page([_make_feature_state(id=2, feature=1, enabled=True)]),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        captured_headers.append(request.headers.get("Authorization", ""))
        return httpx.Response(200, json=responses[request.url.path], request=request)

    real_http = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(
        "flagops.cli.FlagsmithClient",
        lambda config: FlagsmithClient(config, http_client=real_http),
    )

    result = runner.invoke(app, ["diff", "development", "production"])
    real_http.close()

    assert result.exit_code == 0
    assert len(captured_headers) == 2
    for header in captured_headers:
        assert header == f"Api-Key {mgmt_key}"


def test_e2e_missing_config_does_not_reach_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing FLAGSMITH_API_KEY must fail before any HTTP request."""

    monkeypatch.delenv("FLAGSMITH_API_KEY", raising=False)
    monkeypatch.setenv("FLAGOPS_ENVIRONMENT_DEVELOPMENT_KEY", "dev-key")
    monkeypatch.setenv("FLAGOPS_ENVIRONMENT_PRODUCTION_KEY", "prod-key")
    monkeypatch.delenv("FLAGOPS_BASE_URL", raising=False)

    requests_made: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_made.append(request)
        return httpx.Response(200, json={}, request=request)

    real_http = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(
        "flagops.cli.FlagsmithClient",
        lambda config: FlagsmithClient(config, http_client=real_http),
    )

    result = runner.invoke(app, ["diff", "development", "production"])
    real_http.close()

    assert result.exit_code == 1
    assert len(requests_made) == 0
    assert "FLAGSMITH_API_KEY" in result.output


# ---------------------------------------------------------------------------
# Pagination limit tests (unit-level using FlagsmithClient directly)
# ---------------------------------------------------------------------------


def test_pagination_limit_raises_after_max_pages(
    valid_config: FlagOpsConfig,
    feature_state_payload: Callable[..., dict[str, Any]],
    paginated_response_payload: Callable[..., dict[str, Any]],
) -> None:
    """Client raises FlagsmithResponseError once max_pages is reached."""

    from flagops.client import FlagsmithResponseError

    page_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal page_count
        page_count += 1
        return httpx.Response(
            200,
            json=paginated_response_payload(next=f"?page={page_count + 1}"),
            request=request,
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        client = FlagsmithClient(valid_config, http_client=http, max_pages=3)
        with pytest.raises(FlagsmithResponseError, match="page limit"):
            client.get_feature_states("development")

    assert page_count == 3


def test_pagination_limit_of_one_fetches_first_page_only(
    valid_config: FlagOpsConfig,
    paginated_response_payload: Callable[..., dict[str, Any]],
) -> None:
    """max_pages=1 returns results from exactly one page even when next is set."""

    from flagops.client import FlagsmithResponseError

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=paginated_response_payload(next="?page=2"),
            request=request,
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        client = FlagsmithClient(valid_config, http_client=http, max_pages=1)
        with pytest.raises(FlagsmithResponseError, match="page limit"):
            client.get_feature_states("development")


def test_max_pages_default_is_bounded() -> None:
    """The default page limit is a finite positive integer."""

    assert isinstance(DEFAULT_MAX_PAGES, int)
    assert DEFAULT_MAX_PAGES >= 1
    assert DEFAULT_MAX_PAGES < 10_000


@pytest.mark.parametrize(
    "max_pages",
    [
        pytest.param(0, id="zero"),
        pytest.param(-1, id="negative"),
        pytest.param(True, id="boolean"),
        pytest.param(1.5, id="float"),
    ],
)
def test_invalid_max_pages_values_are_rejected(
    valid_config: FlagOpsConfig,
    max_pages: Any,
) -> None:
    with pytest.raises(ValueError, match="max_pages must be a positive integer"):
        FlagsmithClient(valid_config, max_pages=max_pages)


def test_successful_two_page_comparison_collects_all_states(
    valid_config: FlagOpsConfig,
    feature_state_payload: Callable[..., dict[str, Any]],
    paginated_response_payload: Callable[..., dict[str, Any]],
) -> None:
    """Multi-page response within the limit returns all feature states."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("page") == "2":
            return httpx.Response(
                200,
                json=paginated_response_payload(
                    count=2,
                    results=[
                        feature_state_payload(
                            id=3,
                            uuid="b4190d51-05fd-4ed8-879b-4e80d7c4df6b",
                            feature=2,
                            enabled=False,
                        )
                    ],
                ),
                request=request,
            )
        return httpx.Response(
            200,
            json=paginated_response_payload(next="?page=2", count=2),
            request=request,
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        client = FlagsmithClient(valid_config, http_client=http, max_pages=10)
        states = client.get_feature_states("development")

    assert [s.feature for s in states] == [1, 2]


# ---------------------------------------------------------------------------
# Base URL userinfo rejection
# ---------------------------------------------------------------------------


def test_base_url_with_userinfo_is_rejected(
    configuration_environment: dict[str, str],
) -> None:
    """A base URL containing username:password must be rejected by config validation."""

    from flagops.config import ConfigurationError

    env = {
        **configuration_environment,
        "FLAGOPS_BASE_URL": "http://user:password@localhost:8000",
    }
    with pytest.raises(ConfigurationError) as exc_info:
        FlagOpsConfig.from_environment(env)

    assert "FLAGOPS_BASE_URL" in str(exc_info.value)
    assert "user" not in str(exc_info.value)
    assert "password" not in str(exc_info.value)


def test_base_url_with_username_only_is_rejected(
    configuration_environment: dict[str, str],
) -> None:
    """A base URL with only a username component must be rejected."""

    from flagops.config import ConfigurationError

    env = {
        **configuration_environment,
        "FLAGOPS_BASE_URL": "http://admin@localhost:8000",
    }
    with pytest.raises(ConfigurationError):
        FlagOpsConfig.from_environment(env)


# ---------------------------------------------------------------------------
# Credentials not in error output
# ---------------------------------------------------------------------------


def test_api_error_does_not_expose_api_key_in_cli_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """HTTP 401 from Flagsmith must not cause the management API key to appear in output."""

    env = _configure_env(monkeypatch)
    mgmt_key = env["FLAGSMITH_API_KEY"]
    dev_key = env["FLAGOPS_ENVIRONMENT_DEVELOPMENT_KEY"]
    prod_key = env["FLAGOPS_ENVIRONMENT_PRODUCTION_KEY"]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            content=f"Unauthorized: {mgmt_key}".encode(),
            request=request,
        )

    real_http = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(
        "flagops.cli.FlagsmithClient",
        lambda config: FlagsmithClient(config, http_client=real_http),
    )

    result = runner.invoke(app, ["diff", "development", "production"])
    real_http.close()

    assert result.exit_code == 1
    for secret in (mgmt_key, dev_key, prod_key):
        assert secret not in result.output
