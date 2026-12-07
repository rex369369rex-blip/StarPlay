from time import time
from uuid import uuid4

from ...core.game_heat import GameHeat
from .client import get_heat_redis


MINUTE_SECONDS = 60
BUCKET_TTL = 2 * 60 * 60
WINDOW_MINUTES = 60
SNAPSHOT_TTL = 120

# Use Redis time to avoid recreating a bucket after its retention period.
RECORD_HEAT = """
local expires = tonumber(ARGV[3])
if tonumber(redis.call('TIME')[1]) >= expires or redis.call('EXISTS', KEYS[2]) == 1 then
    return 0
end
redis.call('ZINCRBY', KEYS[1], ARGV[1], ARGV[2])
redis.call('EXPIREAT', KEYS[1], expires)
redis.call('SET', KEYS[2], '1', 'EXAT', expires)
return 1
"""

CREATE_SNAPSHOT = """
local existing = redis.call('GET', KEYS[1])
if existing then
    return existing
end
redis.call('ZUNIONSTORE', KEYS[2], #KEYS - 2, unpack(KEYS, 3))
redis.call('EXPIRE', KEYS[2], ARGV[2])
redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[2])
return ARGV[1]
"""

READ_SNAPSHOT = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then
    return {0, {}}
end
return {1, redis.call('ZREVRANGE', KEYS[2], ARGV[2], ARGV[3], 'WITHSCORES')}
"""


def bucket_key(minute: int) -> str:
    return f"games:heat:minute:{minute}"


def record_game_heat(event: GameHeat) -> None:
    minute = int(event.occurred_at.timestamp()) // MINUTE_SECONDS
    expires = (minute + 1) * MINUTE_SECONDS + BUCKET_TTL
    get_heat_redis().eval(
        RECORD_HEAT, 2, bucket_key(minute), f"games:heat:event:{event.operation}",
        event.score, event.slug, expires,
    )


def snapshot_keys(minute: int) -> tuple[str, str]:
    key = f"games:heat:snapshot:{minute}"
    return f"{key}:version", key


def get_current_snapshot() -> str:
    minute = int(time()) // MINUTE_SECONDS
    version = f"{minute}-{uuid4().hex}"
    buckets = [bucket_key(minute - age) for age in range(WINDOW_MINUTES)]
    keys = (*snapshot_keys(minute), *buckets)
    return get_heat_redis().eval(CREATE_SNAPSHOT, len(keys), *keys, version, SNAPSHOT_TTL)


def read_snapshot(as_of: str, offset: int, size: int) -> list[tuple[str, int]] | None:
    minute = int(as_of.split("-", 1)[0])
    exists, values = get_heat_redis().eval(
        READ_SNAPSHOT, 2, *snapshot_keys(minute), as_of, offset, offset + size - 1,
    )
    if not exists:
        return None
    return [(slug, int(float(score))) for slug, score in zip(values[::2], values[1::2])]
