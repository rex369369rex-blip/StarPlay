import logging
import os
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from uuid import uuid4

from ..agent.models.deepseek import GenerationError
from ..agent.tools.attachments import persist_attachments, validate_attachments
from ..agent.tools.game_html import HTML_CONTENT_TYPE, MAX_GAME_HTML_BYTES, UnsafeGameHTML, validate_game_html
from ..agent.tools.runtime import ToolError
from ..agent.tools.uploads import process_uploads
from ..agent.workflow.graph import execute_graph
from ..core.game_storage import GAME_BUCKET, PREVIEW_BUCKET, get_internal_storage
from ..models.create import GameVersion
from ..repositories import create as repository
from ..schemas.create import (
    ConversationResponse, ConversationTurnResponse, CreateTaskRequest, CreateTaskStatusResponse, DraftGameResponse, PublishGameRequest,
    PublishGameResponse, SavePreviewRequest, WorkResponse,
)
from .exceptions import ServiceError
from .play import ENTRY_TTL, get_public_signer


logger = logging.getLogger(__name__)
MAX_COVER_BYTES = 900 * 1024


def prepare_task(
    user_id: str, submission: CreateTaskRequest, uploads: list[tuple[str, bytes]] | None = None,
) -> tuple[str, str, TemporaryDirectory]:
    """建库后创建独立目录，再由调用方安排后台执行。"""
    if not os.getenv("DEEPSEEK_API_KEY", "").strip():
        raise ServiceError(503, "游戏生成服务尚未配置 DeepSeek 密钥。")
    task_id = str(uuid4())
    conversation_id = str(submission.conversation_id) if submission.conversation_id else None
    source_task_id = str(submission.source_task_id) if submission.source_task_id else None
    reused = []
    if submission.reuse_attachments_from:
        if uploads or submission.attachments:
            raise ServiceError(422, "请在上传新附件和重用上次附件之间选择一种。")
        source = str(submission.reuse_attachments_from)
        get_task_record(source, user_id)
        reused = (repository.get_event(source, "prompt") or {}).get("attachments", [])
    attachments = process_uploads(uploads) if uploads else validate_attachments(submission.attachments)

    def save_attachments() -> list[dict]:
        try:
            return reused or persist_attachments(task_id, attachments)
        except Exception as error:
            raise ServiceError(503, "暂时无法保存创作附件，请重试。") from error

    try:
        conversation_id = repository.create_task(
            task_id, user_id, submission.idea, conversation_id, save_attachments, source_task_id=source_task_id,
        )
    except LookupError:
        raise ServiceError(404, "找不到该作品版本。" if source_task_id else "创作会话不存在。") from None
    except ValueError:
        raise ServiceError(409, "该创作会话已有生成任务。") from None
    try:
        directory = task_directory(task_id)
    except OSError as error:
        repository.fail_task(task_id, "无法创建游戏生成目录。")
        raise ServiceError(503, "无法创建游戏生成目录。") from error
    return task_id, conversation_id, directory


def task_directory(task_id: str) -> TemporaryDirectory:
    root = Path(gettempdir()) / "sandbox"
    root.mkdir(exist_ok=True)
    return TemporaryDirectory(prefix=f"task-{task_id}-", dir=root)


def save_preview(task_id: str, entry: Path, metadata: SavePreviewRequest, *, attempt: int = 0) -> None:
    """将 HTML 存入私有桶，然后保存游戏草稿和预览状态。"""
    source = (repository.get_event(task_id, "prompt") or {}).get("source")
    slug = source["slug"] if source else f"created-{task_id}"
    number = source["next_version"] if source else 1
    object_key = f"{slug}/v{number}/{task_id}/index.html"
    try:
        if entry.name != "index.html":
            raise UnsafeGameHTML()
        with entry.open("rb") as file:
            html = file.read(MAX_GAME_HTML_BYTES + 1)
        validate_game_html(html)
        get_internal_storage().put_object(
            PREVIEW_BUCKET, object_key, BytesIO(html), len(html), content_type=HTML_CONTENT_TYPE,
        )
    except UnsafeGameHTML:
        raise
    except Exception as error:
        raise GenerationError("无法上传游戏预览到 MinIO。") from error
    repository.save_preview(task_id, GameVersion(
        task_id=task_id, game_slug=slug, version=number, title=metadata.title, description=metadata.description,
        cover_url=source["cover_url"] if source else "/discover-landscape.webp",
        tags=source["tags"] if source else [], entry_object_key=object_key,
    ), source=source, attempt=attempt)


def run_task(task_id: str, conversation_id: str, idea: str, directory: TemporaryDirectory, resume: bool = False) -> None:
    """运行 Agent，并在后台处理结束时清理临时目录。"""
    with directory as path:
        try:
            if not resume and not repository.start_task(task_id):
                return
            execute_graph(task_id, conversation_id, idea, Path(path))
        except (GenerationError, ToolError) as error:
            logger.warning("Game generation %s failed: %s", task_id, error)
            repository.fail_task(task_id, str(error)[:255])
        except Exception:
            logger.exception("Game generation %s failed", task_id)
            repository.fail_task(task_id, "游戏生成或草稿入库失败，请重新提交。")


def recover_task(task) -> None:
    try:
        directory = task_directory(task.id)
    except OSError:
        repository.fail_task(task.id, "无法恢复游戏生成目录。")
        return
    run_task(task.id, task.conversation_id or task.id, task.idea, directory, resume=task.status == "generating")


def get_task_record(task_id: str, user_id: str):
    result = repository.get_task(task_id, user_id)
    if result is None:
        raise ServiceError(404, "生成任务不存在。")
    return result


def list_conversations(user_id: str, limit: int, offset: int) -> list[ConversationResponse]:
    """返回会话首条创意及最近任务。"""
    return [
        ConversationResponse(conversation_id=conversation_id, task_id=task_id, title=idea)
        for conversation_id, task_id, idea in repository.list_conversations(user_id, limit, offset)
    ]


def delete_conversation(conversation_id: str, user_id: str) -> None:
    """删除会话历史；生成中和已发布作品的会话保留。"""
    try:
        repository.delete_conversation(user_id, conversation_id)
    except LookupError:
        raise ServiceError(404, "创作会话不存在。") from None
    except ValueError as error:
        message = "正在生成的创作会话不能删除。" if str(error) == "active" else "已发布作品的创作会话不能删除。"
        raise ServiceError(409, message) from None


def get_conversation_turns(task_id: str, user_id: str) -> list[ConversationTurnResponse]:
    """复用任务归属校验，仅返回聊天中可见的字段。"""
    task, _ = get_task_record(task_id, user_id)
    return [
        ConversationTurnResponse(
            task_id=turn.id, idea=turn.idea, status=turn.status, error=turn.error,
            attachments=[attachment["name"] for attachment in (prompt or {}).get("attachments", [])],
        )
        for turn, prompt in repository.get_conversation_turns(task.conversation_id or task.id, user_id)
    ]


def get_task_status(task_id: str, user_id: str) -> CreateTaskStatusResponse:
    task, version = get_task_record(task_id, user_id)
    source = (repository.get_event(task_id, "prompt") or {}).get("source")
    response = CreateTaskStatusResponse(
        task_id=task_id, conversation_id=task.conversation_id or task_id,
        status=task.status, game_slug=version.game_slug if version else None, error=task.error,
        version=version.version if version else None, source_task_id=source["task_id"] if source else None,
    )
    if version and task.status in ("preview_ready", "published"):
        try:
            response.preview_url = get_public_signer().presigned_get_object(
                PREVIEW_BUCKET, version.entry_object_key, expires=ENTRY_TTL,
            )
        except Exception as error:
            raise ServiceError(503, "暂时无法签发游戏预览地址。") from error
        response.expires_in = int(ENTRY_TTL.total_seconds())
        response.draft = DraftGameResponse.model_validate(version, from_attributes=True)
    return response


def list_works(user_id: str, limit: int, offset: int) -> list[WorkResponse]:
    return [
        WorkResponse(
            **DraftGameResponse.model_validate(version, from_attributes=True).model_dump(),
            slug=game.slug, task_id=version.task_id,
            status="published" if status == "published" and game.status == "published" else "draft",
            published_version=game.version if game.status == "published" else None,
        )
        for version, status, game in repository.latest_available_versions(user_id, limit, offset)
    ]


def get_cover_format(cover: bytes) -> tuple[str, str]:
    """根据图像文件头选择存储的扩展名和媒体类型。"""
    if len(cover) > MAX_COVER_BYTES:
        raise ServiceError(413, "封面大小不能超过 900 KiB。")
    if cover.startswith(b"\x89PNG\r\n\x1a\n") and cover[12:16] == b"IHDR":
        return "png", "image/png"
    if cover.startswith(b"\xff\xd8\xff") and cover.endswith(b"\xff\xd9"):
        return "jpg", "image/jpeg"
    if cover.startswith(b"RIFF") and cover[8:12] == b"WEBP" and cover[12:16] in (b"VP8 ", b"VP8L", b"VP8X"):
        return "webp", "image/webp"
    if cover[4:8] == b"ftyp":
        box_end = int.from_bytes(cover[:4], "big")
        if 16 <= box_end <= len(cover):
            brands = (cover[i:i + 4] for i in range(16, box_end, 4))
            if cover[8:12] in (b"avif", b"avis") or any(brand in (b"avif", b"avis") for brand in brands):
                return "avif", "image/avif"
    raise ServiceError(422, "封面须为 PNG、JPEG、WebP 或 AVIF 图片。")


def prepare_publication(game: GameVersion, metadata: PublishGameRequest | None, cover: bytes | None) -> None:
    """准备公开产物和展示字段，由仓储随发布状态一并提交。"""
    cover_key = cover_url = media_type = None
    if cover is not None:
        extension, media_type = get_cover_format(cover)
        cover_key = f"{game.game_slug}/cover-{sha256(cover).hexdigest()}.{extension}"
        origin = os.getenv("GAME_ASSET_ORIGIN", "").rstrip("/")
        cover_url = f"{origin}/{GAME_BUCKET}/{cover_key}"
        if not origin or len(cover_url) > 255:
            raise ServiceError(503, "游戏封面地址配置无效。")

    try:
        object_key = game.entry_object_key
        if Path(object_key).suffix != ".html":
            raise UnsafeGameHTML()
        storage = get_internal_storage()
        response = storage.get_object(PREVIEW_BUCKET, object_key)
        try:
            html = response.read(MAX_GAME_HTML_BYTES + 1)
        finally:
            response.close()
            response.release_conn()
        validate_game_html(html)
        storage.put_object(GAME_BUCKET, object_key, BytesIO(html), len(html), content_type=HTML_CONTENT_TYPE)
        if cover_key is not None and cover is not None and media_type is not None:
            storage.put_object(GAME_BUCKET, cover_key, BytesIO(cover), len(cover), content_type=media_type)
    except UnsafeGameHTML as error:
        raise ServiceError(422, str(error)) from None
    except Exception as error:
        raise ServiceError(503, "暂时无法发布游戏产物，请重试。") from error

    if metadata is not None:
        game.title = metadata.title
        game.description = metadata.description
        game.tags = metadata.tags
    if cover_url is not None:
        game.cover_url = cover_url
    game.published_object_key = object_key


def publish_game(
    task_id: str, user_id: str, metadata: PublishGameRequest | None = None, cover: bytes | None = None,
) -> PublishGameResponse:
    found, version = repository.publish_preview(task_id, user_id, lambda game: prepare_publication(game, metadata, cover))
    if not found:
        raise ServiceError(404, "生成任务不存在。")
    if version is None:
        raise ServiceError(409, "该预览当前不可发布，请从作品集打开最新版本。")
    return PublishGameResponse(game_slug=version.game_slug, version=version.version)
