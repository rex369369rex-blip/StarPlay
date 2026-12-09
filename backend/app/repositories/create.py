from collections.abc import Callable
from datetime import datetime, timezone

from sqlalchemy import case, delete, func, or_, select, update
from sqlalchemy.dialects.mysql import insert
from sqlalchemy.orm import Session, aliased

from ..core.db_config import get_db_engine
from ..models.create import GameVersion, GenerationEvent, GenerationTask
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
    source_task_id: str | None = None,
) -> str:
    """持久化任务后再安排进程内执行。"""
    with Session(get_db_engine()) as session, session.begin():
        source = None
        if source_task_id:
            source_task = session.get(GenerationTask, source_task_id)
            version = session.get(GameVersion, source_task_id)
            if source_task is None or source_task.user_id != user_id or version is None:
                raise LookupError("Source work not found")
            game = session.get(Game, version.game_slug)
            conversation_id = source_task.conversation_id or source_task.id
            source = {
                "task_id": source_task_id, "slug": game.slug, "version": version.version,
                "next_version": game.version + int(game.published_at is not None),
                "entry_object_key": version.entry_object_key, "title": version.title,
                "description": version.description, "cover_url": version.cover_url, "tags": version.tags,
            }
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
        append_event(task_id, "prompt", "user", "input", {
            "idea": idea, "attachments": attachments, "source": source,
        }, session)
    return conversation_id


def get_task(task_id: str, user_id: str) -> tuple[GenerationTask, GameVersion | None] | None:
    with Session(get_db_engine()) as session:
        row = session.execute(
            select(GenerationTask, GameVersion)
            .outerjoin(GameVersion, GenerationTask.id == GameVersion.task_id)
            .where(GenerationTask.id == task_id, GenerationTask.user_id == user_id)
        ).one_or_none()
        return (row[0], row[1]) if row else None


def list_conversations(user_id: str, limit: int, offset: int):
    """按最近一次提交列出账号的会话，兼容没有会话 ID 的旧任务。"""
    root_id = func.coalesce(GenerationTask.conversation_id, GenerationTask.id)
    order = (GenerationTask.created_at.desc(), GenerationTask.id.desc())
    latest = select(
        root_id.label("conversation_id"), GenerationTask.id.label("task_id"),
        GenerationTask.created_at.label("created_at"),
        func.row_number().over(partition_by=root_id, order_by=order).label("rank"),
    ).where(GenerationTask.user_id == user_id).subquery()
    root = aliased(GenerationTask)
    query = (
        select(latest.c.conversation_id, latest.c.task_id, root.idea)
        .join(root, root.id == latest.c.conversation_id)
        .where(latest.c.rank == 1, root.user_id == user_id)
        .order_by(latest.c.created_at.desc(), latest.c.task_id.desc()).offset(offset).limit(limit)
    )
    with Session(get_db_engine()) as session:
        return session.execute(query).all()


def get_conversation_turns(conversation_id: str, user_id: str):
    """读取会话中的各次提交及其附件记录。"""
    query = (
        select(GenerationTask, GenerationEvent.payload)
        .outerjoin(GenerationEvent, (GenerationEvent.task_id == GenerationTask.id) &
                   (GenerationEvent.event_key == "prompt"))
        .where(GenerationTask.user_id == user_id,
               or_(GenerationTask.id == conversation_id, GenerationTask.conversation_id == conversation_id))
        .order_by(GenerationTask.created_at, GenerationTask.id)
    )
    with Session(get_db_engine()) as session:
        return session.execute(query).all()


def latest_available_versions(user_id: str, limit: int, offset: int):
    """每个作品选最新可发布草稿，否则选择当前已发布版本。"""
    with Session(get_db_engine()) as session:
        is_draft = GenerationTask.status == "preview_ready"
        candidate = Game.version + case((Game.published_at.is_not(None), 1), else_=0)
        latest = (
            select(GameVersion.task_id, func.row_number().over(
                partition_by=GameVersion.game_slug,
                order_by=(is_draft.desc(), GenerationTask.created_at.desc(), GameVersion.task_id.desc()),
            ).label("rank"))
            .join(GenerationTask, GenerationTask.id == GameVersion.task_id)
            .join(Game, Game.slug == GameVersion.game_slug)
            .where(GenerationTask.user_id == user_id, or_(
                is_draft & (GameVersion.version == candidate),
                (GenerationTask.status == "published") & (GameVersion.version == Game.version),
            )).subquery()
        )
        query = (
            select(GameVersion, GenerationTask.status, Game)
            .join(latest, latest.c.task_id == GameVersion.task_id)
            .join(GenerationTask, GenerationTask.id == GameVersion.task_id)
            .join(Game, Game.slug == GameVersion.game_slug)
            .where(latest.c.rank == 1)
            .order_by(GenerationTask.created_at.desc(), GameVersion.task_id.desc()).offset(offset).limit(limit)
        )
        return [tuple(row) for row in session.execute(query)]


def delete_conversation(user_id: str, conversation_id: str) -> None:
    """删除账号下一个会话的全部任务、事件和版本。"""

    def conversation_tasks(root_id: str) -> list[GenerationTask]:
        return list(session.scalars(select(GenerationTask).where(
            GenerationTask.user_id == user_id,
            or_(GenerationTask.id == root_id, GenerationTask.conversation_id == root_id),
        ).with_for_update()))

    with Session(get_db_engine()) as session, session.begin():
        tasks = conversation_tasks(conversation_id)
        if not tasks:
            raise LookupError("Conversation not found")
        # 传入单个轮次 ID 时，回到所属会话根节点删除整段历史。
        root_id = tasks[0].conversation_id or tasks[0].id
        if root_id != conversation_id:
            known = {task.id for task in tasks}
            tasks.extend(task for task in conversation_tasks(root_id) if task.id not in known)
        if any(task.status in ("pending", "generating") for task in tasks):
            raise ValueError("active")
        if any(task.status == "published" for task in tasks):
            raise ValueError("published")
        task_ids = [task.id for task in tasks]
        session.execute(delete(GenerationEvent).where(GenerationEvent.task_id.in_(task_ids)))
        session.execute(delete(GameVersion).where(GameVersion.task_id.in_(task_ids)))
        # 先删轮次任务，再删会话根节点，满足 conversation_id 自引用外键。
        session.execute(delete(GenerationTask).where(
            GenerationTask.id.in_(task_ids), GenerationTask.id != root_id,
        ))
        session.execute(delete(GenerationTask).where(GenerationTask.id == root_id))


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


def save_preview(task_id: str, draft: GameVersion, *, source: dict | None = None, attempt: int = 0) -> None:
    """在同一事务中保存游戏草稿，并让任务进入预览。"""
    with Session(get_db_engine()) as session, session.begin():
        task = session.get(GenerationTask, task_id, with_for_update=True)
        if task is not None and task.status in ("preview_ready", "published") and session.get(GameVersion, task_id):
            return
        if task is None or task.status != "generating":
            raise RuntimeError("Generation task is no longer active")
        if source is None:
            session.add(Game(
                slug=draft.game_slug, title=draft.title, description=draft.description, author="独立创作者",
                cover_url=draft.cover_url, tags=draft.tags, status="draft", entry_object_key=draft.entry_object_key,
                play_count=0, popularity=0, version=1,
            ))
            session.flush()
            task.game_slug = draft.game_slug
        session.add(draft)
        session.flush()
        task.status = "preview_ready"
        append_event(task_id, "preview:storage:output", "system", "tool_output", {"ok": True}, session)
        append_event(task_id, f"preparing_preview:{attempt}:done", "system", "stage", {
            "stage": "preparing_preview", "attempt": attempt, "state": "done",
        }, session)
        append_event(task_id, "terminal:preview_ready", "system", "preview_ready", {
            "game_slug": draft.game_slug, "version": draft.version,
        }, session)


def publish_preview(
    task_id: str, user_id: str, prepare_publication: Callable[[GameVersion], None],
) -> tuple[bool, GameVersion | None]:
    """锁定任务和游戏，把重复确认串行化，在正式对象就绪后更新状态。"""
    with Session(get_db_engine(), expire_on_commit=False) as session, session.begin():
        task = session.scalar(select(GenerationTask).where(
            GenerationTask.id == task_id, GenerationTask.user_id == user_id,
        ).with_for_update())
        if task is None:
            return False, None
        version = session.get(GameVersion, task_id)
        if version is None:
            return True, None
        game = session.get(Game, version.game_slug, with_for_update=True)
        if task.status == "published" and version.published_at is not None:
            return True, version
        next_version = game.version + int(game.published_at is not None)
        if task.status != "preview_ready" or version.version != next_version:
            return True, None
        prepare_publication(version)
        version.published_at = utc_now()
        game.title, game.description = version.title, version.description
        game.cover_url, game.tags = version.cover_url, version.tags
        game.status, game.version = "published", version.version
        game.entry_object_key, game.published_at = version.published_object_key, version.published_at
        task.status = "published"
        append_event(task_id, "terminal:published", "user", "published", {
            "game_slug": game.slug, "version": version.version,
        }, session)
        return True, version
