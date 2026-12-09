from http.client import RemoteDisconnected
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from fastapi import HTTPException
from urllib3.exceptions import MaxRetryError, NewConnectionError, ProtocolError

from application.routers import os_map_proxy
from application.routers.os_map_proxy import (
    _get_cached_os_token,
    _is_allowed_path,
    _is_allowed_origin,
    _rewrite_os_urls,
    get_os_map_resource,
)


def req(headers):
    return SimpleNamespace(headers=headers)


def fake_request(headers=None):
    return SimpleNamespace(
        headers=headers or {"sec-fetch-site": "same-origin"},
        query_params={},
        url=SimpleNamespace(scheme="https", netloc="planning.data.gov.uk"),
    )


def reset_token_cache():
    os_map_proxy._token_cache["access_token"] = None
    os_map_proxy._token_cache["expires_at"] = 0


def test_is_allowed_origin_trusts_same_origin_sec_fetch_site():
    """
    Sec-Fetch-Site can't be set by page JS, so it's trusted when present.
    """
    assert _is_allowed_origin(req({"sec-fetch-site": "same-origin"})) is True
    assert _is_allowed_origin(req({"sec-fetch-site": "cross-site"})) is False
    assert _is_allowed_origin(req({"sec-fetch-site": "none"})) is False


def test_is_allowed_origin_falls_back_to_origin_referer_host_match():
    """
    Browsers that omit Sec-Fetch-Site are checked against Origin/Referer instead.
    """
    assert (
        _is_allowed_origin(
            req(
                {
                    "host": "planning.data.gov.uk",
                    "origin": "https://planning.data.gov.uk",
                }
            )
        )
        is True
    )
    assert (
        _is_allowed_origin(
            req({"host": "planning.data.gov.uk", "origin": "https://evil.example"})
        )
        is False
    )


def test_is_allowed_origin_rejects_when_no_origin_signal_present():
    """
    With neither Sec-Fetch-Site nor Origin/Referer, the request is rejected.
    """
    assert _is_allowed_origin(req({"host": "planning.data.gov.uk"})) is False


@pytest.mark.parametrize("header", ["origin", "referer"], ids=["origin", "referer"])
def test_is_allowed_origin_accepts_allowlisted_cross_origin_pages(header):
    """
    Submit's map pages are same-site, not same-origin, so they're let in
    by the Origin/Referer allowlist.
    """
    value = "https://provide.planning.data.gov.uk"
    if header == "referer":
        value += "/organisations/local-authority:ABC/dataset/overview"
    assert (
        _is_allowed_origin(
            req(
                {
                    "sec-fetch-site": "same-site",
                    "host": "www.planning.data.gov.uk",
                    header: value,
                }
            )
        )
        is True
    )


@pytest.mark.parametrize(
    "origin",
    [
        "https://evil.example",
        "http://provide.planning.data.gov.uk",
        "https://provide.planning.data.gov.uk.evil.example",
        "https://other.planning.data.gov.uk",
    ],
)
def test_is_allowed_origin_rejects_origins_not_on_the_allowlist(origin):
    """
    Cross-site and same-site pages are rejected unless their exact
    scheme and host are allowlisted.
    """
    assert (
        _is_allowed_origin(
            req(
                {
                    "sec-fetch-site": "cross-site",
                    "host": "www.planning.data.gov.uk",
                    "origin": origin,
                }
            )
        )
        is False
    )


PROXY_BASE_URL = "https://planning.data.gov.uk/os/maps/"


def test_rewrite_os_urls_rewrites_matching_strings_to_an_absolute_url():
    """
    api.os.uk/maps URLs become absolute proxy URLs, not relative paths:
    MapLibre fetches tiles from a Web Worker, where a relative path can't be
    resolved to a fetchable request.
    """
    assert (
        _rewrite_os_urls(
            "https://api.os.uk/maps/vector/v1/vts/tile/1/2/3.pbf", PROXY_BASE_URL
        )
        == "https://planning.data.gov.uk/os/maps/vector/v1/vts/tile/1/2/3.pbf"
    )


def test_rewrite_os_urls_leaves_unrelated_strings_untouched():
    """
    Strings that aren't api.os.uk/maps URLs pass through unchanged.
    """
    assert (
        _rewrite_os_urls("https://example.com/not-os", PROXY_BASE_URL)
        == "https://example.com/not-os"
    )


def test_rewrite_os_urls_recurses_through_lists_and_dicts():
    """
    The TileJSON metadata document nests URLs inside lists/dicts, not just at the top level.
    """
    value = {
        "tiles": ["https://api.os.uk/maps/vector/v1/vts/tile/{z}/{x}/{y}.pbf"],
        "name": "esri",
    }
    assert _rewrite_os_urls(value, PROXY_BASE_URL) == {
        "tiles": [
            "https://planning.data.gov.uk/os/maps/vector/v1/vts/tile/{z}/{x}/{y}.pbf"
        ],
        "name": "esri",
    }


def test_get_cached_os_token_caches_a_valid_token():
    """
    A well-formed token response is cached and reused rather than re-minted
    on every call.
    """
    reset_token_cache()
    with patch.object(
        os_map_proxy,
        "get_os_oauth2_token",
        return_value={"access_token": "abc", "expires_in": 300},
    ) as mock_mint:
        assert _get_cached_os_token() == "abc"
        assert _get_cached_os_token() == "abc"
        mock_mint.assert_called_once()
    reset_token_cache()


def test_get_cached_os_token_raises_when_expires_in_missing():
    """
    A 200 response missing expires_in must be treated as a failed mint, not
    cached with an un-expirable token. The error must not echo access_token,
    since it ends up in application logs.
    """
    reset_token_cache()
    with patch.object(
        os_map_proxy,
        "get_os_oauth2_token",
        return_value={"access_token": "super-secret-token"},
    ):
        with pytest.raises(ConnectionError) as exc_info:
            _get_cached_os_token()
    assert "super-secret-token" not in str(exc_info.value)
    reset_token_cache()


def test_get_cached_os_token_raises_when_expires_in_not_numeric():
    """
    A non-numeric expires_in (e.g. null) must also be treated as a failed mint
    """
    reset_token_cache()
    with patch.object(
        os_map_proxy,
        "get_os_oauth2_token",
        return_value={"access_token": "super-secret-token", "expires_in": None},
    ):
        with pytest.raises(ConnectionError) as exc_info:
            _get_cached_os_token()
    assert "super-secret-token" not in str(exc_info.value)
    reset_token_cache()


def test_get_os_map_resource_returns_502_on_invalid_upstream_json():
    """
    A malformed JSON body from OS must degrade to the same clean 502 every
    other upstream failure in this proxy returns, not an unhandled 500.
    """
    upstream_response = Mock(ok=True, status_code=200, content=b"not json")
    upstream_response.headers = {"content-type": "application/json"}
    upstream_response.json.side_effect = ValueError("invalid json")

    with patch.object(
        os_map_proxy, "_get_cached_os_token", return_value="token"
    ), patch.object(os_map_proxy._session, "get", return_value=upstream_response):
        with pytest.raises(HTTPException) as exc_info:
            get_os_map_resource(fake_request(), "vector/v1/vts")

    assert exc_info.value.status_code == 502


@pytest.mark.parametrize(
    "path",
    [
        "vector/v1/vts",
        "vector/v1/vts/tile/7/42/63.pbf",
        "vector/v1/vts/resources/sprites/sprite.json",
        "vector/v1/vts/resources/sprites/sprite@2x.png",
        "vector/v1/vts/resources/fonts/Source Sans Pro Regular/0-255.pbf",
        "vector/v1/vts/resources/fonts/Arial Bold,Arial Regular/256-511.pbf",
    ],
)
def test_is_allowed_path_accepts_basemap_resources(path):
    assert _is_allowed_path(path) is True


@pytest.mark.parametrize(
    "path",
    [
        "../search/places/v1/nearest",
        "vector/v1/vts/../../search/places/v1/postcode",
        "vector/v1/vts/tile/../../../../search/places/v1/nearest",
        "vector/v1/vts/resources/fonts/../../../../search/0-255.pbf",
        "vector/v1/vts/resources/fonts/a/../../0-255.pbf",
        "search/places/v1/nearest",
        "raster/v1/zxy/Light_3857/7/63/42.png",
        "vector/v1/vts/resources/styles",
        "vector/v1/vts/",
        "",
    ],
)
def test_is_allowed_path_rejects_everything_else(path):
    assert _is_allowed_path(path) is False


def test_get_os_map_resource_404s_disallowed_path_without_calling_upstream():
    with patch.object(os_map_proxy, "_get_cached_os_token") as get_token, patch.object(
        os_map_proxy._session, "get"
    ) as upstream_get:
        with pytest.raises(HTTPException) as exc_info:
            get_os_map_resource(fake_request(), "../search/places/v1/nearest")

    assert exc_info.value.status_code == 404
    get_token.assert_not_called()
    upstream_get.assert_not_called()


def test_get_os_map_resource_drops_client_query_params():
    upstream_response = Mock(ok=True, status_code=200, content=b"tile")
    upstream_response.headers = {"content-type": "application/x-protobuf"}
    request = fake_request()
    request.query_params = {"point": "1,2", "radius": "50", "srs": "EPSG:27700"}

    with patch.object(
        os_map_proxy, "_get_cached_os_token", return_value="token"
    ), patch.object(
        os_map_proxy._session, "get", return_value=upstream_response
    ) as upstream_get:
        get_os_map_resource(request, "vector/v1/vts/tile/7/42/63.pbf")

    upstream_get.assert_called_once()
    args, kwargs = upstream_get.call_args
    assert args[0] == "https://api.os.uk/maps/vector/v1/vts/tile/7/42/63.pbf"
    assert kwargs["params"] == {"srs": "3857", "key": "null"}


@pytest.mark.parametrize(
    "raw_path",
    [
        "/os/maps/%2e%2e/search/places/v1/nearest?point=1,2&radius=55",
        "/os/maps/%2E%2E/search/places/v1/postcode?postcode=ZZ99ZZ",
        "/os/maps/vector/v1/vts/%2e%2e/%2e%2e/%2e%2e/search/places/v1/nearest",
        "/os/maps/..%2fsearch/places/v1/nearest",
        "/os/maps/%2e%2e%2fsearch/places/v1/nearest",
    ],
)
def test_dot_segment_escape_never_reaches_upstream(raw_path):
    """
    Reproduces the reported exploit through the real router: an encoded
    dot-segment after /os/maps/ must not be forwarded to api.os.uk.
    """
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(os_map_proxy.router, prefix="/os")
    client = TestClient(app)

    with patch.object(
        os_map_proxy, "_get_cached_os_token", return_value="token"
    ), patch.object(os_map_proxy._session, "get") as upstream_get:
        response = client.get(
            raw_path,
            headers={
                "referer": "http://testserver/map/",
                "sec-fetch-site": "same-origin",
            },
        )

    assert response.status_code == 404
    upstream_get.assert_not_called()


TILE_PATH = "vector/v1/vts/tile/15/10809/16391.pbf"


@pytest.mark.parametrize(
    "timeout_error",
    [
        os_map_proxy.requests.ReadTimeout("Read timed out"),
        os_map_proxy.requests.ConnectTimeout("Connect timed out"),
    ],
)
def test_get_os_map_resource_returns_uncached_504_on_upstream_timeout(timeout_error):
    """
    A slow OS response is returned as a 504 rather than raised as an
    HTTPException, so Sentry doesn't report every slow tile as an error,
    and the failure isn't cached by the browser.
    """
    with patch.object(
        os_map_proxy, "_get_cached_os_token", return_value="token"
    ), patch.object(os_map_proxy._session, "get", side_effect=timeout_error):
        response = get_os_map_resource(fake_request(), TILE_PATH)

    assert response.status_code == 504
    assert response.headers["cache-control"] == "no-store"


def test_get_os_map_resource_logs_timeout_as_warning_not_error(caplog):
    """
    ERROR logs become Sentry events, so a timeout must log below that level.
    """
    with patch.object(
        os_map_proxy, "_get_cached_os_token", return_value="token"
    ), patch.object(
        os_map_proxy._session,
        "get",
        side_effect=os_map_proxy.requests.ReadTimeout("Read timed out"),
    ), caplog.at_level(
        "WARNING", logger=os_map_proxy.logger.name
    ):
        get_os_map_resource(fake_request(), TILE_PATH)

    assert [r.levelname for r in caplog.records] == ["WARNING"]


def test_get_os_map_resource_still_raises_502_on_other_request_errors():
    """
    Non-timeout failures (e.g. connection refused) are still reported as 502s.
    """
    with patch.object(
        os_map_proxy, "_get_cached_os_token", return_value="token"
    ), patch.object(
        os_map_proxy._session,
        "get",
        side_effect=os_map_proxy.requests.ConnectionError("refused"),
    ):
        with pytest.raises(HTTPException) as exc_info:
            get_os_map_resource(fake_request(), TILE_PATH)

    assert exc_info.value.status_code == 502


def test_get_os_map_resource_uses_split_connect_and_read_timeouts():
    upstream_response = Mock(ok=True, status_code=200, content=b"tile")
    upstream_response.headers = {"content-type": "application/x-protobuf"}

    with patch.object(
        os_map_proxy, "_get_cached_os_token", return_value="token"
    ), patch.object(
        os_map_proxy._session, "get", return_value=upstream_response
    ) as upstream_get:
        get_os_map_resource(fake_request(), TILE_PATH)

    connect_timeout, read_timeout = upstream_get.call_args.kwargs["timeout"]
    assert connect_timeout < read_timeout


def stale_connection_error():
    """What requests raises when a reused keep-alive socket was closed by OS."""
    return os_map_proxy.requests.ConnectionError(
        ProtocolError(
            "Connection aborted.",
            RemoteDisconnected("Remote end closed connection without response"),
        )
    )


def new_connection_error():
    """What requests raises for DNS / connection refused failures."""
    return os_map_proxy.requests.ConnectionError(
        MaxRetryError(
            None, "/", NewConnectionError(None, "Failed to establish a new connection")
        )
    )


def test_get_os_map_resource_retries_once_on_dropped_connection():
    """
    A pooled keep-alive connection closed by OS while idle is retried once
    on a fresh connection rather than surfacing as a 502.
    """
    upstream_response = Mock(ok=True, status_code=200, content=b"tile")
    upstream_response.headers = {"content-type": "application/x-protobuf"}

    with patch.object(
        os_map_proxy, "_get_cached_os_token", return_value="token"
    ), patch.object(
        os_map_proxy._session,
        "get",
        side_effect=[stale_connection_error(), upstream_response],
    ) as upstream_get:
        response = get_os_map_resource(fake_request(), TILE_PATH)

    assert response.status_code == 200
    assert upstream_get.call_count == 2


def test_get_os_map_resource_logs_retry_on_dropped_connection(caplog):
    upstream_response = Mock(ok=True, status_code=200, content=b"tile")
    upstream_response.headers = {"content-type": "application/x-protobuf"}

    with patch.object(
        os_map_proxy, "_get_cached_os_token", return_value="token"
    ), patch.object(
        os_map_proxy._session,
        "get",
        side_effect=[stale_connection_error(), upstream_response],
    ), caplog.at_level(
        "WARNING", logger=os_map_proxy.logger.name
    ):
        get_os_map_resource(fake_request(), TILE_PATH)

    assert "retrying after dropped connection" in caplog.text


def test_get_os_map_resource_returns_502_when_retry_also_fails():
    with patch.object(
        os_map_proxy, "_get_cached_os_token", return_value="token"
    ), patch.object(
        os_map_proxy._session,
        "get",
        side_effect=[stale_connection_error(), stale_connection_error()],
    ) as upstream_get:
        with pytest.raises(HTTPException) as exc_info:
            get_os_map_resource(fake_request(), TILE_PATH)

    assert exc_info.value.status_code == 502
    assert upstream_get.call_count == 2


def test_get_os_map_resource_does_not_retry_new_connection_failures():
    """
    DNS, connection refused, TLS and proxy failures won't be fixed by an
    immediate retry, so they go straight to a 502.
    """
    with patch.object(
        os_map_proxy, "_get_cached_os_token", return_value="token"
    ), patch.object(
        os_map_proxy._session, "get", side_effect=new_connection_error()
    ) as upstream_get:
        with pytest.raises(HTTPException) as exc_info:
            get_os_map_resource(fake_request(), TILE_PATH)

    assert exc_info.value.status_code == 502
    assert upstream_get.call_count == 1


def test_get_os_map_resource_does_not_retry_slow_dropped_connection():
    """
    If OS held the request before dropping it, a retry would exceed the
    upstream time budget, so it is not attempted.
    """
    with patch.object(
        os_map_proxy, "_get_cached_os_token", return_value="token"
    ), patch.object(
        os_map_proxy._session, "get", side_effect=stale_connection_error()
    ) as upstream_get, patch.object(
        os_map_proxy.time,
        "monotonic",
        side_effect=[0.0, os_map_proxy.STALE_CONNECTION_MAX_SECONDS + 9],
    ):
        with pytest.raises(HTTPException) as exc_info:
            get_os_map_resource(fake_request(), TILE_PATH)

    assert exc_info.value.status_code == 502
    assert upstream_get.call_count == 1


def test_get_os_map_resource_does_not_retry_timeouts():
    with patch.object(
        os_map_proxy, "_get_cached_os_token", return_value="token"
    ), patch.object(
        os_map_proxy._session,
        "get",
        side_effect=os_map_proxy.requests.ConnectTimeout("timed out"),
    ) as upstream_get:
        response = get_os_map_resource(fake_request(), TILE_PATH)

    assert response.status_code == 504
    assert upstream_get.call_count == 1
