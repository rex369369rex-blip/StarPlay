from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, field_validator


class CreateTaskRequest(BaseModel):
    idea: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class CreateTaskResponse(BaseModel):
    task_id: UUID
    status: Literal["pending"] = "pending"


class CreateTaskStatusResponse(BaseModel):
    task_id: UUID
    status: Literal["pending", "generating", "preview_ready", "published", "failed"]
    game_slug: str | None = None
    preview_url: str | None = None
    expires_in: int | None = None
    error: str | None = None


class PublishGameResponse(BaseModel):
    game_slug: str
    status: Literal["published"] = "published"


class WriteGameRequest(BaseModel):
    html: str = Field(min_length=1, max_length=256_000)


class SavePreviewRequest(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class PublishGameRequest(SavePreviewRequest):
    tags: list[str] = Field(default_factory=list)

    @field_validator("tags")
    @classmethod
    def normalize_tags(cls, tags: list[str]) -> list[str]:
        return list(dict.fromkeys(tag.strip() for tag in tags if tag.strip()))
