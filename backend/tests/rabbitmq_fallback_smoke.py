"""Run 'offline' with RabbitMQ stopped, then 'replay' after it restarts."""

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select

from app.core.db_config import get_db_engine
from app.core.game_heat import get_heat_weights
from app.middleware.rabbitmq.game_interactions import publish_game_interaction
from app.models.games import Game
from home_smoke import call, submit


STATE = Path("/tmp/rabbitmq-fallback-smoke.json")
SLUG = "starport-courier"
GAME_PATH = f"games/{SLUG}"


def popularity():
    with get_db_engine().connect() as connection:
        return connection.scalar(select(Game.popularity).where(Game.slug == SLUG))


def offline():
    identity = uuid4().hex
    credentials = {"email": f"fallback-{identity}@example.com", "password": f"Example-{identity}"}
    user = call("auth/register", method="POST", body=credentials, status=201)
    token = call("auth/login", method="POST", body=credentials)["access_token"]
    baseline = popularity()

    def interact(kind, path, method, **payload):
        operation_id = str(uuid4())
        body = {"id": operation_id, **payload}
        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(
                lambda _: call(path, method=method, token=token, body=body, status=202),
                range(4),
            ))
        assert all(result == {"id": operation_id, "status": "applied"} for result in results)
        assert call(f"game-interactions/{operation_id}", token=token)["status"] == "applied"
        return {**body, "kind": kind, "user_id": user["id"], "slug": SLUG}

    like = interact("like", f"{GAME_PATH}/like", "PUT", liked=True)
    assert call(GAME_PATH, token=token)["liked"] is True
    interact("like", f"{GAME_PATH}/like", "PUT", liked=False)
    assert call(GAME_PATH, token=token)["liked"] is False
    comment = interact("comment", f"{GAME_PATH}/comments", "POST", content=f"Fallback {identity}")
    expected = baseline + get_heat_weights()["like"] + get_heat_weights()["comment"]
    assert popularity() == expected
    assert sum(item["content"] == comment["content"] for item in call(f"{GAME_PATH}/comments")["items"]) == 1
    STATE.write_text(json.dumps({"token": token, "like": like, "comment": comment, "popularity": expected}))
    print("RabbitMQ offline: concurrent retries applied once, unlike and comment committed, cumulative heat correct")


def replay():
    state = json.loads(STATE.read_text())
    token = state["token"]
    for key in ("like", "comment"):
        publish_game_interaction(state[key])
    # This marker follows both replays through the queue's single active consumer.
    submit(f"{GAME_PATH}/comments", "POST", token, content=f"Queue recovered {uuid4().hex}")
    assert call(GAME_PATH, token=token)["liked"] is False
    comments = call(f"{GAME_PATH}/comments")["items"]
    assert sum(item["content"] == state["comment"]["content"] for item in comments) == 1
    assert popularity() == state["popularity"] + get_heat_weights()["comment"]
    STATE.unlink()
    print("RabbitMQ restored: replayed operations did not alter state or add heat twice")


if __name__ == "__main__":
    {"offline": offline, "replay": replay}[sys.argv[1]]()
