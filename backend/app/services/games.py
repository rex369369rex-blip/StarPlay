from datetime import timezone

import pika

from ..core.game_queue import publish_game_interaction
from ..models.games import Game
from ..repositories import games
from .exceptions import ServiceError


COMMENT_PAGE_SIZE = 20


def build_game_detail(game: Game, like_count: int, liked: bool) -> dict:
    """组装现有作品 API 字段，将数据库时间标记为 UTC。"""
    return {
        "slug": game.slug, "title": game.title, "author": game.author,
        "description": game.description, "cover_url": game.cover_url, "tags": game.tags,
        "published_at": game.published_at.replace(tzinfo=timezone.utc),
        "like_count": like_count, "liked": liked,
    }


def get_game_list(viewer_id: str | None) -> list[dict]:
    """返回按发布时间排序的公开作品。"""
    return [build_game_detail(*row) for row in games.get_published_games(viewer_id)]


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
    """在 Worker 记录结果前报告 pending。"""
    return games.get_game_interaction_status(user_id, interaction_id) or "pending"


def submit_game_interaction(slug: str, user_id: str, interaction_id: str, kind: str, **payload) -> dict:
    """校验作品可见性，并等待 RabbitMQ 确认接收尚待处理的操作。"""
    get_game_detail(slug)
    status = get_game_interaction_status(user_id, interaction_id)
    if status == "pending":
        try:
            publish_game_interaction({"id": interaction_id, "user_id": user_id, "slug": slug, "kind": kind, **payload})
        except (pika.exceptions.AMQPError, OSError):
            raise ServiceError(503, "暂时无法确认提交，请重试。") from None
    return {"id": interaction_id, "status": status}


def submit_game_comment(slug: str, user_id: str, interaction_id: str, content: str) -> dict:
    """清理评论首尾空白并拒绝纯空白评论。"""
    content = content.strip()
    if not content:
        raise ServiceError(422, "请输入评论内容。")
    return submit_game_interaction(slug, user_id, interaction_id, "comment", content=content)
