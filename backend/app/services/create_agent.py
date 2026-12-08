import json
from collections.abc import Callable
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from pydantic import ValidationError

from ..schemas.create import SavePreviewRequest, WriteGameRequest


PROMPT = """你是游戏生成 Agent。根据用户创意制作一款原创、可立即操作的网页小游戏。
只制作一个完整的 index.html，内联 JavaScript 和 CSS，无外部依赖，包含玩法说明、目标和重新开始方式。
先用 write 写入完整 HTML，再用 read 读回，自检操作、胜负逻辑和重开是否正确。
如需修正，重新 write 后再次 read。确认完成后调用 publish 保存预览，并提供标题与简介。
工具每轮调用一次，不要在聊天正文输出游戏代码。"""

TOOLS = [
    {"type": "function", "function": {
        "name": "write", "description": "用完整 HTML 覆盖本任务的 index.html",
        "parameters": WriteGameRequest.model_json_schema(),
    }},
    {"type": "function", "function": {
        "name": "read", "description": "读取本任务的 index.html，供自检",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    }},
    {"type": "function", "function": {
        "name": "publish", "description": "将已自检的 HTML 保存为待用户确认的预览",
        "parameters": SavePreviewRequest.model_json_schema(),
    }},
]


class GenerationError(RuntimeError):
    """可以通过任务接口返回给创作者的生成错误。"""


def request_message(api_key: str, messages: list[dict]) -> dict:
    """通过 DeepSeek Chat Completions 获取下一轮工具调用。"""
    body = json.dumps({
        "model": "deepseek-flash",
        "thinking": {"type": "enabled"},
        "messages": messages,
        "tools": TOOLS,
        "max_tokens": 16_384,
    }).encode("utf-8")
    request = Request(
        "https://api.deepseek.com/chat/completions", data=body,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=120) as response:
            choice = json.load(response)["choices"][0]
        if choice["finish_reason"] == "length":
            raise GenerationError("模型输出超出长度限制，请尝试简化创意。")
        return choice["message"]
    except HTTPError as error:
        status = error.code
        error.close()
        raise GenerationError(f"DeepSeek 请求失败（HTTP {status}）。") from None
    except (URLError, TimeoutError):
        raise GenerationError("暂时无法连接 DeepSeek 或等待模型响应超时。") from None
    except (ValueError, KeyError, IndexError, TypeError):
        raise GenerationError("DeepSeek 返回了无法识别的内容。") from None


def generate_game(
    api_key: str, idea: str, entry: Path, save_preview: Callable[[SavePreviewRequest], None],
) -> None:
    """每个任务使用自己的消息历史，且只允许工具操作指定的入口文件。"""
    messages = [{"role": "system", "content": PROMPT}, {"role": "user", "content": idea}]
    checked = False
    for _ in range(8):
        read_back = False
        message = request_message(api_key, messages)
        calls = message.get("tool_calls") or []
        if not calls:
            messages.extend([message, {"role": "user", "content": "请继续用工具完成生成并保存预览。"}])
            continue
        messages.append(message)
        for call in calls:
            name = call["function"]["name"]
            try:
                arguments = json.loads(call["function"]["arguments"])
                if name == "write":
                    html = WriteGameRequest.model_validate(arguments).html
                    entry.write_text(html, encoding="utf-8")
                    checked = False
                    read_back = False
                    result = "已写入 index.html，请调用 read 自检。"
                elif name == "read" and arguments == {} and entry.is_file():
                    result = entry.read_text(encoding="utf-8")
                    read_back = bool(result.strip())
                elif name == "publish" and checked:
                    save_preview(SavePreviewRequest.model_validate(arguments))
                    return
                else:
                    result = "请先 write 写入文件，再用 read 自检，最后调用 publish。"
            except (ValidationError, json.JSONDecodeError):
                result = "工具参数无效，请按工具定义重新调用。"
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
        checked = checked or read_back
    raise GenerationError("Agent 未在规定轮次内完成写入、自检和保存预览。")
