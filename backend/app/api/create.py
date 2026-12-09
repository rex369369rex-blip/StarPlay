from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Header, Query, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile as FormUpload

from ..schemas.create import (
    ConversationResponse, ConversationTurnResponse, CreateTaskRequest, CreateTaskResponse,
    CreateTaskStatusResponse, PublishGameRequest, PublishGameResponse, WorkResponse,
)
from ..agent.tools.uploads import IMAGE_EXTENSIONS, attachment_limit
from ..services import create
from ..services.create_events import events
from ..services.exceptions import ServiceError
from ..utils.auth import get_current_user_id, require_same_origin


router = APIRouter(prefix="/api/create/tasks", tags=["create"])
Creator = Annotated[str, Depends(get_current_user_id)]


@router.get("/me/conversations")
def list_conversations(
    user_id: Creator, response: Response, limit: Annotated[int, Query(ge=1, le=60)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ConversationResponse]:
    response.headers["Cache-Control"] = "no-store"
    return create.list_conversations(user_id, limit, offset)


@router.delete("/me/conversations/{conversation_id}", status_code=204,
               dependencies=[Depends(require_same_origin)])
def delete_conversation(conversation_id: UUID, user_id: Creator) -> None:
    create.delete_conversation(str(conversation_id), user_id)


@router.get("/me/works")
def list_works(
    user_id: Creator, response: Response, limit: Annotated[int, Query(ge=1, le=60)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[WorkResponse]:
    response.headers["Cache-Control"] = "no-store"
    return create.list_works(user_id, limit, offset)


@router.post("", status_code=202, dependencies=[Depends(require_same_origin)])
async def submit_task(request: Request, background: BackgroundTasks, user_id: Creator) -> CreateTaskResponse:
    content_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
    try:
        if content_type == "multipart/form-data":
            async with request.form(max_files=3, max_fields=4) as form:
                body = CreateTaskRequest.model_validate({
                    field: form[field] for field in ("idea", "conversation_id", "source_task_id", "reuse_attachments_from")
                    if field in form
                })
                uploads = []
                for file in form.getlist("files"):
                    if not isinstance(file, FormUpload) or not file.filename or len(file.filename) > 255:
                        raise ServiceError(422, "附件文件名无效。")
                    extension, limit = attachment_limit(file.filename)
                    if file.size is not None and file.size > limit:
                        label = "图片最大 5 MB。" if extension in IMAGE_EXTENSIONS else "文本最大 1 MB。"
                        raise ServiceError(413, label)
                    uploads.append((file.filename, await file.read(limit + 1)))
            # Multipart 的临时文件在离开 form 上下文时立即关闭并删除。
            task_id, conversation_id, directory = await run_in_threadpool(create.prepare_task, user_id, body, uploads)
        else:
            body = CreateTaskRequest.model_validate(await request.json())
            task_id, conversation_id, directory = await run_in_threadpool(create.prepare_task, user_id, body)
    except (ValidationError, ValueError):
        raise ServiceError(422, "创作请求内容格式或长度无效。") from None
    background.add_task(create.run_task, task_id, conversation_id, body.idea, directory)
    return CreateTaskResponse(task_id=task_id, conversation_id=conversation_id)


@router.get("/{task_id}")
def get_task(task_id: UUID, response: Response, user_id: Creator) -> CreateTaskStatusResponse:
    response.headers["Cache-Control"] = "no-store"
    return create.get_task_status(str(task_id), user_id)


@router.get("/{task_id}/conversation")
def get_conversation(task_id: UUID, response: Response, user_id: Creator) -> list[ConversationTurnResponse]:
    response.headers["Cache-Control"] = "no-store"
    return create.get_conversation_turns(str(task_id), user_id)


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
