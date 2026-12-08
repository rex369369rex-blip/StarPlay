from collections.abc import Callable
from datetime import datetime, timezone

from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.mysql import insert
from sqlalchemy.orm import Session

from ..core.db_config import get_db_engine
from ..models.create import GenerationEvent, GenerationTask
from ..models.games import Game


PUBLIC_EVENTS = ("stage", "preview_ready", "failed", "published")


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def append_event(
    task_id: str, key: str, actor: str, kind: str, payload: dict, session: Session | None = None,
) -> None:
    """按执行键去重，重跑 checkpoint 前后的操作时保留首次记录。"""
    if session is None:
        with Session(get_db_engine()) as connection, connection.begin():
            append_event(task_id, key, actor, kind, payload, connection)
        return
    entry = insert(GenerationEvent).values(
        task_id=task_id, event_key=key, actor=actor, kind=kind, payload=payload, created_at=utc_now(),
    )
    session.execute(entry.on_duplicate_key_update(event_key=entry.inserted.event_key))


def get_event(task_id: str, key: str) -> dict | None:
    with Session(get_db_engine()) as session:
        return session.scalar(select(GenerationEvent.payload).where(
            GenerationEvent.task_id == task_id, GenerationEvent.event_key == key,
        ))


def memory_query(conversation_id: str, actor: str, *columns):
    return select(*columns).join(GenerationTask, GenerationEvent.task_id == GenerationTask.id).where(
        or_(GenerationTask.id == conversation_id, GenerationTask.conversation_id == conversation_id),
        GenerationEvent.actor == actor, GenerationEvent.kind.in_(("turn", "summary")),
    )


def memory_version(conversation_id: str, actor: str) -> int:
    with Session(get_db_engine()) as session:
        return session.scalar(memory_query(conversation_id, actor, func.max(GenerationEvent.id))) or 0


def memory_events(conversation_id: str, actor: str) -> list[tuple[int, str, dict]]:
    with Session(get_db_engine()) as session:
        query = memory_query(
            conversation_id, actor, GenerationEvent.id, GenerationEvent.kind, GenerationEvent.payload,
        ).order_by(GenerationEvent.id)
        return [tuple(row) for row in session.execute(query)]


def stream_events(task_id: str, after: int) -> list[GenerationEvent]:
    with Session(get_db_engine()) as session:
        return list(session.scalars(select(GenerationEvent).where(
            GenerationEvent.task_id == task_id, GenerationEvent.id > after, GenerationEvent.kind.in_(PUBLIC_EVENTS),
        ).order_by(GenerationEvent.id).limit(100)))


def create_task(
    task_id: str,
    user_id: str,
    idea: str,
    conversation_id: str | None = None,
    save_attachments: Callable[[], list[dict]] | None = None,
) -> str:
    """持久化任务后再安排进程内执行。"""
    with Session(get_db_engine()) as session, session.begin():
        if conversation_id:
            root = session.get(GenerationTask, conversation_id, with_for_update=True)
            if root is None or root.user_id != user_id or root.conversation_id not in (None, root.id):
                raise LookupError("Generation conversation not found")
            active = session.scalar(select(GenerationTask.id).where(
                or_(GenerationTask.id == conversation_id, GenerationTask.conversation_id == conversation_id),
                GenerationTask.status.in_(("pending", "generating")),
            ).limit(1))
            if active:
                raise ValueError("Generation conversation already has an active task")
        conversation_id = conversation_id or task_id
        session.add(GenerationTask(
            id=task_id, user_id=user_id, idea=idea, status="pending",
            created_at=utc_now(), conversation_id=conversation_id,
        ))
        session.flush()
        attachments = save_attachments() if save_attachments else []
        append_event(task_id, "prompt", "user", "input", {"idea": idea, "attachments": attachments}, session)
    return conversation_id


def get_task(task_id: str, user_id: str) -> tuple[GenerationTask, Game | None] | None:
    with Session(get_db_engine()) as session:
        row = session.execute(
            select(GenerationTask, Game)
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
        result = session.execute(update(GenerationTask).where(
            GenerationTask.id == task_id, GenerationTask.status.in_(("pending", "generating")),
        ).values(status="failed", error=error))
        if result.rowcount:
            append_event(task_id, "terminal:failed", "system", "failed", {"error": error}, session)


def interrupted_tasks() -> list[GenerationTask]:
    with Session(get_db_engine()) as session:
        return list(session.scalars(select(GenerationTask).where(
            GenerationTask.status.in_(("pending", "generating")),
        )))


def save_preview(task_id: str, game: Game, *, attempt: int = 0) -> None:
    """在同一事务中保存游戏草稿，并让任务进入预览。"""
    with Session(get_db_engine()) as session, session.begin():
        task = session.get(GenerationTask, task_id, with_for_update=True)
        if task is not None and task.status in ("preview_ready", "published") and task.game_slug == game.slug:
            return
        if task is None or task.status != "generating":
            raise RuntimeError("Generation task is no longer active")
        session.add(game)
        session.flush()
        task.game_slug = game.slug
        task.status = "preview_ready"
        append_event(task_id, "preview:storage:output", "system", "tool_output", {"ok": True}, session)
        append_event(task_id, f"preparing_preview:{attempt}:done", "system", "stage", {
            "stage": "preparing_preview", "attempt": attempt, "state": "done",
        }, session)
        append_event(task_id, "terminal:preview_ready", "system", "preview_ready", {"game_slug": game.slug}, session)


def publish_preview(
    task_id: str, user_id: str, prepare_publication: Callable[[Game], None],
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
                prepare_publication(game)
                game.status = "published"
                game.published_at = utc_now()
                task.status = "published"
                append_event(task_id, "terminal:published", "user", "published", {"game_slug": game.slug}, session)
                return True, game.slug
        return True, None
