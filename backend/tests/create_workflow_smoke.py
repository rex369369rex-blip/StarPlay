"""在 Compose 后端容器中运行，使用真实存储和浏览器，模型输出固定。"""

import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy.orm import Session

from app.agent.memory.store import get_memory, get_memory_redis
from app.agent.models.deepseek import CreationModel, GenerationError
from app.agent.workflow.graph import execute_graph
from app.core.db_config import get_db_engine
from app.models.users import User
from app.repositories import create as repository
from app.services.create import save_preview
from app.services.create_events import events


DESIGN = {
    "title": "星光", "description": "点击按钮点亮星光。", "mechanics": "点击计数。",
    "visuals": "深蓝背景。", "tests": [
        {"action": "click", "target": "#start"}, {"action": "expect_text", "target": "#score", "text": "1"},
    ],
}
HTML = ('<!doctype html><html><body><button id="start">Start</button><p id="score">0</p>'
        '<script>document.querySelector("#start").onclick = () => '
        'document.querySelector("#score").textContent = "1"</script></body></html>')


class Interrupted(BaseException):
    pass


def new_task(user_id, idea):
    task_id = str(uuid4())
    repository.create_task(task_id, user_id, idea)
    assert repository.start_task(task_id)
    return task_id


async def collect(task_id, owner, cursor):
    return [event async for event in events(task_id, owner, cursor)]


def run(owner):
    recovered = new_task(owner, "恢复测试")
    times = {"coder": 0, "tester": 0}
    from app.agent.tools.browser import run_browser

    def fixed_model(messages, *, max_tokens):
        instruction = messages[0]["content"]
        if "压缩创作历史" in instruction:
            return json.dumps({"summary": "角色约束与玩法摘要"})
        if "网页游戏策划" in instruction:
            return json.dumps(DESIGN)
        if "网页游戏开发" in instruction:
            times["coder"] += 1
            html = HTML if times["coder"] > 1 else HTML.replace('textContent = "1"', 'textContent = "0"')
            return json.dumps({"html": html})
        return json.dumps({"approved": True, "reason": "审核通过"})

    def browser_with_interruption(html, steps):
        times["tester"] += 1
        if times["tester"] == 1:
            raise Interrupted
        return run_browser(html, steps)

    with patch("app.agent.models.deepseek.complete", fixed_model), patch(
        "app.agent.workflow.graph.run_browser", browser_with_interruption,
    ):
        try:
            with TemporaryDirectory() as first:
                execute_graph(recovered, recovered, "恢复测试", Path(first), save_preview)
        except Interrupted:
            pass
        else:
            raise AssertionError("The first execution should be interrupted inside Tester")
        cursor = repository.stream_events(recovered, 0)[-1].id
        with TemporaryDirectory() as second:
            execute_graph(recovered, recovered, "恢复测试", Path(second), save_preview)
        assert times == {"coder": 2, "tester": 3}, times
        assert repository.get_task(recovered, owner)[0].status == "preview_ready"
        replayed = "".join(asyncio.run(collect(recovered, owner, cursor)))
        assert "event: preview_ready" in replayed and '"draft"' in replayed and '"stage": "planning"' not in replayed
        assert '"attempt": 1' in replayed
        print("SQLite recovery in a new temporary directory, one repair, real browser and SSE replay passed")

        model = CreationModel(recovered, recovered)
        for index in range(12):
            model.record_turn("memory-test", str(index), {"input": "星星" * 100}, {"output": index})
        pending = get_memory(recovered, "memory-test")
        assert len(pending["recent"]) == 10 and len(pending["pending"]) == 2
        with patch.dict(os.environ, {"CREATE_SUMMARY_TOKENS": "1"}):
            compressed = model.compact("memory-test")
        assert compressed["summary"] and not compressed["pending"] and len(compressed["recent"]) == 10
        redis = get_memory_redis()
        key = f"create:memory:{recovered}:memory-test"
        assert 86_390 <= redis.ttl(key) <= 86_400
        redis.delete(key)
        assert get_memory(recovered, "memory-test") == compressed
        assert len(repository.memory_events(recovered, "memory-test")) == 13
        print("Ordered MySQL turns, 10-round window, summary and Redis reconstruction passed")

        exhausted = new_task(owner, "修复上限")
        with patch("app.agent.workflow.graph.run_browser", return_value={"ok": False, "errors": ["expected"]}):
            with TemporaryDirectory() as directory:
                try:
                    execute_graph(exhausted, exhausted, "修复上限", Path(directory), save_preview)
                except GenerationError as error:
                    repository.fail_task(exhausted, str(error))
        rows = repository.stream_events(exhausted, 0)
        assert [event.payload["attempt"] for event in rows
                if event.actor == "tester" and event.payload.get("state") == "failed"] == [0, 1, 2, 3]
        assert repository.get_task(exhausted, owner)[1] is None

        denied = new_task(owner, "审核拒绝")
        def reject_review(messages, *, max_tokens):
            if "游戏审核 Agent" in messages[0]["content"]:
                return json.dumps({"approved": False, "reason": "拒绝测试"})
            return fixed_model(messages, max_tokens=max_tokens)

        with patch("app.agent.models.deepseek.complete", reject_review), TemporaryDirectory() as directory:
            try:
                execute_graph(denied, denied, "审核拒绝", Path(directory), save_preview)
            except GenerationError as error:
                repository.fail_task(denied, str(error))
        task, game = repository.get_task(denied, owner)
        assert task.status == "failed" and "拒绝测试" in task.error and game is None
        print("Three-repair limit and reviewer rejection passed")


if __name__ == "__main__":
    owner = str(uuid4())
    with Session(get_db_engine()) as session, session.begin():
        session.add(User(id=owner, email=f"graph-{owner}@example.com"))
    run(owner)
