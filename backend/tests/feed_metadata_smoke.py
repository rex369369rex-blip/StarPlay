"""Exercise Feed metadata against the real MySQL and Redis in an isolated stack."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from subprocess import run
from sys import executable
from time import sleep, time
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import update

from app.core.db_config import get_db_engine
from app.middleware.redis import game_heat, game_metadata
from app.middleware.redis.client import get_heat_redis
from app.models.games import Game
from app.repositories import games
from app.services import feed
from home_smoke import call, eventually


def main():
    cache = get_heat_redis()
    prefix = f"metadata-smoke-{uuid4().hex[:8]}"
    slugs = [f"{prefix}-{index:03}" for index in range(105)]
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with get_db_engine().begin() as connection:
        connection.execute(Game.__table__.insert(), [
            {
                "slug": slug, "title": f"Test game {index}", "author": "Tester", "description": "Game metadata",
                "cover_url": "/test.webp", "tags": ["Action"], "status": "published", "published_at": now,
            }
            for index, slug in enumerate(slugs)
        ])

    seconds_into_minute = time() % 60
    if seconds_into_minute > 55:
        sleep(60 - seconds_into_minute + 0.1)
    minute = int(time()) // 60
    cache.zadd(game_heat.bucket_key(minute), {slug: 10_000_000 - index for index, slug in enumerate(slugs)})
    cache.delete(*game_heat.snapshot_keys(minute))

    with ThreadPoolExecutor(max_workers=8) as pool:
        pages = list(pool.map(lambda _: call("feed/hot", limit=10), range(12)))
    assert all([item["slug"] for item in page["items"]] == slugs[:10] for page in pages)
    key = game_metadata.metadata_key
    eventually(lambda: cache.exists(*[key(slug) for slug in slugs[:100]]) == 100)
    assert cache.exists(*[key(slug) for slug in slugs[100:]]) == 0
    assert 0 < cache.ttl(key(slugs[0])) <= 330

    with get_db_engine().begin() as connection:
        connection.execute(update(Game).where(Game.slug == slugs[0]).values(title="New title", play_count=7))
        connection.execute(update(Game).where(Game.slug == slugs[9]).values(description="Refreshed metadata"))
    run([executable, "-m", "app.unpublish_game", slugs[1]], check=True)
    assert not cache.exists(key(slugs[1]))
    cache.delete(key(slugs[9]))
    cache.delete(key(slugs[99]))
    def rolling_page(**kwargs):
        return call("feed/hot", as_of=pages[0]["as_of"], offset=0, limit=10, **kwargs)

    eventually(lambda: [item["slug"] for item in rolling_page()["items"]] == [slugs[0], *slugs[2:11]])
    eventually(lambda: any(item["description"] == "Refreshed metadata" for item in rolling_page()["items"]))
    page = rolling_page()
    assert page["items"][0]["title"] == "Test game 0" and page["items"][0]["play_count"] == 0
    assert slugs[1] not in [item["slug"] for item in page["items"]]
    assert len(page["items"]) == 10 and page["items"][-1]["slug"] == slugs[10]
    call(f"games/{slugs[1]}", status=404)
    assert any(item["description"] == "Refreshed metadata" for item in page["items"])
    eventually(lambda: cache.exists(key(slugs[9])))
    assert not cache.exists(key(slugs[99]))

    credentials = {"email": f"{prefix}@example.com", "password": f"Example-{uuid4().hex}"}
    call("auth/register", method="POST", body=credentials, status=201)
    token = call("auth/login", method="POST", body=credentials)["access_token"]
    call(f"games/{slugs[0]}/favorite", method="PUT", body={"favorited": True}, token=token)
    signed_in = rolling_page(token=token)
    assert signed_in["items"][0]["favorited"] is True
    assert signed_in["items"][0]["play_count"] == 7
    assert page["items"][0]["favorited"] is False

    # Fail only the metadata cache while the Redis rank snapshot remains available.
    cache.execute_command("ACL", "SETUSER", "default", "-mget")
    try:
        eventually(lambda: rolling_page()["items"][0]["title"] == "New title")
        degraded = rolling_page()
        assert degraded["source"] == "rolling"
        assert degraded["items"][0]["title"] == "New title"
        assert degraded["items"][0]["play_count"] == 7
    finally:
        cache.execute_command("ACL", "SETUSER", "default", "+mget")

    # Concurrent attempts see the batch completed after acquiring the lock and skip rebuilding it.
    page_metadata = games.get_published_game_metadata([slugs[0]])
    cache.delete(key(slugs[0]))
    with patch.object(games, "get_latest_game_metadata", wraps=games.get_latest_game_metadata) as load:
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda _: feed.prewarm_metadata(page_metadata, None), range(12)))
        assert load.call_count == 1

    first, second = slugs[80:82]
    with patch.object(cache, "mget", wraps=cache.mget) as mget, patch.object(game_metadata, "monotonic") as clock:
        clock.return_value = 100
        assert first in game_metadata.read_metadata([first])
        clock.return_value = 101
        assert set(game_metadata.read_metadata([first, second])) == {first, second}
        mget.assert_called_with([key(second)])
        clock.return_value = 104.99
        assert first in game_metadata.read_metadata([first])
        assert mget.call_count == 2
        clock.return_value = 105
        assert first in game_metadata.read_metadata([first])
        assert mget.call_count == 3
        game_metadata.delete_metadata(first)
        assert not game_metadata.read_metadata([first])
        assert mget.call_count == 4
    print("Feed metadata smoke passed: 5s local TTL, Redis batching and fallback, warmup, singleflight and visibility")


if __name__ == "__main__":
    main()
