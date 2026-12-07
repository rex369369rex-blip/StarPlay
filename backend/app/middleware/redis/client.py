import os
from functools import cache

from redis import Redis
from redis.backoff import NoBackoff
from redis.retry import Retry


def create_session_redis() -> Redis:
    return Redis.from_url(
        os.environ["REDIS_URL"], decode_responses=True, socket_connect_timeout=5, socket_timeout=5,
    )


@cache
def get_heat_redis() -> Redis:
    return Redis.from_url(
        os.environ["REDIS_URL"], decode_responses=True,
        socket_connect_timeout=0.2, socket_timeout=0.3, retry=Retry(NoBackoff(), 0),
    )
