from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Request, Response, UploadFile
from pydantic import ValidationError

from ..schemas.create import (
    CreateTaskRequest, CreateTaskResponse, CreateTaskStatusResponse, PublishGameRequest, PublishGameResponse,
)
from ..services import create
from ..services.exceptions import ServiceError
from ..utils.auth import get_current_user_id, require_same_origin


router = APIRouter(prefix="/api/create/tasks", tags=["create"])
Creator = Annotated[str, Depends(get_current_user_id)]


@router.post("", status_code=202, dependencies=[Depends(require_same_origin)])
def submit_task(body: CreateTaskRequest, background: BackgroundTasks, user_id: Creator) -> CreateTaskResponse:
    task_id, directory = create.prepare_task(user_id, body.idea)
    background.add_task(create.run_task, task_id, body.idea, directory)
    return CreateTaskResponse(task_id=task_id)


@router.get("/{task_id}")
def get_task(task_id: UUID, response: Response, user_id: Creator) -> CreateTaskStatusResponse:
    response.headers["Cache-Control"] = "no-store"
    return create.get_task_status(str(task_id), user_id)


@router.post("/{task_id}/publish", dependencies=[Depends(require_same_origin)])
def publish_game(
    task_id: UUID,
    request: Request,
    user_id: Creator,
    title: Annotated[str | None, Form()] = None,
    description: Annotated[str | None, Form()] = None,
    tags: Annotated[list[str] | None, Form()] = None,
    cover: Annotated[UploadFile | None, File()] = None,
) -> PublishGameResponse:
    content_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    if not content_type and title is None and description is None and tags is None and cover is None:
        return create.publish_game(str(task_id), user_id)
    try:
        metadata = PublishGameRequest(title=title or "", description=description or "", tags=tags or [])
    except ValidationError:
        raise ServiceError(422, "标题须为 1–100 字，简介须为 1–500 字。") from None
    image = cover.file.read(create.MAX_COVER_BYTES + 1) if cover is not None else None
    return create.publish_game(str(task_id), user_id, metadata, image)
