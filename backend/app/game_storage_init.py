import json
import os
from mimetypes import guess_type
from pathlib import Path

from minio.error import S3Error

from .core.game_storage import GAME_BUCKET, PREVIEW_BUCKET, create_game_storage


SAMPLE_GAMES = ("starport-courier", "library-night-watch", "apex-coast")
PUBLIC_EXTENSIONS = (
    "js", "mjs", "css", "png", "jpg", "jpeg", "webp", "gif", "avif", "ico",
    "mp3", "ogg", "wav", "mp4", "webm", "woff", "woff2", "json", "wasm",
)


def main() -> None:
    storage = create_game_storage(os.environ["MINIO_INTERNAL_ORIGIN"])
    if not storage.bucket_exists(GAME_BUCKET):
        storage.make_bucket(GAME_BUCKET)
    if not storage.bucket_exists(PREVIEW_BUCKET):
        storage.make_bucket(PREVIEW_BUCKET)

    # Only put published artifacts in this bucket. HTML always requires a signature.
    storage.set_bucket_policy(GAME_BUCKET, json.dumps({
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow",
            "Principal": {"AWS": ["*"]},
            "Action": ["s3:GetObject"],
            "Resource": [f"arn:aws:s3:::{GAME_BUCKET}/*.{extension}" for extension in PUBLIC_EXTENSIONS],
        }],
    }))

    samples = Path("/sample-games")
    for slug in SAMPLE_GAMES:
        directory = samples / slug
        if not (directory / "index.html").is_file():
            raise FileNotFoundError(directory / "index.html")
        for file in directory.rglob("*"):
            if not file.is_file():
                continue
            key = file.relative_to(samples).as_posix()
            try:
                storage.stat_object(GAME_BUCKET, key)
            except S3Error as error:
                if error.code != "NoSuchKey":
                    raise
                storage.fput_object(
                    GAME_BUCKET, key, str(file),
                    content_type=guess_type(file.name)[0] or "application/octet-stream",
                )


if __name__ == "__main__":
    main()
