import logging
from random import randint

from pydantic import ValidationError

from ...schemas.games import GameMetadata
from .client import get_heat_redis


logger = logging.getLogger(__name__)
TTL_SECONDS = 300
TTL_JITTER_SECONDS = 30


def metadata_key(slug: str) -> str:
    return f"games:metadata:v2:{slug}"


def delete_metadata(slug: str) -> None:
    get_heat_redis().delete(metadata_key(slug))


def read_metadata(slugs: list[str]) -> dict[str, GameMetadata]:
    if not slugs:
        return {}
    values = get_heat_redis().mget([metadata_key(slug) for slug in slugs])
    found = {}
    for slug, value in zip(slugs, values):
        if value is None:
            continue
        try:
            metadata = GameMetadata.model_validate_json(value)
        except ValidationError:
            logger.warning("Invalid game metadata cache entry for %s", slug)
            continue
        if metadata.slug == slug:
            found[slug] = metadata
    return found


def write_metadata(entries: dict[str, GameMetadata]) -> None:
    if not entries:
        return
    with get_heat_redis().pipeline(transaction=False) as pipe:
        for slug, metadata in entries.items():
            pipe.set(metadata_key(slug), metadata.model_dump_json(), ex=TTL_SECONDS + randint(0, TTL_JITTER_SECONDS))
        pipe.execute()


def prewarm_lock():
    return get_heat_redis().lock("games:metadata:prewarm-lock", timeout=30, blocking=False)
