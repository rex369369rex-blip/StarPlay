import os
import re
from datetime import timedelta
from functools import cache

from pydantic import BaseModel

from ..core.game_storage import GAME_BUCKET, create_game_storage
from ..repositories.games import get_published_game_entry
from .exceptions import ServiceError


ENTRY_PATTERN = re.compile(r"(?:[A-Za-z0-9_][A-Za-z0-9_.-]*/)*[A-Za-z0-9_][A-Za-z0-9_.-]*\.html")
ENTRY_TTL = timedelta(minutes=5)


class GameLaunch(BaseModel):
    entry_url: str
    expires_in: int
    version: int


@cache
def get_public_signer():
    return create_game_storage(os.environ["GAME_ASSET_ORIGIN"])


def get_game_launch(slug: str) -> GameLaunch:
    entry = get_published_game_entry(slug)
    if entry is None:
        raise ServiceError(404, "游戏暂无可用入口。")
    object_key, version = entry
    if not object_key.startswith(f"{slug}/") or ENTRY_PATTERN.fullmatch(object_key) is None:
        raise ServiceError(503, "游戏入口配置无效。")
    try:
        signer = get_public_signer()
    except (KeyError, ValueError) as error:
        raise ServiceError(503, "游戏资源服务暂时不可用。") from error
    entry_url = signer.presigned_get_object(GAME_BUCKET, object_key, expires=ENTRY_TTL)
    return GameLaunch(entry_url=entry_url, expires_in=int(ENTRY_TTL.total_seconds()), version=version)
