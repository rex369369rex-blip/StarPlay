import logging
from datetime import timezone

import pika

from ..middleware.rabbitmq.game_heat import publish_game_heat
from ..middleware.rabbitmq.game_interactions import publish_game_interaction
from ..models.games import Game
from ..repositories import games
from .exceptions import ServiceError


COMMENT_PAGE_SIZE = 20
logger = logging.getLogger(__name__)


def build_game_detail(game: Game, like_count: int, liked: bool, favorited: bool) -> dict:
    """组装现有作品 API 字段，将数据库时间标记为 UTC。"""
    return {
        "slug": game.slug, "title": game.title, "author": game.author, "version": game.version,
        "description": game.description, "cover_url": game.cover_url, "tags": game.tags,
        "published_at": game.published_at.replace(tzinfo=timezone.utc),
        "like_count": like_count, "liked": liked, "play_count": game.play_count, "favorited": favorited,
    }


def get_game_list(
    viewer_id: str | None, q: str | None, tag: str | None, limit: int | None, offset: int,
) -> list[dict]:
    """返回按发布时间排序的公开作品。"""
    rows = games.get_published_games(
        viewer_id, q=q.strip() if q else None, tag=tag.strip() if tag else None,
        limit=limit or (20 if q or tag or offset else None), offset=offset,
    )
    return [build_game_detail(*row) for row in rows]


def get_favorites(user_id: str, limit: int, offset: int) -> list[dict]:
    rows = games.get_published_games(user_id, limit=limit, offset=offset, favorites_only=True)
    return [build_game_detail(*row) for row in rows]


def record_play(slug: str, operation_id: str) -> dict:
    result = games.save_game_play(slug, operation_id)
    if result is None:
        raise ServiceError(404, "该作品不存在或暂未发布。")
    count, heat = result
    publish_game_heat(heat)
    return {"play_count": count}


def set_favorite(slug: str, user_id: str, favorited: bool) -> dict:
    result = games.save_game_favorite(slug, user_id, favorited)
    if result is None:
        raise ServiceError(404, "该作品不存在或暂未发布。")
    state, heat = result
    publish_game_heat(heat)
    return {"favorited": state}


def get_game_detail(slug: str, viewer_id: str | None = None) -> dict:
    """返回一款已发布作品，不可见时返回对应的业务错误。"""
    rows = games.get_published_games(viewer_id, slug)
    if not rows:
        raise ServiceError(404, "该作品不存在或暂未发布。")
    return build_game_detail(*rows[0])


def get_game_comment_list(slug: str, before: int | None) -> dict:
    """返回评论页和下一页游标，隐藏用户邮箱和完整 ID。"""
    rows = games.get_game_comment_list(slug, before, COMMENT_PAGE_SIZE + 1)
    if rows is None:
        raise ServiceError(404, "该作品不存在或暂未发布。")
    page = rows[:COMMENT_PAGE_SIZE]
    return {
        "items": [
            {
                "id": str(comment.id),
                "author": f"玩家 {comment.user_id[:8]}",
                "content": comment.content,
                "created_at": comment.created_at.replace(tzinfo=timezone.utc),
            }
            for comment in page
        ],
        "next_before": str(page[-1].id) if len(rows) > COMMENT_PAGE_SIZE else None,
    }


def get_game_interaction_status(user_id: str, interaction_id: str) -> str:
    """在 MySQL 记录结果前报告 pending。"""
    return games.get_game_interaction_status(user_id, interaction_id) or "pending"


def submit_game_interaction(slug: str, user_id: str, interaction_id: str, kind: str, **payload) -> dict:
    """优先投递互动，RabbitMQ 不可用时使用同一事务直接处理。"""
    get_game_detail(slug)
    status = get_game_interaction_status(user_id, interaction_id)
    if status == "pending":
        event = {"id": interaction_id, "user_id": user_id, "slug": slug, "kind": kind, **payload}
        try:
            publish_game_interaction(event)
        except (pika.exceptions.AMQPError, OSError) as error:
            logger.warning("Interaction %s falling back to MySQL: %s", interaction_id, error)
            # The transaction also stores cumulative heat. The same broker carries rolling heat events.
            games.save_game_interaction(event)
            status = get_game_interaction_status(user_id, interaction_id)
    return {"id": interaction_id, "status": status}


def submit_game_comment(slug: str, user_id: str, interaction_id: str, content: str) -> dict:
    """清理评论首尾空白并拒绝纯空白评论。"""
    content = content.strip()
    if not content:
        raise ServiceError(422, "请输入评论内容。")
    return submit_game_interaction(slug, user_id, interaction_id, "comment", content=content)
