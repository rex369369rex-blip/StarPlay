import json
import os
import socket

from .runtime import REMOTE_TIMEOUT, ToolError


def run_browser(html: str, steps: list[dict]) -> dict:
    address = os.getenv("CREATE_BROWSER_SOCKET", "/create-browser/browser.sock")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(REMOTE_TIMEOUT)
            connection.connect(address)
            with connection.makefile("rwb") as stream:
                stream.write(json.dumps({"html": html, "steps": steps}, ensure_ascii=False).encode() + b"\n")
                stream.flush()
                result = json.loads(stream.readline(4_000_000))
    except TimeoutError:
        raise ToolError("timeout", "浏览器测试超过 180 秒，已中断。") from None
    except (OSError, ValueError):
        raise ToolError("unavailable", "游戏测试服务暂时不可用。") from None
    if result.get("timeout"):
        raise ToolError("timeout", "浏览器测试超过 180 秒，已中断。")
    if result.get("infrastructure_error"):
        raise ToolError("unavailable", "游戏测试环境启动失败。")
    return result
