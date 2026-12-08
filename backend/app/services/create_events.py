import asyncio
import json
from time import monotonic

from starlette.concurrency import run_in_threadpool

from ..repositories import create as repository
from .create import get_task_record, get_task_status
from .exceptions import ServiceError


def message(event: str, payload: dict, number: int = 0) -> str:
    cursor = f"id: {number}\n" if number else ""
    return f"{cursor}event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


async def events(task_id: str, user_id: str, cursor: int):
    yield ": connected\n\n"
    heartbeat = monotonic()
    while True:
        try:
            task, _ = await run_in_threadpool(get_task_record, task_id, user_id)
            rows = await run_in_threadpool(repository.stream_events, task_id, cursor)
            for row in rows:
                cursor = row.id
                if row.kind == "stage":
                    yield message("stage", row.payload, row.id)
            if len(rows) == 100:
                continue
            if task.status in ("preview_ready", "failed", "published"):
                snapshot = await run_in_threadpool(get_task_status, task_id, user_id)
                yield message(snapshot.status, snapshot.model_dump(mode="json"), cursor)
                return
        except ServiceError as error:
            yield message("stream_error", {"error": str(error), "retryable": error.status >= 500})
            return
        if monotonic() - heartbeat >= 10:
            yield ": heartbeat\n\n"
            heartbeat = monotonic()
        await asyncio.sleep(0.5)
