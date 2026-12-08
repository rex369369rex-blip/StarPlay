import logging
import os
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from uuid import uuid4

from minio.commonconfig import CopySource

from ..agent.models.deepseek import GenerationError
from ..agent.tools.attachments import persist_attachments, validate_attachments
from ..agent.workflow.graph import execute_graph
from ..core.game_storage import GAME_BUCKET, PREVIEW_BUCKET, get_internal_storage
from ..models.games import Game
from ..repositories import create as repository
from ..schemas.create import (
    CreateTaskRequest, CreateTaskStatusResponse, DraftGameResponse, PublishGameRequest,
    PublishGameResponse, SavePreviewRequest,
)
from .exceptions import ServiceError
from .play import ENTRY_TTL, get_public_signer


logger = logging.getLogger(__name__)
MAX_COVER_BYTES = 900 * 1024


def prepare_task(user_id: str, submission: CreateTaskRequest) -> tuple[str, str, TemporaryDirectory]:
    """建库后创建独立目录，再由调用方安排后台执行。"""
    if not os.getenv("DEEPSEEK_API_KEY", "").strip():
        raise ServiceError(503, "游戏生成服务尚未配置 DeepSeek 密钥。")
    task_id = str(uuid4())
    conversation_id = str(submission.conversation_id) if submission.conversation_id else None
    attachments = validate_attachments(submission.attachments)

    def save_attachments() -> list[dict]:
        try:
            return persist_attachments(task_id, attachments)
        except Exception as error:
            raise ServiceError(503, "暂时无法保存创作附件，请重试。") from error

    try:
        conversation_id = repository.create_task(task_id, user_id, submission.idea, conversation_id, save_attachments)
    except LookupError:
        raise ServiceError(404, "创作会话不存在。") from None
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
    slug = f"created-{task_id}"
    object_key = f"{slug}/index.html"
    try:
        get_internal_storage().fput_object(
            PREVIEW_BUCKET, object_key, str(entry), content_type="text/html; charset=utf-8",
        )
    except Exception as error:
        raise GenerationError("无法上传游戏预览到 MinIO。") from error
    repository.save_preview(task_id, Game(
        slug=slug, title=metadata.title, description=metadata.description,
        author="独立创作者", cover_url="/discover-landscape.webp", tags=[],
        status="draft", entry_object_key=object_key, play_count=0, popularity=0,
    ), attempt=attempt)


def run_task(task_id: str, conversation_id: str, idea: str, directory: TemporaryDirectory, resume: bool = False) -> None:
    """运行 Agent，并在后台处理结束时清理临时目录。"""
    with directory as path:
        try:
            if not resume and not repository.start_task(task_id):
                return
            execute_graph(task_id, conversation_id, idea, Path(path), save_preview)
        except GenerationError as error:
            logger.warning("Game generation %s failed: %s", task_id, error)
            repository.fail_task(task_id, str(error))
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


def get_task_status(task_id: str, user_id: str) -> CreateTaskStatusResponse:
    task, game = get_task_record(task_id, user_id)
    response = CreateTaskStatusResponse(
        task_id=task_id, conversation_id=task.conversation_id or task_id,
        status=task.status, game_slug=task.game_slug, error=task.error,
    )
    if task.status == "preview_ready" and game and game.entry_object_key:
        try:
            response.preview_url = get_public_signer().presigned_get_object(
                PREVIEW_BUCKET, game.entry_object_key, expires=ENTRY_TTL,
            )
        except Exception as error:
            raise ServiceError(503, "暂时无法签发游戏预览地址。") from error
        response.expires_in = int(ENTRY_TTL.total_seconds())
        response.draft = DraftGameResponse(
            title=game.title, description=game.description, cover_url=game.cover_url, tags=game.tags,
        )
    return response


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


def prepare_publication(game: Game, metadata: PublishGameRequest | None, cover: bytes | None) -> None:
    """准备公开产物和展示字段，由仓储随发布状态一并提交。"""
    cover_key = cover_url = media_type = None
    if cover is not None:
        extension, media_type = get_cover_format(cover)
        cover_key = f"{game.slug}/cover-{sha256(cover).hexdigest()}.{extension}"
        origin = os.getenv("GAME_ASSET_ORIGIN", "").rstrip("/")
        cover_url = f"{origin}/{GAME_BUCKET}/{cover_key}"
        if not origin or len(cover_url) > 255:
            raise ServiceError(503, "游戏封面地址配置无效。")

    try:
        storage = get_internal_storage()
        object_key = game.entry_object_key
        storage.copy_object(GAME_BUCKET, object_key, CopySource(PREVIEW_BUCKET, object_key))
        if cover_key is not None and cover is not None and media_type is not None:
            storage.put_object(GAME_BUCKET, cover_key, BytesIO(cover), len(cover), content_type=media_type)
    except Exception as error:
        raise ServiceError(503, "暂时无法发布游戏产物，请重试。") from error

    if metadata is not None:
        game.title = metadata.title
        game.description = metadata.description
        game.tags = metadata.tags
    if cover_url is not None:
        game.cover_url = cover_url


def publish_game(
    task_id: str, user_id: str, metadata: PublishGameRequest | None = None, cover: bytes | None = None,
) -> PublishGameResponse:
    found, slug = repository.publish_preview(task_id, user_id, lambda game: prepare_publication(game, metadata, cover))
    if not found:
        raise ServiceError(404, "生成任务不存在。")
    if slug is None:
        raise ServiceError(409, "任务当前不可发布。")
    return PublishGameResponse(game_slug=slug)
