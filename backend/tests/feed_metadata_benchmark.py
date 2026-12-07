"""Compare the Feed service with the same 120-game fixture in an isolated Compose stack."""

import inspect
from datetime import datetime, timezone
from math import ceil
from time import perf_counter, time

from fastapi import BackgroundTasks
from sqlalchemy import event
from sqlalchemy.dialects.mysql import insert

from app.core.db_config import get_db_engine
from app.middleware.redis.client import get_heat_redis
from app.middleware.redis.game_heat import bucket_key
from app.models.games import Game
from app.services import feed


def main():
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    entries = [
        {
            "slug": f"metadata-bench-{index:03}", "title": f"Benchmark game {index}",
            "author": "Benchmark author", "description": "说明" * 230,
            "cover_url": f"/examples/{index}.webp", "tags": ["冒险", "剧情"],
            "status": "published", "published_at": now,
        }
        for index in range(120)
    ]
    engine = get_db_engine()
    with engine.begin() as connection:
        statement = insert(Game).values(entries)
        connection.execute(statement.on_duplicate_key_update(slug=Game.slug))

    cache = get_heat_redis()
    minute = int(time()) // 60
    cache.zadd(bucket_key(minute), {entry["slug"]: index + 1 for index, entry in enumerate(entries)})
    as_of = feed.game_heat.get_current_snapshot()
    has_metadata_cache = "background_tasks" in inspect.signature(feed.get_hot_feed).parameters

    def request():
        if has_metadata_cache:
            return feed.get_hot_feed(None, 20, as_of, 0, None, BackgroundTasks())
        return feed.get_hot_feed(None, 20, as_of, 0, None)

    if has_metadata_cache:
        from app.middleware.redis.game_metadata import write_metadata
        from app.repositories.games import get_published_game_metadata

        write_metadata(get_published_game_metadata([entry["slug"] for entry in entries]))

    for _ in range(30):
        assert len(request()["items"]) == 20

    selects = metadata_selects = 0

    @event.listens_for(engine, "before_cursor_execute")
    def count_reads(conn, cursor, statement, parameters, context, executemany):
        nonlocal selects, metadata_selects
        if statement.lstrip().upper().startswith("SELECT"):
            selects += 1
            if "games.description" in statement:
                metadata_selects += 1

    timings = []
    for _ in range(300):
        start = perf_counter()
        request()
        timings.append((perf_counter() - start) * 1000)
    p95 = sorted(timings)[ceil(len(timings) * 0.95) - 1]
    print(f"requests=300 p95_ms={p95:.2f} mysql_selects={selects} mysql_metadata_selects={metadata_selects}")


if __name__ == "__main__":
    main()
