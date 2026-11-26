"""Tests for the read-only Flagsmith HTTP client."""

import math
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from flagops.client import (
    FlagsmithClient,
    FlagsmithConnectionError,
    FlagsmithHTTPError,
    FlagsmithResponseError,
    FlagsmithTimeoutError,
)
from flagops.config import FlagOpsConfig
from flagops.models import FeatureState


def _endpoint_path(environment_key: str) -> str:
    return f"/api/v1/environments/{environment_key}/featurestates/"


def _json_response(
    request: httpx.Request,
    payload: dict[str, Any],
    *,
    status_code: int = 200,
) -> httpx.Response:
    return httpx.Response(status_code=status_code, json=payload, request=request)


def test_retrieves_feature_states_with_expected_authentication_and_filter(
    valid_config: FlagOpsConfig,
    management_api_key: str,
    development_sdk_key: str,
    paginated_response_payload: Callable[..., dict[str, Any]],
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return _json_response(request, paginated_response_payload())

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = FlagsmithClient(valid_config, http_client=http_client)
        states = client.get_feature_states(
            "development", feature_name="flagops_demo_feature"
        )

    assert [state.feature for state in states] == [1]
    assert len(requests) == 1
    request = requests[0]
    assert request.method == "GET"
    assert request.url.path == _endpoint_path(development_sdk_key)
    assert request.url.params == httpx.QueryParams(
        {"feature_name": "flagops_demo_feature"}
    )
    assert request.headers["Authorization"] == f"Api-Key {management_api_key}"


def test_omits_feature_name_parameter_when_not_supplied(
    valid_config: FlagOpsConfig,
    production_sdk_key: str,
    paginated_response_payload: Callable[..., dict[str, Any]],
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return _json_response(request, paginated_response_payload())

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        states = FlagsmithClient(valid_config, http_client=http_client).get_feature_states(
            "production"
        )

    assert len(states) == 1
    assert requests[0].url.path == _endpoint_path(production_sdk_key)
    assert "feature_name" not in requests[0].url.params
    assert all(request.method == "GET" for request in requests)


def test_combines_multiple_relative_pagination_pages(
    valid_config: FlagOpsConfig,
    feature_state_payload: Callable[..., dict[str, Any]],
    paginated_response_payload: Callable[..., dict[str, Any]],
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.params.get("page") == "2":
            return _json_response(
                request,
                paginated_response_payload(
                    count=2,
                    results=[
                        feature_state_payload(
                            id=3,
                            uuid="b4190d51-05fd-4ed8-879b-4e80d7c4df6a",
                            feature=2,
                            enabled=False,
                        )
                    ],
                ),
            )
        return _json_response(
            request,
            paginated_response_payload(next="?page=2", count=2),
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        states = FlagsmithClient(valid_config, http_client=http_client).get_feature_states(
            "development"
        )

    assert [state.feature for state in states] == [1, 2]
    assert len(requests) == 2
    assert requests[1].url.params == httpx.QueryParams({"page": "2"})


def test_follows_absolute_same_origin_pagination_url(
    valid_config: FlagOpsConfig,
    feature_state_payload: Callable[..., dict[str, Any]],
    paginated_response_payload: Callable[..., dict[str, Any]],
    development_sdk_key: str,
) -> None:
    requests: list[httpx.Request] = []
    endpoint = f"http://localhost:8000{_endpoint_path(development_sdk_key)}"

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.params.get("page") == "2":
            return _json_response(
                request,
                paginated_response_payload(
                    count=2,
                    results=[
                        feature_state_payload(
                            id=3,
                            uuid="b4190d51-05fd-4ed8-879b-4e80d7c4df6a",
                            feature=2,
                        )
                    ],
                ),
            )
        return _json_response(
            request,
            paginated_response_payload(next=f"{endpoint}?page=2", count=2),
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        states = FlagsmithClient(valid_config, http_client=http_client).get_feature_states(
            "development"
        )

    assert [state.feature for state in states] == [1, 2]
    assert len(requests) == 2


def test_detects_pagination_loop_despite_query_parameter_order(
    valid_config: FlagOpsConfig,
    paginated_response_payload: Callable[..., dict[str, Any]],
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) == 1:
            return _json_response(
                request,
                paginated_response_payload(next="?page=2&cursor=abc"),
            )
        return _json_response(
            request,
            paginated_response_payload(next="?cursor=abc&page=2"),
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = FlagsmithClient(valid_config, http_client=http_client)
        with pytest.raises(FlagsmithResponseError, match="pagination repeated a page"):
            client.get_feature_states("development")

    assert len(requests) == 2


@pytest.mark.parametrize(
    "next_url",
    [
        "https://untrusted.example/api/v1/environments/key/featurestates/?page=2",
        "/different/path/?page=2",
        "http://localhost:9000/api/v1/environments/test-development-sdk-key/featurestates/?page=2",
        "ftp://localhost:8000/api/v1/environments/test-development-sdk-key/featurestates/?page=2",
        "http://user:password@localhost:8000/api/v1/environments/test-development-sdk-key/featurestates/?page=2",
        "?page=2#fragment",
        "\n?page=2",
        "?page=%ZZ",
        "http://localhost:not-a-port/api/v1/environments/test-development-sdk-key/featurestates/?page=2",
    ],
)
def test_rejects_unsafe_pagination_without_contacting_another_origin(
    valid_config: FlagOpsConfig,
    management_api_key: str,
    paginated_response_payload: Callable[..., dict[str, Any]],
    next_url: str,
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return _json_response(request, paginated_response_payload(next=next_url))

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = FlagsmithClient(valid_config, http_client=http_client)
        with pytest.raises(FlagsmithResponseError, match="unsafe pagination link") as error:
            client.get_feature_states("development")

    assert len(requests) == 1
    assert requests[0].url.host == "localhost"
    assert requests[0].headers["Authorization"] == f"Api-Key {management_api_key}"
    assert management_api_key not in str(error.value)


def test_does_not_follow_redirects(
    valid_config: FlagOpsConfig,
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            status_code=302,
            headers={"Location": "https://untrusted.example/"},
            request=request,
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = FlagsmithClient(valid_config, http_client=http_client)
        with pytest.raises(FlagsmithHTTPError, match="Flagsmith API returned an HTTP error"):
            client.get_feature_states("development")

    assert len(requests) == 1
    assert requests[0].url.host == "localhost"


@pytest.mark.parametrize("status_code", [401, 403, 404, 500])
def test_http_errors_are_safe(
    valid_config: FlagOpsConfig,
    management_api_key: str,
    status_code: int,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status_code=status_code,
            content=f"raw error containing {management_api_key}".encode(),
            request=request,
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = FlagsmithClient(valid_config, http_client=http_client)
        with pytest.raises(FlagsmithHTTPError) as error:
            client.get_feature_states("development")

    assert str(error.value) == "Flagsmith API returned an HTTP error."
    assert management_api_key not in str(error.value)


def test_connection_errors_are_safe(valid_config: FlagOpsConfig) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection failed", request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = FlagsmithClient(valid_config, http_client=http_client)
        with pytest.raises(FlagsmithConnectionError) as error:
            client.get_feature_states("development")

    assert str(error.value) == "Unable to connect to Flagsmith."


def test_timeout_errors_are_safe(valid_config: FlagOpsConfig) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("request timed out", request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = FlagsmithClient(valid_config, http_client=http_client)
        with pytest.raises(FlagsmithTimeoutError) as error:
            client.get_feature_states("development")

    assert str(error.value) == "Flagsmith request timed out."


@pytest.mark.parametrize("content", [b"not json", b"\xff"])
def test_invalid_json_responses_are_safe(
    valid_config: FlagOpsConfig,
    content: bytes,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code=200, content=content, request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = FlagsmithClient(valid_config, http_client=http_client)
        with pytest.raises(FlagsmithResponseError) as error:
            client.get_feature_states("development")

    assert str(error.value) == "Flagsmith API returned invalid JSON."


def test_invalid_pydantic_response_is_safe(valid_config: FlagOpsConfig) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json_response(
            request,
            {"count": "one", "next": None, "previous": None, "results": []},
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = FlagsmithClient(valid_config, http_client=http_client)
        with pytest.raises(FlagsmithResponseError) as error:
            client.get_feature_states("development")

    assert str(error.value) == "Flagsmith API returned an invalid feature-state response."


def test_internal_http_client_is_closed_by_close(valid_config: FlagOpsConfig) -> None:
    client = FlagsmithClient(valid_config)
    internal_http_client = client._http

    client.close()

    assert internal_http_client.is_closed


def test_internal_http_client_is_closed_by_context_manager(
    valid_config: FlagOpsConfig,
) -> None:
    with FlagsmithClient(valid_config) as client:
        internal_http_client = client._http
        assert not internal_http_client.is_closed

    assert internal_http_client.is_closed


def test_injected_http_client_is_not_closed_by_close(valid_config: FlagOpsConfig) -> None:
    with httpx.Client(transport=httpx.MockTransport(lambda request: _json_response(request, {}))) as http_client:
        client = FlagsmithClient(valid_config, http_client=http_client)
        client.close()

        assert not http_client.is_closed


def test_injected_http_client_is_not_closed_by_context_manager(
    valid_config: FlagOpsConfig,
) -> None:
    with httpx.Client(transport=httpx.MockTransport(lambda request: _json_response(request, {}))) as http_client:
        with FlagsmithClient(valid_config, http_client=http_client):
            pass

        assert not http_client.is_closed


@pytest.mark.parametrize(
    "timeout_seconds",
    [
        pytest.param(0, id="zero"),
        pytest.param(-1, id="negative"),
        pytest.param(True, id="boolean"),
        pytest.param(math.nan, id="nan"),
        pytest.param(math.inf, id="positive-infinity"),
        pytest.param(-math.inf, id="negative-infinity"),
        pytest.param(10**10000, id="overflowing-integer"),
    ],
)
def test_invalid_timeout_values_are_rejected(
    valid_config: FlagOpsConfig,
    timeout_seconds: int | float,
) -> None:
    with pytest.raises(ValueError, match="finite value greater than zero"):
        FlagsmithClient(valid_config, timeout_seconds=timeout_seconds)


def test_positive_finite_timeout_is_accepted(valid_config: FlagOpsConfig) -> None:
    client = FlagsmithClient(valid_config, timeout_seconds=0.1)

    try:
        assert repr(client) == "FlagsmithClient(timeout_seconds=0.1)"
    finally:
        client.close()


def test_client_representation_and_api_errors_hide_credentials(
    valid_config: FlagOpsConfig,
    management_api_key: str,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code=500, request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = FlagsmithClient(valid_config, http_client=http_client)
        assert management_api_key not in repr(client)

        with pytest.raises(FlagsmithHTTPError) as error:
            client.get_feature_states("development")

    assert management_api_key not in str(error.value)
