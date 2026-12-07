import logging
from threading import Lock

from fastapi import BackgroundTasks
from redis import RedisError
from sqlalchemy.exc import SQLAlchemyError

from ..middleware.redis import game_heat, game_metadata
from ..repositories import games
from ..schemas.games import GameMetadata
from .exceptions import ServiceError
from .games import build_game_detail


logger = logging.getLogger(__name__)
PREWARM_LIMIT = 100
prewarm_in_progress = Lock()


def get_hot_feed(
    viewer_id: str | None, limit: int, as_of: str | None, offset: int,
    before: tuple[int, str] | None, background_tasks: BackgroundTasks,
) -> dict:
    if before is not None:
        page = get_cumulative_feed(viewer_id, limit, before)
        return add_metadata(page, background_tasks, prewarm=False)
    try:
        snapshot = as_of or game_heat.get_current_snapshot()
        page = get_snapshot_page(viewer_id, limit, snapshot, offset)
    except RedisError:
        logger.exception("Failed to read game heat snapshot")
        if as_of is not None:
            raise ServiceError(503, "热榜暂时不可用，请重试。") from None
        return get_cumulative_feed(viewer_id, limit, None, include_metadata=True)
    else:
        if page is None and as_of is not None:
            raise ServiceError(410, "热榜快照已过期，请从第一页重新请求。")
        if page is not None and (page["items"] or as_of is not None):
            return add_metadata(page, background_tasks, prewarm=as_of is None)
    page = get_cumulative_feed(viewer_id, limit, None)
    return add_metadata(page, background_tasks, prewarm=True)


def get_snapshot_page(viewer_id: str | None, limit: int, as_of: str, offset: int) -> dict | None:
    items = []
    position = offset
    size = limit + 1
    while True:
        ranks = game_heat.read_snapshot(as_of, position, size)
        if ranks is None:
            return None
        if not ranks:
            break
        rows = games.get_published_games_by_slugs(viewer_id, [slug for slug, _ in ranks])
        by_slug = {row.slug: row for row in rows}
        for slug, score in ranks:
            if slug in by_slug:
                if len(items) == limit:
                    return snapshot_response(as_of, items, position)
                items.append(build_feed_item(by_slug[slug], score))
            position += 1
        if len(ranks) < size:
            break
    return snapshot_response(as_of, items, None)


def snapshot_response(as_of: str, items: list[dict], next_offset: int | None) -> dict:
    return {
        "source": "rolling", "as_of": as_of, "items": items,
        "next_offset": next_offset, "next_cursor": None, "has_more": next_offset is not None,
    }


def get_cumulative_feed(
    viewer_id: str | None, limit: int, before: tuple[int, str] | None, *, include_metadata: bool = False,
) -> dict:
    rows = games.get_games_by_popularity(viewer_id, limit + 1, before, include_metadata=include_metadata)
    next_cursor = None
    if len(rows) > limit:
        last_row = rows[limit - 1]
        last_game = last_row[0] if include_metadata else last_row
        next_cursor = {"before_score": last_game.popularity, "before_slug": last_game.slug}
    if include_metadata:
        items = [{**build_game_detail(*row), "heat_score": row[0].popularity} for row in rows[:limit]]
    else:
        items = [build_feed_item(row, row.popularity) for row in rows[:limit]]
    return {
        "source": "cumulative", "as_of": None,
        "items": items,
        "next_offset": None, "next_cursor": next_cursor, "has_more": next_cursor is not None,
    }


def build_feed_item(row, score: int) -> dict:
    return {
        "slug": row.slug, "play_count": row.play_count, "like_count": row.like_count,
        "liked": row.liked, "favorited": row.favorited, "heat_score": score,
    }


def add_metadata(page: dict, background_tasks: BackgroundTasks, *, prewarm: bool) -> dict:
    slugs = [item["slug"] for item in page["items"]]
    if not slugs:
        return page

    try:
        cached = game_metadata.read_metadata(slugs)
    except RedisError:
        logger.warning("Game metadata cache read failed", exc_info=True)
        metadata = games.get_published_game_metadata(slugs)
    else:
        missing = [slug for slug in slugs if slug not in cached]
        loaded = games.get_published_game_metadata(missing) if missing else {}
        if loaded:
            if prewarm and not cached:
                background_tasks.add_task(prewarm_metadata, loaded, page["as_of"])
            else:
                background_tasks.add_task(cache_metadata, loaded)
        metadata = cached | loaded

    page["items"] = [
        {**metadata[item["slug"]].model_dump(), **item}
        for item in page["items"] if item["slug"] in metadata
    ]
    return page


def cache_metadata(entries: dict[str, GameMetadata]) -> None:
    try:
        game_metadata.write_metadata(entries)
    except RedisError:
        logger.warning("Game metadata cache write failed", exc_info=True)


def prewarm_metadata(page_metadata: dict[str, GameMetadata], as_of: str | None) -> None:
    if not prewarm_in_progress.acquire(blocking=False):
        return
    try:
        redis_lock = game_metadata.prewarm_lock()
        if not redis_lock.acquire():
            return
        try:
            # A previous caller may have finished while this response was being sent.
            cached = game_metadata.read_metadata(list(page_metadata))
            entries = {slug: data for slug, data in page_metadata.items() if slug not in cached}
            if not cached:
                remaining = PREWARM_LIMIT - len(page_metadata)
                if as_of is None:
                    entries.update(games.get_latest_game_metadata(remaining, set(page_metadata)))
                else:
                    ranks = game_heat.read_snapshot(as_of, 0, PREWARM_LIMIT) or []
                    extra = [slug for slug, _ in ranks if slug not in page_metadata][:remaining]
                    if extra:
                        entries.update(games.get_published_game_metadata(extra))
            game_metadata.write_metadata(entries)
        finally:
            redis_lock.release()
    except (RedisError, SQLAlchemyError):
        logger.warning("Game metadata prewarm failed", exc_info=True)
    finally:
        prewarm_in_progress.release()
