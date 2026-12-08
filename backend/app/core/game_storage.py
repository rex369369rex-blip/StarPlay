import os
from functools import cache
from urllib.parse import urlsplit

from minio import Minio


GAME_BUCKET = "games"
PREVIEW_BUCKET = "game-previews"


@cache
def get_internal_storage() -> Minio:
    return create_game_storage(os.environ["MINIO_INTERNAL_ORIGIN"])


def create_game_storage(origin: str) -> Minio:
    url = urlsplit(origin)
    if (
        url.scheme not in ("http", "https") or not url.hostname or url.username is not None
        or url.path not in ("", "/") or url.query or url.fragment
    ):
        raise ValueError("MinIO origin must contain only a scheme, host and optional port")
    return Minio(
        url.netloc,
        access_key=os.environ["MINIO_ROOT_USER"],
        secret_key=os.environ["MINIO_ROOT_PASSWORD"],
        secure=url.scheme == "https",
        region=os.getenv("MINIO_REGION", "us-east-1"),
    )
