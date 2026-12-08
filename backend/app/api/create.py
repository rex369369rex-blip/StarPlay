from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Header, Query, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import ValidationError

from ..schemas.create import (
    CreateTaskRequest, CreateTaskResponse, CreateTaskStatusResponse, PublishGameRequest, PublishGameResponse, WorkResponse,
)
from ..services import create
from ..services.create_events import events
from ..services.exceptions import ServiceError
from ..utils.auth import get_current_user_id, require_same_origin


router = APIRouter(prefix="/api/create/tasks", tags=["create"])
Creator = Annotated[str, Depends(get_current_user_id)]


@router.get("/me/works")
def list_works(
    user_id: Creator, response: Response, limit: Annotated[int, Query(ge=1, le=60)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[WorkResponse]:
    response.headers["Cache-Control"] = "no-store"
    return create.list_works(user_id, limit, offset)


@router.post("", status_code=202, dependencies=[Depends(require_same_origin)])
def submit_task(body: CreateTaskRequest, background: BackgroundTasks, user_id: Creator) -> CreateTaskResponse:
    task_id, conversation_id, directory = create.prepare_task(user_id, body)
    background.add_task(create.run_task, task_id, conversation_id, body.idea, directory)
    return CreateTaskResponse(task_id=task_id, conversation_id=conversation_id)


@router.get("/{task_id}")
def get_task(task_id: UUID, response: Response, user_id: Creator) -> CreateTaskStatusResponse:
    response.headers["Cache-Control"] = "no-store"
    return create.get_task_status(str(task_id), user_id)


@router.get("/{task_id}/events")
def stream_task(
    task_id: UUID, user_id: Creator,
    last_event_id: Annotated[int, Header(ge=0, le=2**64 - 1)] = 0,
) -> StreamingResponse:
    create.get_task_record(str(task_id), user_id)
    return StreamingResponse(
        events(str(task_id), user_id, last_event_id), media_type="text/event-stream",
        headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"},
    )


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
