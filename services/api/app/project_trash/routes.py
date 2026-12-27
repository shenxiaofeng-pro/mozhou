from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request

from app.models import Project

from .models import (
    MoveToTrashRequest,
    PermanentlyDeletedProject,
    PermanentlyDeleteProjectRequest,
    ProjectTrashEntry,
    ProjectTrashImpact,
    RestoreProjectRequest,
)
from .service import ProjectTrashConflictError, ProjectTrashNotFoundError, ProjectTrashService

project_trash_router = APIRouter()


def _service(request: Request) -> ProjectTrashService:
    return ProjectTrashService(request.app.state.repository.database)


def _run[T](operation: Callable[[], T]) -> T:
    try:
        return operation()
    except ProjectTrashNotFoundError as error:
        raise HTTPException(status_code=404, detail="作品不存在") from error
    except ProjectTrashConflictError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@project_trash_router.get("/api/projects/{project_id}/trash-impact")
def trash_impact(
    project_id: UUID,
    service: Annotated[ProjectTrashService, Depends(_service)],
) -> ProjectTrashImpact:
    return _run(lambda: service.impact(str(project_id)))


@project_trash_router.post("/api/projects/{project_id}/trash")
def move_project_to_trash(
    project_id: UUID,
    body: MoveToTrashRequest,
    service: Annotated[ProjectTrashService, Depends(_service)],
) -> ProjectTrashEntry:
    return _run(lambda: service.move_to_trash(str(project_id), body))


@project_trash_router.post("/api/projects/{project_id}/trash-interrupt-legacy")
def interrupt_legacy_generation(
    project_id: UUID,
    body: MoveToTrashRequest,
    service: Annotated[ProjectTrashService, Depends(_service)],
) -> ProjectTrashImpact:
    return _run(lambda: service.interrupt_legacy(str(project_id), body))


@project_trash_router.get("/api/project-trash")
def list_project_trash(
    service: Annotated[ProjectTrashService, Depends(_service)],
) -> list[ProjectTrashEntry]:
    return _run(service.list_entries)


@project_trash_router.post("/api/project-trash/{project_id}/restore")
def restore_project(
    project_id: UUID,
    body: RestoreProjectRequest,
    service: Annotated[ProjectTrashService, Depends(_service)],
) -> Project:
    return _run(lambda: service.restore(str(project_id), body))


@project_trash_router.delete("/api/project-trash/{project_id}")
def permanently_delete_project(
    project_id: UUID,
    body: PermanentlyDeleteProjectRequest,
    service: Annotated[ProjectTrashService, Depends(_service)],
) -> PermanentlyDeletedProject:
    return _run(lambda: service.permanently_delete(str(project_id), body))
