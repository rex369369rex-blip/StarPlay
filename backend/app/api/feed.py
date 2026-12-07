from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Query, Response

from ..services import feed
from ..services.exceptions import ServiceError
from .games import GameListOffset, Viewer


router = APIRouter()


@router.get("/api/feed/hot", name="list_hot_games")
def get_hot_feed(
    response: Response, user_id: Viewer, background_tasks: BackgroundTasks,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    as_of: Annotated[str | None, Query(pattern=r"^[0-9]{1,12}-[0-9a-f]{32}$")] = None,
    offset: GameListOffset = 0,
    before_score: Annotated[int | None, Query(ge=0, le=18446744073709551615)] = None,
    before_slug: Annotated[str | None, Query(max_length=80, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")] = None,
):
    """读取滚动热榜，或用累计热度游标继续读取降级榜单。"""
    before = None
    if before_score is not None and before_slug is not None:
        before = (before_score, before_slug)
    elif before_score is not None or before_slug is not None:
        raise ServiceError(422, "请同时提供累计榜单的两个游标字段。")
    if (offset and as_of is None) or (as_of is not None and before is not None):
        raise ServiceError(422, "无效的热榜分页参数。")

    response.headers["Cache-Control"] = "no-store"
    return feed.get_hot_feed(user_id, limit, as_of, offset, before, background_tasks)
