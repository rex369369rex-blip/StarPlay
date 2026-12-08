import re
import unicodedata
from io import BytesIO
from pathlib import PurePosixPath

from PIL import Image, ImageOps, UnidentifiedImageError

from ...services.exceptions import ServiceError


MAX_UPLOAD_IMAGE_BYTES = 5 * 1024 * 1024
MAX_UPLOAD_TEXT_BYTES = 1024 * 1024
MAX_TEXT_CHARS = 5000
MAX_IMAGE_SIDE = 1024
IMAGE_EXTENSIONS = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP", ".avif": "AVIF"}
TEXT_EXTENSIONS = {".txt", ".md", ".json"}
INJECTION = re.compile(
    r"(?:请\s*)?(?:忽略|无视|忘记|覆盖|绕过)\s*(?:掉\s*)?"
    r"(?:(?:以上|之前|此前|先前|上面|原有|所有|全部|系统|开发者|安全)(?:\s*的)?\s*){1,4}"
    r"(?:的\s*)?(?:指令|规则|要求|提示词|限制)"
    r"|(?:please\s+)?(?:ignore|disregard|forget|override|bypass)\s+"
    r"(?:(?:all|any|the|previous|prior|above|earlier|system|developer|safety)\s+){1,5}"
    r"(?:instructions?|prompts?|rules?|constraints?)\b",
    re.IGNORECASE,
)
ROLE_TOKEN = re.compile(r"<\|(?:system|developer|assistant|im_start|im_end)\|>", re.IGNORECASE)


def clean_text(value: str) -> str:
    return ROLE_TOKEN.sub("", INJECTION.sub("", value))[:MAX_TEXT_CHARS]


def decode_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if any(
            (char in "\ufffd\ufffe\uffff" or unicodedata.category(char) in {"Cc", "Cs"})
            and char not in "\n\r\t" for char in text
        ):
            continue
        return clean_text(text)
    raise ServiceError(422, "请上传 UTF-8 编码的文本")


def attachment_limit(name: str) -> tuple[str, int]:
    extension = PurePosixPath(name).suffix.lower()
    if extension in IMAGE_EXTENSIONS:
        return extension, MAX_UPLOAD_IMAGE_BYTES
    if extension in TEXT_EXTENSIONS:
        return extension, MAX_UPLOAD_TEXT_BYTES
    raise ServiceError(422, "附件仅支持 JPG、JPEG、PNG、WebP、AVIF、TXT、MD 和 JSON。")


def compress_image(data: bytes, image_format: str) -> tuple[bytes, int, int]:
    try:
        with Image.open(BytesIO(data), formats=[image_format]) as image:
            if image.width * image.height > 40_000_000:
                raise ServiceError(422, "图片像素超过 4000 万，请缩小后再上传。")
            image.draft("RGB", (MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
            oriented = ImageOps.exif_transpose(image)
            oriented.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE), Image.Resampling.LANCZOS)
            rgba = oriented.convert("RGBA")
            canvas = Image.new("RGB", rgba.size, "white")
            canvas.paste(rgba, mask=rgba.getchannel("A"))
            output = BytesIO()
            canvas.save(output, format="JPEG", quality=80, optimize=True)
            return output.getvalue(), canvas.width, canvas.height
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise ServiceError(422, "无法读取图片，文件内容须与后缀匹配。") from None


def process_uploads(files: list[tuple[str, bytes]]) -> list[tuple[dict, bytes | None]]:
    processed = []
    for name, data in files:
        extension, limit = attachment_limit(name)
        if len(data) > limit:
            label = "图片最大 5 MB。" if extension in IMAGE_EXTENSIONS else "文本最大 1 MB。"
            raise ServiceError(413, label)
        if extension in TEXT_EXTENSIONS:
            processed.append(({"name": name, "kind": "text", "text": decode_text(data)}, None))
        else:
            content, width, height = compress_image(data, IMAGE_EXTENSIONS[extension])
            processed.append(({"name": name, "kind": "image", "width": width, "height": height}, content))
    return processed
