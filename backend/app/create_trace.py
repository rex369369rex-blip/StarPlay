"""在本地终端跟踪或导出创作 Agent 的执行事件。"""

import argparse
import json
import sys
from datetime import timezone
from time import sleep
from uuid import UUID

from minio.error import MinioException
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from urllib3.exceptions import HTTPError

from .agent.memory.store import load_json
from .core.db_config import get_db_engine
from .models.create import GenerationEvent, GenerationTask


def print_event(event: GenerationEvent) -> None:
    """输出一行 JSON，并展开该任务存放在 MinIO 的日志正文。"""
    record = {
        "id": event.id,
        "task_id": event.task_id,
        "created_at": event.created_at.replace(tzinfo=timezone.utc).astimezone().isoformat(),
        "actor": event.actor,
        "kind": event.kind,
        "event_key": event.event_key,
        "payload": event.payload,
    }
    key = event.payload.get("object_key")
    if isinstance(key, str) and key.startswith(f"trace/{event.task_id}/") and key.endswith(".json"):
        try:
            record["object_content"] = load_json(key)
        except (MinioException, HTTPError, OSError, ValueError) as error:
            record["object_error"] = str(error)
    print(json.dumps(record, ensure_ascii=False), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="实时查看创作 Agent 执行日志")
    parser.add_argument("--task", type=UUID, help="导出指定任务的全部历史事件并退出")
    args = parser.parse_args()
    task_id = str(args.task) if args.task else None

    engine = get_db_engine().execution_options(isolation_level="READ COMMITTED")
    query = select(GenerationEvent).order_by(GenerationEvent.id).limit(100)
    with Session(engine) as session:
        if task_id:
            if session.get(GenerationTask, task_id) is None:
                parser.error(f"找不到任务 {task_id}")
            query = query.where(GenerationEvent.task_id == task_id)
            after = 0
        else:
            after = session.scalar(select(func.max(GenerationEvent.id))) or 0
            # 等待批次中尚未提交的较小事件 ID，避免把游标推进到它之后。
            query = query.with_for_update(read=True)
            print("正在跟踪新的创作事件，按 Ctrl+C 结束。", file=sys.stderr, flush=True)

    try:
        while True:
            with Session(engine) as session:
                events = list(session.scalars(query.where(GenerationEvent.id > after)))
            for event in events:
                print_event(event)
                after = event.id
            if not events:
                if task_id:
                    return
                sleep(1)
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    main()
