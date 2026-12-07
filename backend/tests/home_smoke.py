"""Run inside the backend container of an isolated Compose test project."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from time import monotonic, sleep, time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

from sqlalchemy import update

from app.core.db_config import get_db_engine
from app.core.game_heat import GameHeat, get_heat_weights
from app.middleware.rabbitmq.game_heat import publish_game_heat
from app.middleware.redis.client import get_heat_redis
from app.middleware.redis.game_heat import bucket_key, snapshot_keys
from app.models.games import Game, GameHeatCooldown


def call(path, *, method="GET", body=None, token=None, status=200, **params):
    headers = {"Content-Type": "application/json"} if body is not None else {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if params:
        path += "?" + urlencode(params)
    request = Request(
        f"http://localhost:8000/api/{path}",
        data=json.dumps(body).encode() if body is not None else None,
        headers=headers, method=method,
    )
    try:
        response = urlopen(request, timeout=10)
    except HTTPError as error:
        response = error
    with response:
        contents = response.read()
        assert response.status == status, (path, response.status, status, contents)
        return json.loads(contents) if contents else None


def eventually(check):
    deadline = monotonic() + 8
    while monotonic() < deadline:
        if check():
            return
        sleep(0.05)
    assert check(), "Condition did not become true"


def submit(path, method, token, **payload):
    operation_id = str(uuid4())
    result = call(path, method=method, token=token, body={"id": operation_id, **payload}, status=202)
    assert result["id"] == operation_id
    eventually(lambda: call(f"game-interactions/{operation_id}", token=token)["status"] == "applied")
    return operation_id


def main():
    suffix = uuid4().hex[:8]
    first, second, draft = [f"home-{name}-{suffix}" for name in ("first", "second", "draft")]
    first_path = f"games/{first}"
    tag = f"动作{suffix}"
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with get_db_engine().begin() as connection:
        connection.execute(Game.__table__.insert(), [
            {
                "slug": slug, "title": f"试验 {suffix}", "author": "Tester", "description": "Category",
                "cover_url": "/test.webp", "tags": [label], "status": status, "published_at": now,
            }
            for slug, label, status in [
                (first, tag, "published"), (second, "益智", "published"), (draft, tag, "draft"),
            ]
        ])

    assert {game["slug"] for game in call("games", q=suffix)} == {first, second}
    assert [game["slug"] for game in call("games", q="动作", tag=tag)] == [first]
    assert call("games", q=suffix, tag=tag[:-1]) == []
    assert call("games", q=suffix, limit=1, offset=1)[0]["slug"] == second
    assert call("games", q="%_!", tag=tag) == []
    assert call(first_path)["play_count"] == 0
    cache = get_heat_redis()
    minute = int(time()) // 60
    marker, board = snapshot_keys(minute)
    assert call("feed/hot")["source"] == "cumulative"
    empty_version = cache.get(marker)
    assert empty_version and not cache.exists(board)
    assert call("feed/hot")["source"] == "cumulative"
    assert cache.get(marker) == empty_version
    cache.delete(marker)

    call(f"games/{draft}/plays", method="POST", body={"id": str(uuid4())}, status=404)
    play_id = {"id": str(uuid4())}
    with ThreadPoolExecutor(max_workers=4) as pool:
        counts = list(pool.map(lambda _: call(f"{first_path}/plays", method="POST", body=play_id), range(8)))
    assert all(result["play_count"] == 1 for result in counts)

    credentials = {"email": f"home-{suffix}@example.com", "password": f"Example-{uuid4().hex}"}
    user = call("auth/register", method="POST", body=credentials, status=201)
    token = call("auth/login", method="POST", body=credentials)["access_token"]
    favorite_path = f"{first_path}/favorite"
    call(favorite_path, method="PUT", body={"favorited": True}, status=401)
    call("me/favorites", status=401)
    assert call("me/favorites", token=token) == []
    for state in (True, True, False, True):
        assert call(favorite_path, method="PUT", token=token, body={"favorited": state}) == {"favorited": state}
    assert [item["slug"] for item in call("me/favorites", token=token)] == [first]
    assert call(first_path, token=token)["favorited"] is True
    assert call(first_path)["favorited"] is False

    for state in (True, True, False, True):
        submit(f"{first_path}/like", "PUT", token, liked=state)
    comment_id = submit(f"{first_path}/comments", "POST", token, content=" hello ")
    call(f"{first_path}/comments", method="POST", token=token, status=202, body={"id": comment_id, "content": "hello"})
    assert [item["content"] for item in call(f"{first_path}/comments")["items"]] == ["hello"]
    assert call(first_path)["like_count"] == 1
    assert call(first_path)["play_count"] == 1

    weights = get_heat_weights()
    expected = sum(weights.values())
    minute = int(time()) // 60
    windows = [bucket_key(minute - 1), bucket_key(minute), bucket_key(minute + 1)]
    eventually(lambda: sum(cache.zscore(key, first) or 0 for key in windows) == expected)
    with get_db_engine().begin() as connection:
        connection.execute(
            update(GameHeatCooldown)
            .where(GameHeatCooldown.game_slug == first, GameHeatCooldown.user_id == user["id"])
            .values(awarded_at=now - timedelta(hours=1, seconds=1))
        )
    call(favorite_path, method="PUT", token=token, body={"favorited": False})
    call(favorite_path, method="PUT", token=token, body={"favorited": True})
    expected += weights["favorite"]
    eventually(lambda: sum(cache.zscore(key, first) or 0 for key in windows) == expected)
    assert any(0 < cache.ttl(key) <= 7260 for key in windows if cache.zscore(key, first))

    # Keep the requests away from minute rollover when asserting an exact window boundary.
    seconds_into_minute = time() % 60
    if seconds_into_minute >= 55:
        sleep(60 - seconds_into_minute + 0.1)
    minute = int(time()) // 60
    cache.zincrby(bucket_key(minute - 1), expected + 2, first)
    cache.zadd(bucket_key(minute - 1), {draft: expected + 1, second: 1})
    cache.zadd(bucket_key(minute - 59), {second: 1})
    cache.zadd(bucket_key(minute - 60), {second: 10000})
    cache.zadd(bucket_key(minute - 61), {second: 10000})
    with ThreadPoolExecutor(max_workers=8) as pool:
        pages = list(pool.map(lambda _: call("feed/hot", limit=1), range(12)))
    for page in pages:
        assert page["source"] == "rolling" and page["items"][0]["slug"] == first, page
        assert page["items"][0]["heat_score"] == 2 * expected + 2
        assert page["as_of"] == pages[0]["as_of"]
        assert page["next_offset"] == 2
    as_of = pages[0]["as_of"]
    snapshot_minute = int(as_of.split("-", 1)[0])
    marker, board = snapshot_keys(snapshot_minute)
    assert 0 < cache.ttl(marker) <= 120 and 0 < cache.ttl(board) <= 120
    cache.zincrby(bucket_key(snapshot_minute), 10000, second)
    next_page = call("feed/hot", as_of=as_of, offset=pages[0]["next_offset"], limit=1)
    assert [(item["slug"], item["heat_score"]) for item in next_page["items"]] == [(second, 2)]
    cache.pexpire(marker, 1)
    cache.pexpire(board, 1)
    eventually(lambda: not cache.exists(marker))
    call("feed/hot", as_of=as_of, offset=2, status=410)

    # Only the isolated test instance may have its Redis command permissions changed.
    cache.execute_command("ACL", "SETUSER", "default", "-eval")
    delayed_play = str(uuid4())
    delayed_key = f"games:heat:event:play:{first}:{delayed_play}"
    try:
        assert call(f"{first_path}/plays", method="POST", body={"id": delayed_play})["play_count"] == 2
        assert not cache.exists(delayed_key)
        fallback = call("feed/hot", limit=1)
        assert fallback["source"] == "cumulative"
        assert fallback["items"][0]["slug"] == first
        assert fallback["items"][0]["heat_score"] == expected + weights["play"]
        assert call("feed/hot", limit=1, **fallback["next_cursor"])["items"][0]["slug"] != first
        # Give the running consumer a chance to encounter the denied Redis command.
        sleep(0.5)
        assert not cache.exists(delayed_key)
    finally:
        cache.execute_command("ACL", "SETUSER", "default", "+eval")
    eventually(lambda: cache.exists(delayed_key))
    assert call(first_path)["play_count"] == 2

    occurred_at = datetime.now(timezone.utc) - timedelta(minutes=3)
    original_bucket = bucket_key(int(occurred_at.timestamp()) // 60)
    first_delivery = GameHeat(slug=second, operation=str(uuid4()), score=7, occurred_at=occurred_at)
    following_delivery = GameHeat(slug=second, operation=str(uuid4()), score=2, occurred_at=occurred_at)
    publish_game_heat(first_delivery)
    publish_game_heat(first_delivery)
    publish_game_heat(following_delivery)
    eventually(lambda: cache.exists(f"games:heat:event:{following_delivery.operation}"))
    assert cache.zscore(original_bucket, second) == 9
    print("Home smoke passed: catalog, interactions, snapshots, heat recovery and duplicate delivery")


if __name__ == "__main__":
    main()
