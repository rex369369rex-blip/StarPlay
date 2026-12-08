import re
from html import unescape
from html.parser import HTMLParser


MAX_GAME_HTML_BYTES = 768_000
SECURITY_MESSAGE = "代码中包含违禁的安全操作，请修改代码，只能使用纯本地逻辑。"
HTML_CONTENT_TYPE = "text/html; charset=utf-8"
DANGEROUS_CODE = re.compile(
    r"""\blocalStorage\b|\bwindow\s*(?:\.\s*(?:top|parent)\b|\[\s*['"](?:top|parent)['"]\s*\])"""
    r"""|\bdocument\s*(?:\.\s*cookie\b|\[\s*['"]cookie['"]\s*\])|https?://""",
    re.IGNORECASE,
)


class UnsafeGameHTML(ValueError):
    def __init__(self) -> None:
        super().__init__(SECURITY_MESSAGE)


class GameMarkup(HTMLParser):
    """检查单文件约定，以及显式外链和导航元素。"""

    def __init__(self) -> None:
        super().__init__()
        self.has_html = False
        self.blocked = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.has_html |= tag == "html"
        if tag in {"base", "object", "embed", "iframe", "form", "link"}:
            self.blocked = True
        for attr, value in attrs:
            value = (value or "").strip().lower()
            if tag == "meta" and attr == "http-equiv" and value == "refresh":
                self.blocked = True
            if attr in {"src", "href", "poster", "action", "srcset", "xlink:href"}:
                if value and not value.startswith(("#", "data:")):
                    self.blocked = True


def validate_game_html(content: bytes) -> None:
    """检查即将写入、执行或上传的同一份 UTF-8 游戏源码。"""
    if not content or len(content) > MAX_GAME_HTML_BYTES:
        raise UnsafeGameHTML()
    try:
        html = content.decode("utf-8")
        if DANGEROUS_CODE.search(unescape(html)):
            raise UnsafeGameHTML()
        markup = GameMarkup()
        markup.feed(html)
        markup.close()
    except (UnicodeError, AssertionError) as error:
        raise UnsafeGameHTML() from error
    if not markup.has_html or markup.blocked:
        raise UnsafeGameHTML()
