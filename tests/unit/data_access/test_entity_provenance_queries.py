import json
from http.client import RemoteDisconnected
from unittest.mock import MagicMock, Mock, patch

import redis
from urllib3.exceptions import MaxRetryError, NewConnectionError, ProtocolError

from application.data_access import entity_provenance_queries as epq
from application.data_access.entity_provenance_queries import get_entity_provenance

SAMPLE_DOCUMENT = {"entity": 1, "dataset": "greenspace", "facts": []}


def stale_connection_error():
    """What requests raises when a reused keep-alive socket was closed by the CDN."""
    return epq.requests.ConnectionError(
        ProtocolError(
            "Connection aborted.",
            RemoteDisconnected("Remote end closed connection without response"),
        )
    )


def new_connection_error():
    """What requests raises for DNS / connection refused failures."""
    return epq.requests.ConnectionError(
        MaxRetryError(
            None, "/", NewConnectionError(None, "Failed to establish a new connection")
        )
    )


def ok_response(document=SAMPLE_DOCUMENT):
    return Mock(ok=True, status_code=200, json=Mock(return_value=document))


# -- _session_get -------------------------------------------------------


def test_session_get_returns_response_on_success():
    with patch.object(epq._session, "get", return_value=ok_response()) as upstream_get:
        response = epq._session_get(
            "https://files.example.test/entity-provenance/1.json"
        )

    assert response.json() == SAMPLE_DOCUMENT
    upstream_get.assert_called_once()


def test_session_get_does_not_retry_timeout():
    with patch.object(
        epq._session, "get", side_effect=epq.requests.ConnectTimeout("timed out")
    ) as upstream_get:
        try:
            epq._session_get("https://files.example.test/entity-provenance/1.json")
        except epq.requests.Timeout:
            pass

    upstream_get.assert_called_once()


def test_session_get_retries_once_on_fast_dropped_connection():
    """
    A pooled keep-alive connection closed by the CDN while idle is retried
    once on a fresh connection rather than surfacing as an error.
    """
    with patch.object(
        epq._session,
        "get",
        side_effect=[stale_connection_error(), ok_response()],
    ) as upstream_get:
        response = epq._session_get(
            "https://files.example.test/entity-provenance/1.json"
        )

    assert response.json() == SAMPLE_DOCUMENT
    assert upstream_get.call_count == 2


def test_session_get_logs_warning_on_retry(caplog):
    with patch.object(
        epq._session,
        "get",
        side_effect=[stale_connection_error(), ok_response()],
    ), caplog.at_level("WARNING", logger=epq.logger.name):
        epq._session_get("https://files.example.test/entity-provenance/1.json")

    assert "retrying after dropped connection" in caplog.text


def test_session_get_does_not_retry_slow_dropped_connection():
    """
    If the CDN held the request before dropping it, a retry would exceed
    the upstream time budget, so it is not attempted.
    """
    with patch.object(
        epq._session, "get", side_effect=stale_connection_error()
    ) as upstream_get, patch.object(
        epq.time,
        "monotonic",
        side_effect=[0.0, epq.STALE_CONNECTION_MAX_SECONDS + 9],
    ):
        try:
            epq._session_get("https://files.example.test/entity-provenance/1.json")
        except epq.requests.ConnectionError:
            pass

    upstream_get.assert_called_once()


def test_session_get_does_not_retry_non_protocol_connection_error():
    with patch.object(
        epq._session, "get", side_effect=new_connection_error()
    ) as upstream_get:
        try:
            epq._session_get("https://files.example.test/entity-provenance/1.json")
        except epq.requests.ConnectionError:
            pass

    upstream_get.assert_called_once()


def test_session_get_propagates_when_retry_also_fails():
    with patch.object(
        epq._session,
        "get",
        side_effect=[stale_connection_error(), stale_connection_error()],
    ) as upstream_get:
        raised = False
        try:
            epq._session_get("https://files.example.test/entity-provenance/1.json")
        except epq.requests.ConnectionError:
            raised = True

    assert raised
    assert upstream_get.call_count == 2


# -- get_entity_provenance -----------------------------------------------


@patch.object(epq, "get_settings")
def test_get_entity_provenance_builds_url_from_data_file_url(mock_get_settings):
    mock_get_settings.return_value = Mock(DATA_FILE_URL="https://files.example.test/")

    with patch.object(
        epq, "_session_get", return_value=ok_response()
    ) as mock_session_get:
        get_entity_provenance(None, 1)

    mock_session_get.assert_called_once_with(
        "https://files.example.test/entity-provenance/1.json"
    )


@patch.object(epq, "get_settings")
def test_get_entity_provenance_returns_parsed_document_on_success(mock_get_settings):
    mock_get_settings.return_value = Mock(DATA_FILE_URL="https://files.example.test")

    with patch.object(epq, "_session_get", return_value=ok_response()):
        document = get_entity_provenance(None, 1)

    assert document == SAMPLE_DOCUMENT


@patch.object(epq, "get_settings")
def test_get_entity_provenance_returns_none_on_non_200_response(mock_get_settings):
    """A missing document returns 403, not 404 - any non-200 is treated as unavailable."""
    mock_get_settings.return_value = Mock(DATA_FILE_URL="https://files.example.test")
    forbidden = Mock(ok=False, status_code=403)

    with patch.object(epq, "_session_get", return_value=forbidden):
        assert get_entity_provenance(None, 1) is None


@patch.object(epq, "get_settings")
def test_get_entity_provenance_returns_none_on_invalid_json(mock_get_settings):
    mock_get_settings.return_value = Mock(DATA_FILE_URL="https://files.example.test")
    bad_json = Mock(ok=True, status_code=200, json=Mock(side_effect=ValueError("bad")))

    with patch.object(epq, "_session_get", return_value=bad_json):
        assert get_entity_provenance(None, 1) is None


@patch.object(epq, "get_settings")
def test_get_entity_provenance_returns_none_on_request_exception(mock_get_settings):
    mock_get_settings.return_value = Mock(DATA_FILE_URL="https://files.example.test")

    with patch.object(
        epq, "_session_get", side_effect=epq.requests.ConnectTimeout("timed out")
    ):
        assert get_entity_provenance(None, 1) is None


@patch.object(epq, "get_settings")
def test_get_entity_provenance_skips_caching_when_redis_client_is_none(
    mock_get_settings,
):
    mock_get_settings.return_value = Mock(DATA_FILE_URL="https://files.example.test")

    with patch.object(epq, "_session_get", return_value=ok_response()):
        document = get_entity_provenance(None, 1)

    assert document == SAMPLE_DOCUMENT


@patch.object(epq, "get_settings")
def test_get_entity_provenance_returns_cached_document_without_fetching(
    mock_get_settings,
):
    redis_client = MagicMock()
    redis_client.get.return_value = json.dumps(SAMPLE_DOCUMENT)

    with patch.object(epq, "_session_get") as mock_session_get:
        document = get_entity_provenance(redis_client, 1)

    assert document == SAMPLE_DOCUMENT
    mock_session_get.assert_not_called()
    mock_get_settings.assert_not_called()


@patch.object(epq, "get_settings")
def test_get_entity_provenance_caches_document_after_fetching(mock_get_settings):
    mock_get_settings.return_value = Mock(DATA_FILE_URL="https://files.example.test")
    redis_client = MagicMock()
    redis_client.get.return_value = None

    with patch.object(epq, "_session_get", return_value=ok_response()):
        get_entity_provenance(redis_client, 1)

    cache_key, ttl, stored_value = redis_client.setex.call_args.args
    assert cache_key == "cache:entity-provenance:1"
    assert ttl == epq.CACHE_TTL_SECONDS
    assert json.loads(stored_value) == SAMPLE_DOCUMENT


@patch.object(epq, "get_settings")
def test_get_entity_provenance_falls_through_on_cache_read_failure(mock_get_settings):
    mock_get_settings.return_value = Mock(DATA_FILE_URL="https://files.example.test")
    redis_client = MagicMock()
    redis_client.get.side_effect = redis.exceptions.ConnectionError("redis is down")

    with patch.object(epq, "_session_get", return_value=ok_response()):
        document = get_entity_provenance(redis_client, 1)

    assert document == SAMPLE_DOCUMENT


@patch.object(epq, "get_settings")
def test_get_entity_provenance_continues_when_cache_write_fails(mock_get_settings):
    mock_get_settings.return_value = Mock(DATA_FILE_URL="https://files.example.test")
    redis_client = MagicMock()
    redis_client.get.return_value = None
    redis_client.setex.side_effect = redis.exceptions.ConnectionError("redis is down")

    with patch.object(epq, "_session_get", return_value=ok_response()):
        document = get_entity_provenance(redis_client, 1)

    assert document == SAMPLE_DOCUMENT
