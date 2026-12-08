"""在 Compose 后端容器中运行，使用真实存储和浏览器，模型输出固定。"""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy.orm import Session

from app.agent.memory.store import get_memory, get_memory_redis
from app.agent.models.deepseek import CreationModel, GenerationError
from app.agent.workflow.graph import execute_graph
from app.agent.tools import runtime
from app.agent.tools.game_html import SECURITY_MESSAGE
from app.core.db_config import get_db_engine
from app.models.users import User
from app.repositories import create as repository
from app.services.create import prepare_publication
from app.services.create_events import events
from app.services.exceptions import ServiceError


DESIGN = {
    "title": "星光", "description": "点击按钮点亮星光。", "mechanics": "点击计数。",
    "visuals": "深蓝背景。", "tests": [
        {"action": "click", "target": "#start"}, {"action": "expect_text", "target": "#score", "text": "1"},
    ],
}
HTML = ('<!doctype html><html><body><button id="start">Start</button><p id="score">0</p>'
        '<script>document.querySelector("#start").onclick = () => '
        'document.querySelector("#score").textContent = "1"</script></body></html>')


def check_edit_file(tools, folder):
    entry = Path(folder) / "index.html"
    original = b"<!doctype html>\r\n<html><style>body { background-color: white; }</style><body>aaaa</body></html>\r\n"
    entry.write_bytes(original)
    args = {"filename": "index.html", "target_content": "background-color: white;", "replacement_content": "background-color: black;"}
    assert_tool_error(lambda: tools.invoke("reviewer", "edit_file", args), "forbidden")
    assert_tool_error(lambda: tools.invoke("coder", "edit_file", {**args, "filename": "../index.html"}), "invalid_arguments")
    assert_tool_error(lambda: tools.invoke("coder", "edit_file", {**args, "target_content": ""}), "invalid_arguments")
    assert_tool_error(lambda: tools.invoke("coder", "edit_file", {**args, "target_content": "absent"}), "target_not_found")
    assert_tool_error(lambda: tools.invoke("coder", "edit_file", {**args, "target_content": "aaa"}), "target_not_unique")
    assert entry.read_bytes() == original
    assert tools.invoke("coder", "read_file", {"path": "index.html"})["content"] == original.decode()
    assert tools.invoke("coder", "edit_file", args)["replacements"] == 1
    assert entry.read_bytes() == original.replace(b"background-color: white;", b"background-color: black;")
    tools.invoke("coder", "edit_file", {**args, "target_content": "aaaa", "replacement_content": ""})
    assert b"<body></body>" in entry.read_bytes()


class Interrupted(BaseException):
    pass


def assert_tool_error(action, code):
    try:
        action()
    except runtime.ToolError as error:
        assert error.code == code, error.as_dict()
    else:
        raise AssertionError(f"Expected {code}")


def check_runtime():
    with TemporaryDirectory() as folder:
        tools = runtime.ToolRuntime("runtime-test", Path(folder))
        check_edit_file(tools, folder)
        assert_tool_error(lambda: tools.invoke("planner", "write_file", {}), "forbidden")
        assert_tool_error(lambda: tools.invoke("coder", "missing", {}), "unavailable")
        assert_tool_error(lambda: tools.invoke("coder", "write_file", {
            "path": "../index.html", "content": "test",
        }), "invalid_arguments")
        assert_tool_error(lambda: tools.invoke("coder", "read_file", {
            "path": "index.html", "offset": "0",
        }), "invalid_arguments")
        entry = Path(folder) / "index.html"
        tools.invoke("coder", "write_file", {"path": "index.html", "content": HTML})
        for value in ("window.top", "window.parent", "document.cookie", "localStorage",
                      "http://example.invalid", "HTTPS://example.invalid"):
            assert_tool_error(lambda: tools.invoke("coder", "write_file", {
                "path": "index.html", "content": HTML.replace("</body>", f"<p>{value}</p></body>"),
            }), "unsafe_game_html")
            assert entry.read_text(encoding="utf-8") == HTML
        for suffix in ("js", "exe", "sh"):
            assert_tool_error(lambda: tools.invoke("coder", "write_file", {
                "path": f"index.{suffix}", "content": HTML,
            }), "invalid_arguments")
            assert not (Path(folder) / f"index.{suffix}").exists()
        full = "大型结果" * 5000
        reference = tools.context_result(full, "大结果摘要")
        assert set(reference) == {"summary", "path"}
        chunks = []
        offset = 0
        while offset is not None:
            part = tools.invoke("reviewer", "read_file", {"path": reference["path"], "offset": offset})
            chunks.append(part["content"])
            offset = part["next_offset"]
        assert "".join(chunks) == full

        processes = []
        popen = subprocess.Popen
        def sleeping_worker(command, **options):
            worker = popen([sys.executable, "-c", "import time; time.sleep(30)"], **options)
            processes.append(worker)
            return worker

        with patch.object(runtime.subprocess, "Popen", sleeping_worker):
            assert_tool_error(lambda: runtime.execute("read_file", {}, Path(folder), "test", 0.2), "timeout")
        assert processes[0].poll() is not None

    with patch.object(runtime, "monotonic", return_value=10) as clock:
        for _ in range(3):
            runtime.finish_circuit("smoke-probe", runtime.enter_circuit("smoke-probe"), False)
        assert_tool_error(lambda: runtime.enter_circuit("smoke-probe"), "circuit_open")
        clock.return_value = 40
        ticket = runtime.enter_circuit("smoke-probe")
        assert_tool_error(lambda: runtime.enter_circuit("smoke-probe"), "circuit_open")
        runtime.finish_circuit("smoke-probe", ticket, False)
        assert_tool_error(lambda: runtime.enter_circuit("smoke-probe"), "circuit_open")
        clock.return_value = 70
        runtime.finish_circuit("smoke-probe", runtime.enter_circuit("smoke-probe"), True)
        runtime.finish_circuit("smoke-probe", runtime.enter_circuit("smoke-probe"), True)
    print("Role restrictions, parameter validation, pagination, process termination and half-open probes passed")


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
    real_execute = runtime.execute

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

    browser_handler = None
    model_handler = fixed_model

    def execute_tool(name, args, directory, task_id, timeout):
        if name == "model":
            if any(tool["function"]["name"] == "edit_file" for tool in args["tools"]):
                message = args["messages"][-1]
                if message["role"] == "tool" and "replacements" in json.loads(message["content"]):
                    return {"content": '{"edited":true}', "tool_calls": []}
                entry = (directory / "index.html").read_text(encoding="utf-8")
                target, replacement = ('textContent = "0"', 'textContent = "1"')
                if target not in entry:
                    target, replacement = replacement, target
                if message["role"] != "tool":
                    times["coder"] += 1
                    target = "deliberately missing"
                else:
                    assert json.loads(message["content"])["error"]["code"] == "target_not_found"
                return {"content": "", "tool_calls": [{
                    "type": "function", "id": "edit-" + str(len(args["messages"])), "function": {
                        "name": "edit_file", "arguments": json.dumps({
                            "filename": "index.html", "target_content": target, "replacement_content": replacement,
                        }),
                    },
                }]}
            return {"content": model_handler(args["messages"], max_tokens=args["max_tokens"]), "tool_calls": []}
        if name == "playwright":
            times["tester"] += 1
            if times["tester"] == 1:
                raise Interrupted
            if browser_handler:
                return browser_handler()
        return real_execute(name, args, directory, task_id, timeout)

    with patch.object(runtime, "execute", execute_tool):
        try:
            with TemporaryDirectory() as first:
                execute_graph(recovered, recovered, "恢复测试", Path(first))
        except Interrupted:
            pass
        else:
            raise AssertionError("The first execution should be interrupted inside Tester")
        cursor = repository.stream_events(recovered, 0)[-1].id
        with TemporaryDirectory() as second:
            execute_graph(recovered, recovered, "恢复测试", Path(second))
        assert times == {"coder": 2, "tester": 3}, times
        assert repository.get_task(recovered, owner)[0].status == "preview_ready"
        replayed = "".join(asyncio.run(collect(recovered, owner, cursor)))
        assert "event: preview_ready" in replayed and '"draft"' in replayed and '"stage": "planning"' not in replayed
        assert '"attempt": 1' in replayed
        print("SQLite recovery in a new temporary directory, one repair, real browser and SSE replay passed")

        secured = new_task(owner, "安全拦截后重写")

        def repair_unsafe(messages, *, max_tokens):
            if "网页游戏开发" in messages[0]["content"]:
                assert "你唯一的任务是生成纯前端 HTML 游戏。" in messages[0]["content"]
                if SECURITY_MESSAGE not in messages[-1]["content"]:
                    return json.dumps({"html": HTML.replace("</body>", "<p>localStorage</p></body>")})
            return fixed_model(messages, max_tokens=max_tokens)

        model_handler = repair_unsafe
        with TemporaryDirectory() as directory:
            extra = Path(directory) / "ignored.js"
            extra.write_text("fixture", encoding="utf-8")
            execute_graph(secured, secured, "安全拦截后重写", Path(directory))
            assert not extra.exists()
        error = repository.get_event(secured, "coder-0:write_file:error")
        assert error["code"] == "unsafe_game_html" and error["message"] == SECURITY_MESSAGE
        assert not repository.get_event(secured, "tester-0:tool:input")
        task, version = repository.get_task(secured, owner)
        assert task.status == "preview_ready"
        with patch("app.services.create.get_internal_storage") as get_storage:
            storage = get_storage.return_value
            response = storage.get_object.return_value
            response.read.return_value = b"<html><p>localStorage</p></html>"
            try:
                prepare_publication(version, None, None)
            except ServiceError as error:
                assert error.status == 422 and str(error) == SECURITY_MESSAGE
            else:
                raise AssertionError("Unsafe stored preview should be rejected")
            storage.put_object.assert_not_called()
            response.close.assert_called_once()
            response.release_conn.assert_called_once()
            response.read.return_value = HTML.encode()
            prepare_publication(version, None, None)
            bucket, key, body, size = storage.put_object.call_args.args
            assert bucket == "games" and key == version.entry_object_key
            assert body.read() == HTML.encode() and size == len(HTML.encode())
        model_handler = fixed_model
        print("Unsafe write, automatic rewrite, extra file cleanup and publication recheck passed")

        with TemporaryDirectory() as workspace:
            model = CreationModel(recovered, recovered, runtime.ToolRuntime(recovered, Path(workspace)))
            for index in range(12):
                model.record_turn("planner", f"memory-{index}", {"input": "星星" * 100}, {"output": index})
            pending = get_memory(recovered, "planner")
            assert len(pending["recent"]) == 10 and len(pending["pending"]) == 3
            with patch.dict(os.environ, {"CREATE_SUMMARY_TOKENS": "1"}):
                compressed = model.compact("planner")
        assert compressed["summary"] and not compressed["pending"] and len(compressed["recent"]) == 10
        redis = get_memory_redis()
        key = f"create:memory:{recovered}:planner"
        assert 86_390 <= redis.ttl(key) <= 86_400
        redis.delete(key)
        assert get_memory(recovered, "planner") == compressed
        assert len(repository.memory_events(recovered, "planner")) == 14
        print("Ordered MySQL turns, 10-round window, summary and Redis reconstruction passed")

        exhausted = new_task(owner, "修复上限")
        browser_handler = lambda: {"ok": False, "errors": ["expected"]}
        with TemporaryDirectory() as directory:
            try:
                execute_graph(exhausted, exhausted, "修复上限", Path(directory))
            except GenerationError as error:
                repository.fail_task(exhausted, str(error))
        browser_handler = None
        rows = repository.stream_events(exhausted, 0)
        assert [event.payload["attempt"] for event in rows
                if event.actor == "tester" and event.payload.get("state") == "failed"] == [0, 1, 2, 3]
        assert repository.get_task(exhausted, owner)[1] is None

        denied = new_task(owner, "审核拒绝")
        def reject_review(messages, *, max_tokens):
            if "游戏审核 Agent" in messages[0]["content"]:
                return json.dumps({"approved": False, "reason": "拒绝测试"})
            return fixed_model(messages, max_tokens=max_tokens)

        model_handler = reject_review
        with TemporaryDirectory() as directory:
            try:
                execute_graph(denied, denied, "审核拒绝", Path(directory))
            except GenerationError as error:
                repository.fail_task(denied, str(error))
        task, game = repository.get_task(denied, owner)
        assert task.status == "failed" and "拒绝测试" in task.error and game is None
        print("Three-repair limit and reviewer rejection passed")

        def timed_out():
            raise runtime.ToolError("timeout", "injected deadline")

        def verify_fallback(messages, *, max_tokens):
            if "游戏审核 Agent" in messages[0]["content"]:
                assert runtime.TEST_FALLBACK in messages[-1]["content"]
            return fixed_model(messages, max_tokens=max_tokens)

        browser_handler = timed_out
        model_handler = verify_fallback
        for expected in ("timeout", "timeout", "timeout", "circuit_open"):
            degraded = new_task(owner, "测试工具降级")
            with TemporaryDirectory() as directory:
                execute_graph(degraded, degraded, "测试工具降级", Path(directory))
            assert repository.get_event(degraded, "tester-0:playwright:error")["code"] == expected
            assert repository.get_task(degraded, owner)[0].status == "preview_ready"
            assert any(event.payload.get("state") == "skipped" for event in repository.stream_events(degraded, 0))
        print("Playwright timeout and open circuit skip to review with the required fallback")


if __name__ == "__main__":
    check_runtime()
    owner = str(uuid4())
    with Session(get_db_engine()) as session, session.begin():
        session.add(User(id=owner, email=f"graph-{owner}@example.com"))
    run(owner)
