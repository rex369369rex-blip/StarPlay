from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, field_validator


class CreationAttachmentRequest(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    kind: Literal["image", "text"]
    content: str = Field(max_length=273_068)


class CreateTaskRequest(BaseModel):
    idea: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    conversation_id: UUID | None = None
    attachments: list[CreationAttachmentRequest] = Field(default_factory=list, max_length=3)


class CreateTaskResponse(BaseModel):
    task_id: UUID
    conversation_id: UUID | None = None
    status: Literal["pending"] = "pending"


class DraftGameResponse(BaseModel):
    title: str
    description: str
    cover_url: str
    tags: list[str]


class CreateTaskStatusResponse(BaseModel):
    task_id: UUID
    conversation_id: UUID
    status: Literal["pending", "generating", "preview_ready", "published", "failed"]
    game_slug: str | None = None
    preview_url: str | None = None
    expires_in: int | None = None
    error: str | None = None
    draft: DraftGameResponse | None = None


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
