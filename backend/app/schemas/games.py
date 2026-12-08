from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class GameMetadata(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    slug: str
    title: str
    author: str
    description: str
    cover_url: str
    tags: list[str]
    published_at: datetime | None
    play_count: int
    like_count: int
    version: int = 1

    @field_validator("published_at")
    @classmethod
    def use_utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


class GameOperationRequest(BaseModel):
    id: UUID


class GameLikeRequest(GameOperationRequest):
    liked: bool


class GameCommentRequest(GameOperationRequest):
    content: Annotated[str, Field(min_length=1, max_length=500)]


class GameFavoriteRequest(BaseModel):
    favorited: bool
