import json
import sys
from pathlib import Path

from .game_html import UnsafeGameHTML, validate_game_html
from .runtime import ToolError, task_path


def dispatch(name: str, args: dict, directory: Path, task_id: str):
    if name == "read_file":
        text = task_path(directory, args["path"]).read_text(encoding="utf-8")
        offset, limit = args["offset"], args["limit"]
        if offset > len(text):
            raise ToolError("invalid_arguments", "读取起点超过文件长度。")
        end = min(offset + limit, len(text))
        while len(json.dumps(text[offset:end], ensure_ascii=False)) > 11_000:
            end = offset + (end - offset) // 2
        return {"content": text[offset:end], "next_offset": end if end < len(text) else None}
    if name == "write_file":
        path = task_path(directory, args["path"])
        if args["path"] != "index.html" or path.name != "index.html":
            raise UnsafeGameHTML()
        content = args["content"].encode("utf-8")
        validate_game_html(content)
        temporary = path.with_suffix(".tmp")
        temporary.write_bytes(content)
        temporary.replace(path)
        return {"path": args["path"]}
    if name == "read_artifact":
        from ..memory.store import load_artifact

        return load_artifact(args["key"]).decode("utf-8")
    if name == "playwright":
        from .browser import run_browser

        validate_game_html(args["html"].encode("utf-8"))
        return run_browser(args["html"], args["steps"])
    if name == "model":
        from ..models.deepseek import complete

        return complete(args["messages"], max_tokens=args["max_tokens"], tools=args["tools"])
    if name == "save_preview":
        from ...schemas.create import SavePreviewRequest
        from ...services.create import save_preview

        metadata = SavePreviewRequest(title=args["title"], description=args["description"])
        entry = task_path(directory, args["path"])
        for path in directory.iterdir():
            if path.suffix.lower() != ".html" and (path.is_symlink() or path.is_file()):
                path.unlink(missing_ok=True)
        save_preview(task_id, entry, metadata, attempt=args["attempt"])
        return {"ok": True}
    raise ToolError("unavailable", "该工具未注册。")


def main() -> None:
    request = json.load(sys.stdin)
    try:
        value = dispatch(request["name"], request["arguments"], Path(request["directory"]), request["task_id"])
        result = {"value": value}
    except ToolError as error:
        result = {"error": error.as_dict()}
    except UnsafeGameHTML as error:
        result = {"error": {"code": "unsafe_game_html", "message": str(error)}}
    except FileNotFoundError:
        result = {"error": {"code": "unavailable", "message": "任务文件不存在。"}}
    except PermissionError:
        result = {"error": {"code": "illegal_operation", "message": "工具没有访问该文件的权限。"}}
    except Exception:
        result = {"error": {"code": "execution_error", "message": "工具执行失败，请查看任务 trace。"}}
    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
