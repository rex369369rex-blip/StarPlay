import json
import os
import socket
from html.parser import HTMLParser

from ..models.deepseek import GenerationError


class GameMarkup(HTMLParser):
    """检查单文件约定，以及显式外链和导航元素。"""

    def __init__(self) -> None:
        super().__init__()
        self.has_html = False
        self.blocked = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        self.has_html |= tag == "html"
        if tag in {"base", "object", "embed", "iframe", "form", "link"}:
            self.blocked = True
        if tag == "meta" and (values.get("http-equiv") or "").lower() == "refresh":
            self.blocked = True
        for attr in ("src", "href", "poster", "action", "srcset"):
            value = (values.get(attr) or "").strip().lower()
            if value and not value.startswith(("#", "data:")):
                self.blocked = True


def run_browser(html: str, steps: list[dict]) -> dict:
    address = os.getenv("CREATE_BROWSER_SOCKET", "/create-browser/browser.sock")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(60)
            connection.connect(address)
            with connection.makefile("rwb") as stream:
                stream.write(json.dumps({"html": html, "steps": steps}, ensure_ascii=False).encode() + b"\n")
                stream.flush()
                result = json.loads(stream.readline(4_000_000))
    except (OSError, ValueError):
        raise GenerationError("游戏测试服务暂时不可用。") from None
    if result.get("infrastructure_error"):
        raise GenerationError("游戏测试环境启动失败。")
    return result
