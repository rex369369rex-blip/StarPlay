import base64
import binascii
from pathlib import PurePosixPath

from ...schemas.create import CreationAttachmentRequest
from ...services.exceptions import ServiceError
from ..memory.store import load_artifact, save_artifact


MAX_IMAGE_BYTES = 200 * 1024
MAX_IMAGE_SIDE = 1024
MAX_TEXT_BYTES = 32 * 1024
TEXT_EXTENSIONS = {".txt", ".md", ".json"}


def jpeg_dimensions(image: bytes) -> tuple[int, int]:
    """读取 JPEG SOF 中的尺寸。压缩画质由浏览器设置。"""
    if not image.startswith(b"\xff\xd8") or not image.endswith(b"\xff\xd9"):
        raise ValueError("Invalid JPEG")

    offset = 2
    while offset + 4 <= len(image):
        if image[offset] != 0xFF:
            break
        offset += 1
        while offset < len(image) and image[offset] == 0xFF:
            offset += 1
        if offset + 3 > len(image) or image[offset] in (0xDA, 0xD9):
            break
        marker = image[offset]
        length = int.from_bytes(image[offset + 1:offset + 3], "big")
        if length < 2 or offset + 1 + length > len(image):
            break
        if marker in (0xC0, 0xC1, 0xC2) and length >= 8:
            height = int.from_bytes(image[offset + 4:offset + 6], "big")
            width = int.from_bytes(image[offset + 6:offset + 8], "big")
            return width, height
        offset += 1 + length
    raise ValueError("Missing JPEG dimensions")


def validate_attachments(items: list[CreationAttachmentRequest]) -> list[tuple[dict, bytes | None]]:
    validated = []
    for item in items:
        entry = {"name": item.name, "kind": item.kind}
        if item.kind == "text":
            if PurePosixPath(item.name).suffix.lower() not in TEXT_EXTENSIONS:
                raise ServiceError(422, "文本附件仅支持 .txt、.md 和 .json。")
            try:
                size = len(item.content.encode("utf-8"))
            except UnicodeError:
                raise ServiceError(422, "文本附件须使用 UTF-8 编码。") from None
            if size > MAX_TEXT_BYTES:
                raise ServiceError(413, "每份文本附件最多 32 KiB。")
            validated.append(({**entry, "text": item.content}, None))
            continue
        try:
            image = base64.b64decode(item.content, validate=True)
            width, height = jpeg_dimensions(image)
        except (ValueError, binascii.Error):
            raise ServiceError(422, "图片附件须为有效的 Base64 JPEG。") from None
        if len(image) > MAX_IMAGE_BYTES:
            raise ServiceError(413, "每张压缩图片最多 200 KiB。")
        if not (0 < max(width, height) <= MAX_IMAGE_SIDE and min(width, height) > 0):
            raise ServiceError(422, "压缩图片的边长须在 1–1024px 内。")
        validated.append(({**entry, "width": width, "height": height}, image))
    return validated


def persist_attachments(task_id: str, validated: list[tuple[dict, bytes | None]]) -> list[dict]:
    entries = []
    for index, (entry, image) in enumerate(validated):
        if image is not None:
            entry = {**entry, "object_key": save_artifact(task_id, f"input-{index}.jpg", image, "image/jpeg")}
        entries.append(entry)
    return entries


def planner_user_content(idea: str, attachments: list[dict]) -> str | list[dict]:
    """文本逐份拼入创意，图片按 DeepSeek 的用户消息格式传输。"""
    chunks = [idea]
    images = []
    for index, item in enumerate(attachments, start=1):
        name = " ".join(item["name"].split())
        if item["kind"] == "text":
            chunks.append(f"附件 {index}（{name}）开始\n{item['text']}\n附件 {index} 结束")
        else:
            encoded = base64.b64encode(load_artifact(item["object_key"])).decode("ascii")
            chunks.append(f"图片参考 {len(images) + 1}（{name}）")
            images.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + encoded}})
    text = "\n\n".join(chunks)
    return [{"type": "text", "text": text}, *images] if images else text
