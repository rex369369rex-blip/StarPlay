from datetime import datetime

from sqlalchemy import ForeignKey
from sqlalchemy.dialects.mysql import BIGINT, CHAR, DATETIME, ENUM, JSON, VARCHAR
from sqlalchemy.orm import Mapped, mapped_column

from . import Base


class GenerationTask(Base):
    """创作者提交的一次游戏生成任务。"""

    __tablename__ = "generation_tasks"

    id: Mapped[str] = mapped_column(CHAR(36, charset="ascii", collation="ascii_bin"), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    idea: Mapped[str] = mapped_column(VARCHAR(2000))
    status: Mapped[str] = mapped_column(ENUM("pending", "generating", "preview_ready", "published", "failed"))
    game_slug: Mapped[str | None] = mapped_column(ForeignKey("games.slug"), unique=True)
    error: Mapped[str | None] = mapped_column(VARCHAR(255))
    created_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6))
    conversation_id: Mapped[str | None] = mapped_column(ForeignKey("generation_tasks.id"))


class GenerationEvent(Base):
    """按任务有序追加的生成 trace，只有明确指定的事件可发送给前端。"""

    __tablename__ = "generation_events"

    id: Mapped[int] = mapped_column(BIGINT(unsigned=True), primary_key=True, autoincrement=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("generation_tasks.id"))
    event_key: Mapped[str] = mapped_column(VARCHAR(128))
    actor: Mapped[str] = mapped_column(VARCHAR(32))
    kind: Mapped[str] = mapped_column(VARCHAR(32))
    payload: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DATETIME(fsp=6))


class GameVersion(Base):
    """一次生成对应的独立版本，发布后保留当时的元数据和对象位置。"""

    __tablename__ = "game_versions"

    task_id: Mapped[str] = mapped_column(ForeignKey("generation_tasks.id"), primary_key=True)
    game_slug: Mapped[str] = mapped_column(ForeignKey("games.slug"))
    version: Mapped[int] = mapped_column(BIGINT(unsigned=True))
    title: Mapped[str] = mapped_column(VARCHAR(100))
    description: Mapped[str] = mapped_column(VARCHAR(500))
    cover_url: Mapped[str] = mapped_column(VARCHAR(255))
    tags: Mapped[list[str]] = mapped_column(JSON)
    entry_object_key: Mapped[str] = mapped_column(VARCHAR(512))
    published_object_key: Mapped[str | None] = mapped_column(VARCHAR(512))
    published_at: Mapped[datetime | None] = mapped_column(DATETIME(fsp=6))
