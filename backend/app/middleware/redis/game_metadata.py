import logging
from collections import OrderedDict
from random import randint
from threading import Lock
from time import monotonic

from pydantic import ValidationError

from ...schemas.games import GameMetadata
from .client import get_heat_redis


logger = logging.getLogger(__name__)
TTL_SECONDS = 300
TTL_JITTER_SECONDS = 30
LOCAL_TTL_SECONDS = 5
LOCAL_MAX_ENTRIES = 1024
local_cache: OrderedDict[str, tuple[float, GameMetadata]] = OrderedDict()
local_cache_lock = Lock()


def metadata_key(slug: str) -> str:
    return f"games:metadata:v2:{slug}"


def delete_metadata(slug: str) -> None:
    try:
        get_heat_redis().delete(metadata_key(slug))
    finally:
        with local_cache_lock:
            local_cache.pop(slug, None)


def read_metadata(slugs: list[str]) -> dict[str, GameMetadata]:
    now = monotonic()
    found = {}
    missing = []
    with local_cache_lock:
        for slug in slugs:
            entry = local_cache.get(slug)
            if entry is not None and entry[0] > now:
                local_cache.move_to_end(slug)
                found[slug] = entry[1]
            else:
                local_cache.pop(slug, None)
                missing.append(slug)

    if not missing:
        return found
    values = get_heat_redis().mget([metadata_key(slug) for slug in missing])
    loaded = {}
    for slug, value in zip(missing, values):
        if value is None:
            continue
        try:
            metadata = GameMetadata.model_validate_json(value)
        except ValidationError:
            logger.warning("Invalid game metadata cache entry for %s", slug)
            continue
        if metadata.slug == slug:
            loaded[slug] = metadata
    expires_at = now + LOCAL_TTL_SECONDS
    with local_cache_lock:
        for slug, metadata in loaded.items():
            current = local_cache.get(slug)
            if current is None or current[0] < expires_at:
                local_cache[slug] = (expires_at, metadata)
                local_cache.move_to_end(slug)
        while len(local_cache) > LOCAL_MAX_ENTRIES:
            local_cache.popitem(last=False)
    return found | loaded


def write_metadata(entries: dict[str, GameMetadata]) -> None:
    if not entries:
        return
    with get_heat_redis().pipeline(transaction=False) as pipe:
        for slug, metadata in entries.items():
            pipe.set(metadata_key(slug), metadata.model_dump_json(), ex=TTL_SECONDS + randint(0, TTL_JITTER_SECONDS))
        pipe.execute()


def prewarm_lock():
    return get_heat_redis().lock("games:metadata:prewarm-lock", timeout=30, blocking=False)
