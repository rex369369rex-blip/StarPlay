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
        return get_cumulative_feed(viewer_id, limit, before)
    try:
        snapshot = as_of or game_heat.get_current_snapshot()
        page = get_snapshot_page(viewer_id, limit, snapshot, offset, background_tasks, first_page=as_of is None)
    except RedisError:
        logger.exception("Failed to read game heat snapshot")
        if as_of is not None:
            raise ServiceError(503, "热榜暂时不可用，请重试。") from None
        return get_cumulative_feed(viewer_id, limit, None)
    else:
        if page is None and as_of is not None:
            raise ServiceError(410, "热榜快照已过期，请从第一页重新请求。")
        if page is not None and (page["items"] or as_of is not None):
            return page
    page = get_cumulative_feed(viewer_id, limit, None)
    entries = {item["slug"]: GameMetadata.model_validate(item) for item in page["items"]}
    if entries:
        background_tasks.add_task(prewarm_metadata, entries, None)
    return page


def get_snapshot_page(
    viewer_id: str | None, limit: int, as_of: str, offset: int,
    background_tasks: BackgroundTasks, *, first_page: bool,
) -> dict | None:
    items = []
    loaded: dict[str, GameMetadata] = {}
    cache_available = True
    has_cache_hit = False
    next_offset = None
    position = offset
    size = limit + 1
    while True:
        ranks = game_heat.read_snapshot(as_of, position, size)
        if ranks is None:
            return None
        if not ranks:
            break
        slugs = [slug for slug, _ in ranks]
        viewer_state = {}
        if viewer_id is not None:
            viewer_state = {row.slug: row for row in games.get_published_games_by_slugs(viewer_id, slugs)}
            slugs = [slug for slug in slugs if slug in viewer_state]

        cached = {}
        if cache_available:
            try:
                cached = game_metadata.read_metadata(slugs)
            except RedisError:
                logger.warning("Game metadata cache read failed", exc_info=True)
                cache_available = False
        has_cache_hit |= bool(cached)
        missing = [slug for slug in slugs if slug not in cached]
        from_mysql = games.get_published_game_metadata(missing) if missing else {}
        loaded.update(from_mysql)
        metadata = cached | from_mysql
        for slug, score in ranks:
            if slug in metadata:
                if len(items) == limit:
                    next_offset = position
                    break
                state = viewer_state.get(slug)
                item = metadata[slug].model_dump()
                if state is not None:
                    item.update(play_count=state.play_count, like_count=state.like_count)
                items.append({
                    **item, "heat_score": score,
                    "liked": state.liked if state is not None else False,
                    "favorited": state.favorited if state is not None else False,
                })
            position += 1
        if next_offset is not None or len(ranks) < size:
            break
    if cache_available and loaded:
        if first_page and not has_cache_hit:
            background_tasks.add_task(prewarm_metadata, loaded, as_of)
        else:
            background_tasks.add_task(cache_metadata, loaded)
    return snapshot_response(as_of, items, next_offset)


def snapshot_response(as_of: str, items: list[dict], next_offset: int | None) -> dict:
    return {
        "source": "rolling", "as_of": as_of, "items": items,
        "next_offset": next_offset, "next_cursor": None, "has_more": next_offset is not None,
    }


def get_cumulative_feed(viewer_id: str | None, limit: int, before: tuple[int, str] | None) -> dict:
    rows = games.get_games_by_popularity(viewer_id, limit + 1, before)
    next_cursor = None
    if len(rows) > limit:
        last_game = rows[limit - 1][0]
        next_cursor = {"before_score": last_game.popularity, "before_slug": last_game.slug}
    items = [{**build_game_detail(*row), "heat_score": row[0].popularity} for row in rows[:limit]]
    return {
        "source": "cumulative", "as_of": None,
        "items": items,
        "next_offset": None, "next_cursor": next_cursor, "has_more": next_cursor is not None,
    }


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
