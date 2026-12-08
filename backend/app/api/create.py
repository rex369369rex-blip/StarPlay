from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Response

from ..schemas.create import (
    CreateTaskRequest, CreateTaskResponse, CreateTaskStatusResponse, PublishGameResponse,
)
from ..services import create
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
def publish_game(task_id: UUID, user_id: Creator) -> PublishGameResponse:
    return create.publish_game(str(task_id), user_id)
