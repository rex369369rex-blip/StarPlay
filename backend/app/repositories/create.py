from collections.abc import Callable
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..core.db_config import get_db_engine
from ..models.create import GenerationTask
from ..models.games import Game


def create_task(task_id: str, user_id: str, idea: str) -> None:
    """持久化任务后再安排进程内执行。"""
    with Session(get_db_engine()) as session, session.begin():
        session.add(GenerationTask(
            id=task_id, user_id=user_id, idea=idea, status="pending",
            created_at=datetime.now(timezone.utc).replace(tzinfo=None),
        ))


def get_task(task_id: str, user_id: str) -> tuple[GenerationTask, str | None] | None:
    with Session(get_db_engine()) as session:
        row = session.execute(
            select(GenerationTask, Game.entry_object_key)
            .outerjoin(Game, GenerationTask.game_slug == Game.slug)
            .where(GenerationTask.id == task_id, GenerationTask.user_id == user_id)
        ).one_or_none()
        return (row[0], row[1]) if row else None


def start_task(task_id: str) -> bool:
    with Session(get_db_engine()) as session, session.begin():
        result = session.execute(update(GenerationTask).where(
            GenerationTask.id == task_id, GenerationTask.status == "pending",
        ).values(status="generating"))
        return result.rowcount == 1


def fail_task(task_id: str, error: str) -> None:
    with Session(get_db_engine()) as session, session.begin():
        session.execute(update(GenerationTask).where(
            GenerationTask.id == task_id, GenerationTask.status.in_(("pending", "generating")),
        ).values(status="failed", error=error))


def fail_interrupted_tasks() -> None:
    """单进程重启后将上一进程未完成的任务标为失败。"""
    with Session(get_db_engine()) as session, session.begin():
        session.execute(update(GenerationTask).where(
            GenerationTask.status.in_(("pending", "generating")),
        ).values(status="failed", error="生成服务已重启，请重新提交创意。"))


def save_preview(task_id: str, game: Game) -> None:
    """在同一事务中保存游戏草稿，并让任务进入预览。"""
    with Session(get_db_engine()) as session, session.begin():
        task = session.get(GenerationTask, task_id, with_for_update=True)
        if task is None or task.status != "generating":
            raise RuntimeError("Generation task is no longer active")
        session.add(game)
        session.flush()
        task.game_slug = game.slug
        task.status = "preview_ready"


def publish_preview(
    task_id: str, user_id: str, copy_object: Callable[[str], None],
) -> tuple[bool, str | None]:
    """锁定任务和游戏，把重复确认串行化，在正式对象就绪后更新状态。"""
    with Session(get_db_engine()) as session, session.begin():
        task = session.scalar(select(GenerationTask).where(
            GenerationTask.id == task_id, GenerationTask.user_id == user_id,
        ).with_for_update())
        if task is None:
            return False, None
        game = session.get(Game, task.game_slug, with_for_update=True) if task.game_slug else None
        if game is not None:
            if task.status == "published" and game.status == "published":
                return True, game.slug
            if task.status == "preview_ready" and game.status == "draft" and game.entry_object_key:
                copy_object(game.entry_object_key)
                game.status = "published"
                game.published_at = datetime.now(timezone.utc).replace(tzinfo=None)
                task.status = "published"
                return True, game.slug
        return True, None
