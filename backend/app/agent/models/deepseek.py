import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ...repositories import create as repository
from ..memory.store import get_memory, load_json, save_json


class GenerationError(RuntimeError):
    """可向创作者展示的生成错误。"""


def complete(messages: list[dict], *, max_tokens: int) -> str:
    body = json.dumps({
        "model": "deepseek-flash", "thinking": {"type": "disabled"},
        "messages": messages, "response_format": {"type": "json_object"},
        "max_tokens": max_tokens,
    }, ensure_ascii=False).encode()
    request = Request("https://api.deepseek.com/chat/completions", data=body, headers={
        "Authorization": "Bearer " + os.environ["DEEPSEEK_API_KEY"].strip(), "Content-Type": "application/json",
    })
    try:
        with urlopen(request, timeout=120) as response:
            choice = json.load(response)["choices"][0]
        if choice["finish_reason"] == "length":
            raise GenerationError("模型输出超出长度限制，请尝试简化创意。")
        return choice["message"]["content"] or ""
    except HTTPError as error:
        error.close()
        raise GenerationError(f"DeepSeek 请求失败（HTTP {error.code}）。") from None
    except (URLError, TimeoutError):
        raise GenerationError("暂时无法连接 DeepSeek 或等待响应超时。") from None
    except (ValueError, KeyError, TypeError, IndexError):
        raise GenerationError("DeepSeek 返回了无法识别的内容。") from None


class CreationModel:
    def __init__(self, task_id: str, conversation: str) -> None:
        self.task_id = task_id
        self.conversation = conversation

    def call(self, actor: str, run: str, messages: list[dict], max_tokens: int) -> dict:
        result_key = f"{run}:model:output"
        existing = repository.get_event(self.task_id, result_key)
        if existing:
            response = existing["content"] if "content" in existing else load_json(existing["object_key"])["content"]
        else:
            repository.append_event(self.task_id, f"{run}:model:input", actor, "model_input",
                                    self.trace_payload(f"{run}-model-input", {"messages": messages}))
            try:
                response = complete(messages, max_tokens=max_tokens)
            except GenerationError as error:
                repository.append_event(self.task_id, f"{run}:model:error", actor, "model_error", {"error": str(error)})
                raise
            repository.append_event(self.task_id, result_key, actor, "model_output",
                                    self.trace_payload(f"{run}-model-output", {"content": response}))
        try:
            result = json.loads(response)
            if not isinstance(result, dict):
                raise ValueError
            return result
        except (ValueError, TypeError):
            raise GenerationError(f"{actor} 返回的 JSON 格式无效。") from None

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
        *, user_content: str | list[dict] | None = None,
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
        return self.call(actor, run, messages, max_tokens)

    def record_turn(self, actor: str, run: str, node_input: dict, node_output: dict) -> None:
        repository.append_event(self.task_id, f"{run}:turn", actor, "turn", {
            "run": f"{self.task_id}:{run}", "messages": [
                {"role": "user", "content": json.dumps(node_input, ensure_ascii=False)},
                {"role": "assistant", "content": json.dumps(node_output, ensure_ascii=False)},
            ],
        })
        get_memory(self.conversation, actor)
