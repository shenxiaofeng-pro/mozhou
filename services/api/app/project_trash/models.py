from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models import Project


class ProjectTrashImpact(BaseModel):
    project_id: str
    title: str
    in_trash: bool
    trash_token: str | None
    chapter_count: int
    chapter_version_count: int
    recovery_point_count: int
    comic_project_count: int
    active_job_count: int
    legacy_active_job_count: int
    blocker_reasons: list[str]
    impact_sha256: str


class ProjectTrashEntry(BaseModel):
    project: Project
    trashed_at: str
    trash_token: str
    chapter_count: int
    chapter_version_count: int
    recovery_point_count: int
    comic_project_count: int


class MoveToTrashRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_impact_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    confirm_title: str = Field(min_length=1, max_length=120)


class RestoreProjectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_trash_token: str = Field(
        pattern=r"^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$"
    )


class PermanentlyDeleteProjectRequest(MoveToTrashRequest, RestoreProjectRequest):
    pass


class PermanentlyDeletedProject(BaseModel):
    project_id: str
    deleted: Literal[True] = True
