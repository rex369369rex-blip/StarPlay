from datetime import datetime

from sqlalchemy import ForeignKey, Index
from sqlalchemy.dialects.mysql import BIGINT, CHAR, DATETIME, ENUM, JSON, VARCHAR
from sqlalchemy.orm import Mapped, mapped_column

from . import Base


class Game(Base):
    """作品元数据和发布状态。"""

    __tablename__ = "games"
    __table_args__ = (Index("games_publication", "status", "published_at", "slug"),)

    slug: Mapped[str] = mapped_column(VARCHAR(80, charset="ascii", collation="ascii_bin"), primary_key=True)
    title: Mapped[str] = mapped_column(VARCHAR(100))
    author: Mapped[str] = mapped_column(VARCHAR(80))
    description: Mapped[str] = mapped_column(VARCHAR(500))
    cover_url: Mapped[str] = mapped_column(VARCHAR(255))
    tags: Mapped[list[str]] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(ENUM("draft", "published"))
    published_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
    entry_object_key: Mapped[str | None] = mapped_column(VARCHAR(512))
    play_count: Mapped[int] = mapped_column(BIGINT(unsigned=True))
    popularity: Mapped[int] = mapped_column(BIGINT(unsigned=True))
    version: Mapped[int] = mapped_column(BIGINT(unsigned=True), server_default="1")


class GameLike(Base):
    """一个账号对一款游戏的点赞关系。"""

    __tablename__ = "game_likes"

    game_slug: Mapped[str] = mapped_column(ForeignKey("games.slug"), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)


class GamePlay(Base):
    __tablename__ = "game_plays"

    game_slug: Mapped[str] = mapped_column(ForeignKey("games.slug"), primary_key=True)
    id: Mapped[str] = mapped_column(CHAR(36, charset="ascii", collation="ascii_bin"), primary_key=True)


class GameFavorite(Base):
    __tablename__ = "game_favorites"

    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    game_slug: Mapped[str] = mapped_column(ForeignKey("games.slug"), primary_key=True)


class GameHeatCooldown(Base):
    __tablename__ = "game_heat_cooldowns"

    game_slug: Mapped[str] = mapped_column(ForeignKey("games.slug"), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    kind: Mapped[str] = mapped_column(ENUM("like", "favorite"), primary_key=True)
    awarded_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6))


class GameComment(Base):
    """游戏评论，游标分页以自增 ID 为顺序。"""

    __tablename__ = "game_comments"
    __table_args__ = (Index("game_comments_feed", "game_slug", "id"),)

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    game_slug: Mapped[str] = mapped_column(ForeignKey("games.slug"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    content: Mapped[str] = mapped_column(VARCHAR(500))
    created_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6))


class GameInteraction(Base):
    """互动处理回执，同时作为 Worker 的去重记录。"""

    __tablename__ = "game_interactions"

    user_id: Mapped[str] = mapped_column(CHAR(36, charset="ascii", collation="ascii_bin"), primary_key=True)
    id: Mapped[str] = mapped_column(CHAR(36, charset="ascii", collation="ascii_bin"), primary_key=True)
    status: Mapped[str] = mapped_column(ENUM("applied", "failed"))
