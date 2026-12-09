import json
import os
from itertools import count
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ...repositories import create as repository
from ..memory.store import get_memory, load_json, save_artifact, save_json
from ..tools.runtime import REMOTE_TIMEOUT, ToolError, ToolRuntime, task_path


JSON_RETRY_LIMIT = 2
CONSECUTIVE_TOOL_FAILURE_LIMIT = 3


class GenerationError(RuntimeError):
    """可向创作者展示的生成错误。"""


def parse_model_json(content: str) -> dict:
    if not isinstance(content, str):
        raise ValueError("模型输出必须是 JSON 文本。")
    try:
        result = json.loads(content)
    except json.JSONDecodeError as error:
        raise ValueError(f"JSON 无法解析（第 {error.lineno} 行，第 {error.colno} 列：{error.msg}）。") from None
    except RecursionError:
        raise ValueError("JSON 嵌套层级过深。") from None
    if not isinstance(result, dict):
        raise ValueError("JSON 顶层必须是对象。")
    return result


def complete(messages: list[dict], *, max_tokens: int, tools: list[dict]) -> dict:
    body = json.dumps({
        "model": "deepseek-flash", "thinking": {"type": "disabled"},
        "messages": messages, "response_format": {"type": "json_object"},
        "max_tokens": max_tokens,
        **({"tools": tools} if tools else {}),
    }, ensure_ascii=False).encode()
    request = Request("https://api.deepseek.com/chat/completions", data=body, headers={
        "Authorization": "Bearer " + os.environ["DEEPSEEK_API_KEY"].strip(), "Content-Type": "application/json",
    })
    try:
        with urlopen(request, timeout=REMOTE_TIMEOUT) as response:
            choice = json.load(response)["choices"][0]
        if choice["finish_reason"] == "length":
            raise ToolError("invalid_result", "模型输出超出长度限制，请尝试简化创意。")
        message = choice["message"]
        return {"content": message.get("content") or "", "tool_calls": message.get("tool_calls") or []}
    except HTTPError as error:
        error.close()
        status = error.code
        code = "unavailable" if status in (401, 403, 429) or status >= 500 else "invalid_arguments"
        raise ToolError(code, f"DeepSeek 请求失败（HTTP {status}）。") from None
    except TimeoutError:
        raise ToolError("timeout", "等待 DeepSeek 响应超时。") from None
    except URLError as error:
        code = "timeout" if isinstance(error.reason, TimeoutError) else "unavailable"
        raise ToolError(code, "暂时无法连接 DeepSeek 或等待响应超时。") from None
    except (ValueError, KeyError, TypeError, IndexError):
        raise ToolError("execution_error", "DeepSeek 返回了无法识别的内容。") from None


class CreationModel:
    def __init__(self, task_id: str, conversation: str, runtime: ToolRuntime) -> None:
        self.task_id = task_id
        self.conversation = conversation
        self.runtime = runtime

    def call(
        self, actor: str, run: str, messages: list[dict], max_tokens: int, *,
        allow_tools: bool = False, edit: bool = False,
    ) -> dict:
        result_key = f"{run}:model:output"
        existing = repository.get_event(self.task_id, result_key)
        if existing:
            payload = load_json(existing["object_key"]) if "object_key" in existing else existing
            try:
                result = parse_model_json(payload["content"])
            except ValueError:
                # 事件保留首次写入，旧版本留下的无效输出需要另存修正结果。
                result_key = f"{run}:model:corrected-output"
                existing = repository.get_event(self.task_id, result_key)
                if existing:
                    payload = load_json(existing["object_key"]) if "object_key" in existing else existing
                    result = parse_model_json(payload["content"])
        if not existing:
            try:
                payload, result = self.complete_turn(actor, run, messages, max_tokens, allow_tools, edit)
            except ToolError as error:
                repository.append_event(self.task_id, f"{run}:model:error", actor, "model_error", error.as_dict())
                raise GenerationError(f"{actor} 模型调用失败（{error.code}）：{error}") from None
            repository.append_event(self.task_id, result_key, actor, "model_output",
                                    self.trace_payload(f"{run}-model-output", payload))
        if edit:
            if result.get("edited") is not True or "edit_object_key" not in payload:
                raise GenerationError("开发 Agent 未确认完成有效的代码替换。")
            return {"edit_object_key": payload["edit_object_key"]}
        return result

    def complete_turn(
        self, actor: str, run: str, messages: list[dict], max_tokens: int, allow_tools: bool, edit: bool,
    ) -> tuple[dict, dict]:
        messages = list(messages)
        tools = self.runtime.model_tools(actor, edit=edit) if allow_tools else []
        allowed = {tool["function"]["name"] for tool in tools}
        edited = False
        json_retries = 0
        consecutive_tool_failures = 0
        if tools:
            messages[0] = {**messages[0], "content": messages[0]["content"] + (
                "\n输入若包含 path 和 summary，可调用 read_file 读取该文件，按 next_offset 分页。"
                "需要修改或审核完整代码时，请读取相关文件的全部页。"
            )}
        for index in count():
            step = run if index == 0 else f"{run}-step-{index}"
            repository.append_event(self.task_id, f"{step}:model:input", actor, "model_input",
                                    self.trace_payload(f"{step}-model-input", {"messages": messages}))
            recorded = repository.get_event(self.task_id, f"{step}:model:tools") if edit else None
            if edit and not recorded:
                recorded = repository.get_event(self.task_id, f"{step}:model:invalid-json")
            if recorded:
                message = load_json(recorded["object_key"]) if "object_key" in recorded else recorded
            else:
                message = self.runtime.invoke(actor, "model", {
                    "messages": messages, "max_tokens": max_tokens, "tools": tools,
                })
            calls = message["tool_calls"]
            if not calls:
                payload = {"content": message["content"]}
                try:
                    result = parse_model_json(payload["content"])
                except ValueError as error:
                    repository.append_event(
                        self.task_id, f"{step}:model:invalid-json", actor, "model_error",
                        {"error": str(error), **self.trace_payload(f"{step}-model-invalid-json", message)},
                    )
                    if json_retries >= JSON_RETRY_LIMIT:
                        raise ToolError(
                            "invalid_result", f"JSON 格式无效，重试 {JSON_RETRY_LIMIT} 次后仍未修正。{error}",
                        ) from None
                    json_retries += 1
                    content = payload["content"]
                    messages.extend([
                        {"role": "assistant", "content": content if isinstance(content, str) else ""},
                        {"role": "user", "content": (
                            f"上一条输出有格式错误：{error} "
                            "请按原要求重新返回一个完整的 JSON 对象，不要添加 Markdown 或说明。"
                        )},
                    ])
                    continue
                if edited:
                    entry = task_path(self.runtime.directory, "index.html")
                    payload["edit_object_key"] = save_artifact(
                        self.task_id, f"{run}-index.html", entry.read_bytes(), "text/html; charset=utf-8",
                    )
                return payload, result
            repository.append_event(self.task_id, f"{step}:model:tools", actor, "model_output",
                                    self.trace_payload(f"{step}-model-tools", message))
            messages.append({"role": "assistant", "content": message["content"], "tool_calls": calls})
            for number, call in enumerate(calls):
                function = call.get("function", {})
                name = function.get("name")
                key = f"{step}:requested-tool:{number}"
                try:
                    if name not in allowed:
                        raise ToolError("forbidden", "当前模型无权调用此工具。")
                    try:
                        arguments = json.loads(function.get("arguments", ""))
                    except (ValueError, TypeError):
                        raise ToolError("invalid_arguments", "工具参数须为 JSON。") from None
                    trace = self.trace_payload(f"{step}-tool-{number}-input", {"arguments": arguments})
                    repository.append_event(self.task_id, key + ":input", actor, "tool_input", {"tool": name, **trace})
                    value = self.runtime.invoke(actor, name, arguments)
                    result = self.runtime.context_result(value, "文件读取结果")
                    if name == "edit_file":
                        edited = True
                except ToolError as error:
                    result = {"error": error.as_dict()}
                kind = "tool_error" if "error" in result else "tool_output"
                repository.append_event(self.task_id, key + ":output", actor, kind, result)
                consecutive_tool_failures = consecutive_tool_failures + 1 if kind == "tool_error" else 0
                if consecutive_tool_failures >= CONSECUTIVE_TOOL_FAILURE_LIMIT:
                    raise ToolError("execution_error", f"模型连续 {CONSECUTIVE_TOOL_FAILURE_LIMIT} 次工具调用失败，已中断本轮。")
                messages.append({"role": "tool", "tool_call_id": call["id"],
                                 "content": json.dumps(result, ensure_ascii=False)})

    def trace_payload(self, name: str, payload: dict) -> dict:
        if len(json.dumps(payload, ensure_ascii=False).encode()) > 32_768:
            return {"object_key": save_json(self.task_id, name, payload)}
        return payload

    def compact(self, actor: str) -> dict:
        memory = get_memory(self.conversation, actor)
        threshold = max(1, int(os.getenv("CREATE_SUMMARY_TOKENS", "2000")))
        if memory["pending_tokens"] >= threshold:
            through = memory["pending"][-1][0]
            try:
                compressed = self.call(actor, f"{actor}-summary-{through}", [
                    {"role": "system", "content": '压缩创作历史，保留玩法约束、偏好和决策。返回 JSON {"summary":"..."}。'},
                    {"role": "user", "content": json.dumps({
                        "previous": memory["summary"], "turns": memory["pending"],
                    }, ensure_ascii=False)},
                ], 1800)
                summary = compressed.get("summary")
                if isinstance(summary, str) and summary.strip():
                    repository.append_event(self.task_id, f"{actor}:summary:{through}", actor, "summary", {
                        "text": summary, "through": through,
                    })
                    memory = get_memory(self.conversation, actor)
            except GenerationError:
                pass
        return memory

    def invoke(
        self, actor: str, run: str, instruction: str, node_input: dict, max_tokens: int = 4000,
        *, user_content: str | list[dict] | None = None, edit: bool = False,
    ) -> dict:
        memory = self.compact(actor)
        messages = [{"role": "system", "content": instruction}]
        if memory["summary"]:
            messages.append({"role": "user", "content": "此前对话摘要：" + memory["summary"]})
        for _, turn in memory["recent"]:
            if turn["run"] != f"{self.task_id}:{run}":
                messages.extend(turn["messages"])
        content = json.dumps(node_input, ensure_ascii=False) if user_content is None else user_content
        messages.append({"role": "user", "content": content})
        return self.call(actor, run, messages, max_tokens, allow_tools=True, edit=edit)

    def record_turn(self, actor: str, run: str, node_input: dict, node_output: dict) -> None:
        repository.append_event(self.task_id, f"{run}:turn", actor, "turn", {
            "run": f"{self.task_id}:{run}", "messages": [
                {"role": "user", "content": json.dumps(node_input, ensure_ascii=False)},
                {"role": "assistant", "content": json.dumps(node_output, ensure_ascii=False)},
            ],
        })
        get_memory(self.conversation, actor)
