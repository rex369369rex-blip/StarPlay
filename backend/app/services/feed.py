import logging

from redis import RedisError

from ..middleware.redis import game_heat
from ..repositories import games
from .exceptions import ServiceError
from .games import build_game_detail


logger = logging.getLogger(__name__)


def get_hot_feed(
    viewer_id: str | None, limit: int, as_of: str | None, offset: int,
    before: tuple[int, str] | None,
) -> dict:
    if before is not None:
        return get_cumulative_feed(viewer_id, limit, before)
    try:
        snapshot = as_of or game_heat.get_current_snapshot()
        page = get_snapshot_page(viewer_id, limit, snapshot, offset)
    except RedisError:
        logger.exception("Failed to read game heat snapshot")
        if as_of is not None:
            raise ServiceError(503, "热榜暂时不可用，请重试。") from None
    else:
        if page is None and as_of is not None:
            raise ServiceError(410, "热榜快照已过期，请从第一页重新请求。")
        if page is not None and (page["items"] or as_of is not None):
            return page
    return get_cumulative_feed(viewer_id, limit, None)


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
        by_slug = {row[0].slug: row for row in rows}
        for slug, score in ranks:
            if slug in by_slug:
                if len(items) == limit:
                    return snapshot_response(as_of, items, position)
                items.append({**build_game_detail(*by_slug[slug]), "heat_score": score})
            position += 1
        if len(ranks) < size:
            break
    return snapshot_response(as_of, items, None)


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
    return {
        "source": "cumulative", "as_of": None,
        "items": [{**build_game_detail(*row), "heat_score": row[0].popularity} for row in rows[:limit]],
        "next_offset": None, "next_cursor": next_cursor, "has_more": next_cursor is not None,
    }
