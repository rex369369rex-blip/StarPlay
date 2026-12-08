import json
import logging
import os
import re
from functools import cache
from io import BytesIO

from redis import Redis, RedisError

from ...core.game_storage import PREVIEW_BUCKET, get_internal_storage
from ...repositories import create as repository


logger = logging.getLogger(__name__)
WINDOW_SIZE = 10
MEMORY_TTL = 24 * 60 * 60


@cache
def get_memory_redis() -> Redis:
    return Redis.from_url(os.environ["REDIS_URL"], decode_responses=True)


def token_estimate(value: str) -> int:
    """中文字符和英文文本分别估算 token，阈值按估算值触发。"""
    cjk = len(re.findall(r"[\u3400-\u9fff]", value))
    return cjk + (len(value) - cjk + 3) // 4


def save_artifact(task_id: str, name: str, data: bytes, media_type: str) -> str:
    key = f"trace/{task_id}/{name}"
    get_internal_storage().put_object(PREVIEW_BUCKET, key, BytesIO(data), len(data), content_type=media_type)
    return key


def load_artifact(key: str) -> bytes:
    response = get_internal_storage().get_object(PREVIEW_BUCKET, key)
    try:
        return response.read()
    finally:
        response.close()
        response.release_conn()


def save_json(task_id: str, name: str, value: object) -> str:
    return save_artifact(task_id, name + ".json", json.dumps(value, ensure_ascii=False).encode(), "application/json")


def load_json(key: str) -> dict:
    return json.loads(load_artifact(key))


def rebuild_memory(conversation: str, actor: str) -> dict:
    rows = repository.memory_events(conversation, actor)
    summary = next((payload for _, kind, payload in reversed(rows) if kind == "summary"), {})
    turns = [[event_id, payload] for event_id, kind, payload in rows if kind == "turn" and event_id > summary.get("through", 0)]
    pending = turns[:-WINDOW_SIZE]
    pending_text = json.dumps(pending, ensure_ascii=False)
    return {
        "version": rows[-1][0] if rows else 0,
        "summary": summary.get("text", ""),
        "recent": turns[-WINDOW_SIZE:],
        "pending": pending,
        "pending_tokens": token_estimate(pending_text) if pending else 0,
    }


def get_memory(conversation: str, actor: str) -> dict:
    key = f"create:memory:{conversation}:{actor}"
    try:
        raw = get_memory_redis().get(key)
        if raw:
            memory = json.loads(raw)
            if memory["version"] == repository.memory_version(conversation, actor):
                return memory
    except (RedisError, ValueError, KeyError):
        logger.warning("Unable to read cached creation memory")
    memory = rebuild_memory(conversation, actor)
    try:
        get_memory_redis().set(key, json.dumps(memory, ensure_ascii=False), ex=MEMORY_TTL)
    except RedisError:
        logger.warning("Unable to cache creation memory")
    return memory
