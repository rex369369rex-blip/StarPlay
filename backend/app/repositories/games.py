from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import String, and_, cast, func, literal, literal_column, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..core.db_config import get_db_engine
from ..core.game_heat import GameHeat, get_heat_weights
from ..models.games import Game, GameComment, GameFavorite, GameHeatCooldown, GameInteraction, GameLike, GamePlay
from ..models.users import User
from ..schemas.games import GameMetadata
from .users import is_duplicate_key


def game_like_count():
    return select(func.count()).where(GameLike.game_slug == Game.slug).correlate(Game).scalar_subquery()


def published_games_query(viewer_id: str | None, *, include_metadata: bool = True):
    """查询公开作品、点赞数和当前访客的互动状态。"""
    liked = favorited = literal(False)
    if viewer_id is not None:
        liked = select(GameLike.user_id).where(
            GameLike.game_slug == Game.slug, GameLike.user_id == viewer_id,
        ).correlate(Game).exists()
        favorited = select(GameFavorite.user_id).where(
            GameFavorite.game_slug == Game.slug, GameFavorite.user_id == viewer_id,
        ).correlate(Game).exists()
    columns = (Game,) if include_metadata else (Game.slug, Game.play_count, Game.popularity)
    return select(
        *columns, game_like_count().label("like_count"), liked.label("liked"), favorited.label("favorited"),
    ).where(Game.status == "published")


def get_published_games(
    viewer_id: str | None, slug: str | None = None, *, q: str | None = None,
    tag: str | None = None, limit: int | None = None, offset: int = 0,
    favorites_only: bool = False,
):
    query = published_games_query(viewer_id)
    if slug is not None:
        query = query.where(Game.slug == slug)
    else:
        query = query.order_by(Game.published_at.desc(), Game.slug)
    if q:
        # JSON_SEARCH treats percent and underscore as wildcards, like SQL LIKE.
        pattern = q.lower().replace("!", "!!").replace("%", "!%").replace("_", "!_")
        query = query.where(or_(
            Game.title.icontains(q, autoescape=True),
            Game.description.icontains(q, autoescape=True),
            func.json_search(func.lower(cast(Game.tags, String)), "one", f"%{pattern}%", literal_column("'!'")).is_not(None),
        ))
    if tag:
        query = query.where(func.json_contains(Game.tags, func.json_quote(tag)) == 1)
    if favorites_only:
        query = query.where(query.selected_columns.favorited)
    if limit is not None:
        query = query.limit(limit).offset(offset)
    with Session(get_db_engine()) as session:
        return session.execute(query).all()


def get_published_games_by_slugs(viewer_id: str | None, slugs: list[str]):
    query = published_games_query(viewer_id, include_metadata=False).where(Game.slug.in_(slugs))
    with Session(get_db_engine()) as session:
        return session.execute(query).all()


def get_games_by_popularity(viewer_id: str | None, limit: int, before: tuple[int, str] | None):
    query = published_games_query(viewer_id).order_by(Game.popularity.desc(), Game.slug)
    if before is not None:
        score, slug = before
        query = query.where(or_(
            Game.popularity < score,
            and_(Game.popularity == score, Game.slug > slug),
        ))
    with Session(get_db_engine()) as session:
        return session.execute(query.limit(limit)).all()


def get_published_game_entry(slug: str) -> tuple[str, int] | None:
    with Session(get_db_engine()) as session:
        entry = session.execute(select(Game.entry_object_key, Game.version).where(
            Game.slug == slug, Game.status == "published", Game.entry_object_key.is_not(None),
        )).one_or_none()
        return (entry[0], entry[1]) if entry is not None else None


def get_published_game_metadata(slugs: list[str]) -> dict[str, GameMetadata]:
    return select_published_metadata(Game.slug.in_(slugs))


def get_latest_game_metadata(limit: int, exclude: set[str]) -> dict[str, GameMetadata]:
    return select_published_metadata(Game.slug.not_in(exclude), latest_limit=limit)


def select_published_metadata(predicate, *, latest_limit: int | None = None) -> dict[str, GameMetadata]:
    query = select(
        Game.slug, Game.title, Game.author, Game.description, Game.cover_url, Game.tags, Game.published_at, Game.version,
        Game.play_count, game_like_count().label("like_count"),
    ).where(Game.status == "published", predicate)
    if latest_limit is not None:
        query = query.order_by(Game.published_at.desc(), Game.slug).limit(latest_limit)
    with Session(get_db_engine()) as session:
        return {row.slug: GameMetadata.model_validate(row) for row in session.execute(query)}


def unpublish_game(slug: str) -> bool:
    with Session(get_db_engine()) as session, session.begin():
        game = session.get(Game, slug, with_for_update=True)
        if game is None:
            return False
        game.status = "draft"
        return True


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


def lock_published_game(session: Session, slug: str) -> Game | None:
    return session.scalar(select(Game).where(Game.slug == slug, Game.status == "published").with_for_update())


def award_heat(
    session: Session, game: Game, kind: str, operation: str, user_id: str | None = None,
) -> GameHeat | None:
    """Update the durable total and apply the rolling cooldown under the game row lock."""
    now = session.scalar(select(func.utc_timestamp(6)))
    if kind in ("like", "favorite"):
        cooldown = session.get(GameHeatCooldown, (game.slug, user_id, kind))
        if cooldown is None:
            session.add(GameHeatCooldown(game_slug=game.slug, user_id=user_id, kind=kind, awarded_at=now))
        elif now - cooldown.awarded_at < timedelta(hours=1):
            return None
        else:
            cooldown.awarded_at = now
    score = get_heat_weights()[kind]
    game.popularity += score
    return GameHeat(slug=game.slug, operation=operation, score=score, occurred_at=now.replace(tzinfo=timezone.utc))


def save_game_play(slug: str, operation_id: str) -> tuple[int, GameHeat | None] | None:
    with Session(get_db_engine()) as session, session.begin():
        game = lock_published_game(session, slug)
        if game is None:
            return None
        heat = None
        if session.get(GamePlay, (slug, operation_id)) is None:
            session.add(GamePlay(game_slug=slug, id=operation_id))
            game.play_count += 1
            heat = award_heat(session, game, "play", f"play:{slug}:{operation_id}")
        return game.play_count, heat


def save_game_favorite(slug: str, user_id: str, favorited: bool) -> tuple[bool, GameHeat | None] | None:
    with Session(get_db_engine()) as session, session.begin():
        game = lock_published_game(session, slug)
        if game is None:
            return None
        favorite = session.get(GameFavorite, (user_id, slug))
        heat = None
        if favorited and favorite is None:
            session.add(GameFavorite(game_slug=slug, user_id=user_id))
            heat = award_heat(session, game, "favorite", f"favorite:{uuid4()}", user_id)
        elif not favorited and favorite is not None:
            session.delete(favorite)
        return favorited, heat


def save_game_interaction(event: dict) -> GameHeat | None:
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
                return None
            raise

        game = lock_published_game(session, slug)
        user = session.scalar(select(User.id).where(User.id == user_id).with_for_update(read=True))
        if game is None or user is None:
            receipt.status = "failed"
            return None

        operation = f"interaction:{user_id}:{event['id']}"
        if event["kind"] == "comment":
            session.add(GameComment(
                game_slug=slug, user_id=user_id, content=event["content"], created_at=func.utc_timestamp(6),
            ))
            return award_heat(session, game, "comment", operation)

        like = session.get(GameLike, (slug, user_id))
        if event["liked"] and like is None:
            session.add(GameLike(game_slug=slug, user_id=user_id))
            return award_heat(session, game, "like", operation, user_id)
        if not event["liked"] and like is not None:
            session.delete(like)
        return None
