from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, Field


class GameOperationRequest(BaseModel):
    id: UUID


class GameLikeRequest(GameOperationRequest):
    liked: bool


class GameCommentRequest(GameOperationRequest):
    content: Annotated[str, Field(min_length=1, max_length=500)]


class GameFavoriteRequest(BaseModel):
    favorited: bool
