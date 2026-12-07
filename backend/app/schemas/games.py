from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, Field


class GameLikeRequest(BaseModel):
    id: UUID
    liked: bool


class GameCommentRequest(BaseModel):
    id: UUID
    content: Annotated[str, Field(min_length=1, max_length=500)]
