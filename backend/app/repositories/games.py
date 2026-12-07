from sqlalchemy import delete, func, select
from sqlalchemy.dialects.mysql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..core.db_config import get_db_engine
from ..models.games import Game, GameComment, GameInteraction, GameLike
from ..models.users import User
from .users import is_duplicate_key


def get_published_games(viewer_id: str | None, slug: str | None = None):
    """查询发布作品、点赞总数和当前访客的点赞状态。"""
    count = select(func.count()).where(GameLike.game_slug == Game.slug).correlate(Game).scalar_subquery()
    liked = select(GameLike.user_id).where(
        GameLike.game_slug == Game.slug,
        GameLike.user_id == viewer_id,
    ).correlate(Game).exists()
    query = select(Game, count, liked).where(Game.status == "published")
    if slug is not None:
        query = query.where(Game.slug == slug)
    else:
        query = query.order_by(Game.published_at.desc(), Game.slug)
    with Session(get_db_engine()) as session:
        return session.execute(query).all()


def get_game_comment_list(slug: str, before: int | None, limit: int) -> list[GameComment] | None:
    """读取发布作品的评论页，作品不可见时返回 None。"""
    with Session(get_db_engine()) as session:
        published = session.scalar(select(Game.slug).where(Game.slug == slug, Game.status == "published"))
        if published is None:
            return None
        query = select(GameComment).where(GameComment.game_slug == slug)
        if before is not None:
            query = query.where(GameComment.id < before)
        return list(session.scalars(query.order_by(GameComment.id.desc()).limit(limit)))


def get_game_interaction_status(user_id: str, interaction_id: str) -> str | None:
    """按账号和操作 ID 查询 Worker 已写入的处理结果。"""
    with Session(get_db_engine()) as session:
        receipt = session.get(GameInteraction, (user_id, interaction_id))
        return receipt.status if receipt else None


def save_game_interaction(event: dict) -> None:
    """在同一事务中保留去重回执、校验可见性并应用互动。"""
    user_id = event["user_id"]
    slug = event["slug"]
    with Session(get_db_engine()) as session, session.begin():
        receipt = GameInteraction(user_id=user_id, id=event["id"], status="applied")
        try:
            with session.begin_nested():
                session.add(receipt)
                session.flush()
        except IntegrityError as error:
            if is_duplicate_key(error):
                return
            raise

        game = session.scalar(
            select(Game.slug).where(Game.slug == slug, Game.status == "published").with_for_update(read=True),
        )
        user = session.scalar(select(User.id).where(User.id == user_id).with_for_update(read=True))
        if game is None or user is None:
            receipt.status = "failed"
        elif event["kind"] == "comment":
            session.add(GameComment(
                game_slug=slug, user_id=user_id, content=event["content"], created_at=func.utc_timestamp(6),
            ))
        elif event["liked"]:
            statement = insert(GameLike).values(game_slug=slug, user_id=user_id)
            session.execute(statement.on_duplicate_key_update(user_id=GameLike.user_id))
        else:
            session.execute(delete(GameLike).where(GameLike.game_slug == slug, GameLike.user_id == user_id))
