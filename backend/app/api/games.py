from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Response

from ..schemas.games import GameCommentRequest, GameFavoriteRequest, GameLikeRequest, GameOperationRequest
from ..services import games, play
from ..utils.auth import get_current_user_id, get_optional_user_id, require_same_origin


router = APIRouter()
GameSlug = Annotated[str, Path(max_length=80, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")]
GameUser = Annotated[str, Depends(get_current_user_id)]
Viewer = Annotated[str | None, Depends(get_optional_user_id)]
GameListOffset = Annotated[int, Query(ge=0, le=2147483647)]


@router.get("/api/games", name="list_games")
def get_game_list(
    response: Response, user_id: Viewer,
    q: Annotated[str | None, Query(max_length=100)] = None,
    tag: Annotated[str | None, Query(max_length=80)] = None,
    limit: Annotated[int | None, Query(ge=1, le=100)] = None,
    offset: GameListOffset = 0,
):
    """列出公开作品，附带当前访客的点赞状态。"""
    response.headers["Cache-Control"] = "no-store"
    return games.get_game_list(user_id, q, tag, limit, offset)


@router.get("/api/me/favorites", name="list_game_favorites")
def get_game_favorites(
    response: Response, user_id: GameUser,
    limit: Annotated[int, Query(ge=1, le=100)] = 20, offset: GameListOffset = 0,
):
    response.headers["Cache-Control"] = "no-store"
    return games.get_favorites(user_id, limit, offset)


@router.get("/api/games/{slug}", name="read_game")
def get_game_detail(slug: GameSlug, response: Response, user_id: Viewer):
    """读取指定作品的公开详情。"""
    response.headers["Cache-Control"] = "no-store"
    return games.get_game_detail(slug, user_id)


@router.get("/api/games/{slug}/play", name="get_game_launch")
def get_game_launch(slug: GameSlug, response: Response) -> play.GameLaunch:
    """为已发布游戏签发一次限时入口。"""
    response.headers["Cache-Control"] = "no-store"
    return play.get_game_launch(slug)


@router.post("/api/games/{slug}/plays", dependencies=[Depends(require_same_origin)], name="record_game_play")
def record_game_play(slug: GameSlug, body: GameOperationRequest):
    """一次 Play 点击传入一个 UUID，重试时复用。"""
    return games.record_play(slug, str(body.id))


@router.put("/api/games/{slug}/favorite", dependencies=[Depends(require_same_origin)], name="set_game_favorite")
def set_game_favorite(slug: GameSlug, body: GameFavoriteRequest, user_id: GameUser):
    return games.set_favorite(slug, user_id, body.favorited)


@router.get("/api/games/{slug}/comments", name="read_comments")
def get_game_comment_list(slug: GameSlug, response: Response, before: Annotated[
    int | None, Query(ge=1, le=18446744073709551615)
] = None):
    """读取公开评论，可用 before 获取更早的评论。"""
    response.headers["Cache-Control"] = "no-store"
    return games.get_game_comment_list(slug, before)


@router.put("/api/games/{slug}/like", status_code=202, dependencies=[Depends(require_same_origin)], name="set_game_like")
def update_game_like(slug: GameSlug, body: GameLikeRequest, user_id: GameUser):
    """提交设置或取消点赞，队列不可用时即时处理。"""
    return games.submit_game_interaction(slug, user_id, str(body.id), "like", liked=body.liked)


@router.post("/api/games/{slug}/comments", status_code=202, dependencies=[Depends(require_same_origin)])
def add_game_comment(slug: GameSlug, body: GameCommentRequest, user_id: GameUser):
    """提交发表评论，队列不可用时即时处理。"""
    return games.submit_game_comment(slug, user_id, str(body.id), body.content)


@router.get("/api/game-interactions/{interaction_id}", name="read_interaction")
def get_game_interaction_status(interaction_id: UUID, response: Response, user_id: GameUser):
    """读取当前账号提交的互动状态。"""
    response.headers["Cache-Control"] = "no-store"
    return {"id": str(interaction_id), "status": games.get_game_interaction_status(user_id, str(interaction_id))}
