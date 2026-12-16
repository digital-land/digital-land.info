import json
import logging
import time
from typing import Optional

import redis
import requests
from requests.adapters import HTTPAdapter
from urllib3.exceptions import ProtocolError

from application.settings import get_settings

logger = logging.getLogger(__name__)

UPSTREAM_TIMEOUT = (3.05, 10)
STALE_CONNECTION_MAX_SECONDS = 0.5
CACHE_TTL_SECONDS = 60 * 60 * 6

_session = requests.Session()
_session.mount("https://", HTTPAdapter(pool_connections=1, pool_maxsize=40))


def _session_get(url: str):
    """
    GET via the pooled session, retrying once only if a reused keep-alive
    connection was closed by the CDN while idle: an immediate ProtocolError.
    Timeouts, DNS/connect/TLS/proxy failures and slow drops are not retried.
    """
    started = time.monotonic()
    try:
        return _session.get(url, timeout=UPSTREAM_TIMEOUT)
    except requests.Timeout:
        raise
    except requests.ConnectionError as e:
        cause = e.args[0] if e.args else None
        elapsed = time.monotonic() - started
        if (
            not isinstance(cause, ProtocolError)
            or elapsed > STALE_CONNECTION_MAX_SECONDS
        ):
            raise
        logger.warning(
            f"entity provenance fetch retrying after dropped connection: {e}"
        )
        return _session.get(url, timeout=UPSTREAM_TIMEOUT)


def _cache_key(entity: int) -> str:
    return f"cache:entity-provenance:{entity}"


def _get_cached(
    redis_client: Optional[redis.Redis],
    entity: int,
) -> Optional[dict]:
    if redis_client is None:
        return None
    try:
        cached = redis_client.get(_cache_key(entity))
        return json.loads(cached) if cached is not None else None
    except redis.exceptions.ConnectionError as redis_ex:
        logger.warning(f"entity provenance cache read failed: {redis_ex}")
        return None
    except Exception as ex:
        logger.warning(f"entity provenance cache read failed for entity={entity}: {ex}")
        return None


def _set_cached(
    redis_client: Optional[redis.Redis],
    entity: int,
    document: dict,
) -> None:
    if redis_client is None:
        return
    try:
        redis_client.setex(_cache_key(entity), CACHE_TTL_SECONDS, json.dumps(document))
    except redis.exceptions.ConnectionError as redis_ex:
        logger.warning(f"entity provenance cache write failed: {redis_ex}")
    except Exception as ex:
        logger.warning(
            f"entity provenance cache write failed for entity={entity}: {ex}"
        )


def get_entity_provenance(
    redis_client: Optional[redis.Redis],
    entity: int,
) -> Optional[dict]:
    """
    Fetch an entity's provenance document (its facts and the statements,
    resources and endpoints that back them), caching it in Redis so repeat
    requests for the same entity don't refetch the CDN. Returns None if no
    document is available for this entity.
    """
    cached = _get_cached(redis_client, entity)
    if cached is not None:
        return cached

    base_url = get_settings().DATA_FILE_URL.rstrip("/")
    url = f"{base_url}/entity-provenance/{entity}.json"

    try:
        response = _session_get(url)
    except requests.RequestException as e:
        logger.warning(f"entity provenance fetch failed for entity={entity}: {e}")
        return None

    if not response.ok:
        # a missing document returns 403, not 404 - treat any non-200 as unavailable.
        return None

    try:
        document = response.json()
    except ValueError as e:
        logger.warning(
            f"entity provenance returned invalid JSON for entity={entity}: {e}"
        )
        return None

    _set_cached(redis_client, entity, document)
    return document
