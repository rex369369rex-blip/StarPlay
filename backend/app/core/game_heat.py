import logging
import os
from dataclasses import dataclass
from datetime import datetime
from functools import cache

from redis import Redis, RedisError
from redis.backoff import NoBackoff
from redis.retry import Retry


logger = logging.getLogger(__name__)
MINUTE_SECONDS = 60
BUCKET_TTL = 2 * 60 * 60


@dataclass(frozen=True)
class GameHeat:
    slug: str
    operation: str
    score: int
    occurred_at: datetime


@cache
def get_heat_weights() -> dict[str, int]:
    defaults = {"play": 1, "like": 3, "favorite": 5, "comment": 4}
    weights = {
        kind: int(os.getenv(f"GAME_HEAT_{kind.upper()}_WEIGHT", default))
        for kind, default in defaults.items()
    }
    if any(not 1 <= weight <= 10000 for weight in weights.values()):
        raise ValueError("Game heat weights must be integers from 1 to 10000")
    return weights


@cache
def get_heat_redis() -> Redis:
    return Redis.from_url(
        os.environ["REDIS_URL"], decode_responses=True,
        socket_connect_timeout=0.2, socket_timeout=0.3, retry=Retry(NoBackoff(), 0),
    )


def bucket_key(minute: int) -> str:
    return f"games:heat:minute:{minute}"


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


def record_game_heat(event: GameHeat | None) -> None:
    """Best-effort Redis write after the business transaction commits."""
    if event is None:
        return
    minute = int(event.occurred_at.timestamp()) // MINUTE_SECONDS
    expires = (minute + 1) * MINUTE_SECONDS + BUCKET_TTL
    try:
        get_heat_redis().eval(
            RECORD_HEAT, 2, bucket_key(minute), f"games:heat:event:{event.operation}",
            event.score, event.slug, expires,
        )
    except RedisError:
        logger.exception("Failed to record game heat for %s", event.operation)
