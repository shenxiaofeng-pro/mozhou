from __future__ import annotations

import json
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_director import DirectorGateway
from test_provider_adapters import openai_client

from app.ai import REVIEW_INSTRUCTIONS, AiGatewayManager, OpenAiGateway
from app.archive import ProjectArchiveService, canonical_json
from app.chapter_production.demo import DeterministicDemoChapterAdapter
from app.chapter_production.models import (
    PREWRITE_FIELDS,
    AdoptCandidateRequest,
    AdoptionMode,
    AuthorBoundOutlineFill,
    CandidateVersionOperation,
    ChapterOutline,
    CreativeContextSnapshot,
    DraftGenerationInput,
    EditableTextSelection,
    GenerateDraftRequest,
    GenerateOutlineRequest,
    MergeCandidatesRequest,
    MergeSource,
    ModelTrace,
    OutlineGenerationInput,
    OutlineGuard,
    ReviewCandidateRequest,
    ReviewGenerationInput,
    RewriteGenerationInput,
    SubmitDraftJobRequest,
    SubmitOutlineJobRequest,
    SubmitReviewJobRequest,
    TextSelection,
)
from app.chapter_production.repository import (
    ChapterProductionConflictError,
    ChapterProductionRepository,
    LockedSelectionError,
    canonical_sha256,
    text_sha256,
)
from app.chapter_production.service import ChapterProductionRequestError, ChapterProductionService
from app.context import ContextRepository, CreativeContextPurpose, CreativeContextService
from app.database import Database
from app.director.repository import DirectorRepository
from app.jobs import JobKind, JobRepository, JobRuntime, JobState
from app.main import create_app
from app.models import (
    ChapterStatus,
    CreateChapterRequest,
    CreateProjectRequest,
    DirectorStartupCandidate,
    Genre,
    ReviewDimension,
    TransitionChapterRequest,
    UpdateChapterBriefRequest,
    UpdateChapterRequest,
)
from app.providers import CreateModelProfileRequest, ModelProfileRepository, ProviderKind
from app.repository import ProjectRepository
from app.review.rules import EXTERNAL_REVIEW_DIMENSIONS, LOCAL_REVIEW_DIMENSIONS


class RecordingAdapter(DeterministicDemoChapterAdapter):
    def __init__(self) -> None:
        super().__init__()
        self.contexts: list[str] = []
        self.on_draft: Callable[[], None] | None = None

    @staticmethod
    def _remember(contexts: list[str], context: CreativeContextSnapshot) -> None:
        contexts.append(context.rendered_context)

    def propose_outline(self, request: OutlineGenerationInput):  # type: ignore[no-untyped-def]
        self._remember(self.contexts, request.context)
        return super().propose_outline(request)

    def draft_chapter(self, request: DraftGenerationInput):  # type: ignore[no-untyped-def]
        self._remember(self.contexts, request.context)
        if self.on_draft is not None:
            callback, self.on_draft = self.on_draft, None
            callback()
        return super().draft_chapter(request)

    def rewrite_selection(self, request: RewriteGenerationInput):  # type: ignore[no-untyped-def]
        self._remember(self.contexts, request.context)
        return super().rewrite_selection(request)

    def review_candidate(self, request: ReviewGenerationInput):  # type: ignore[no-untyped-def]
        self._remember(self.contexts, request.context)
        return super().review_candidate(request)


def _complete_outline() -> ChapterOutline:
    return ChapterOutline(
        title="第一章 名单之前",
        reader_promise="主角第一次改变家庭命运",
        opening_hook="停产名单比记忆中提前贴出",
        state_change="主角让父亲避开首轮裁员",
        emotional_payoff="父亲保住岗位却开始怀疑儿子",
        ending_cliffhanger="厂长拿出一张不该存在的旧照片",
        scene_beats=["名单提前出现", "主角抢到行动窗口", "阶段小胜暴露新代价"],
    )


def _trace(purpose: CreativeContextPurpose) -> ModelTrace:
    return ModelTrace(
        purpose=purpose,
        context_packet_id=f"packet-{purpose.value}",
        context_packet_sha256="a" * 64,
        context_dependency_fingerprint_sha256="b" * 64,
        context_compiler_version="test-v1",
        provider="test",
        model="fixture",
        prompt_version="prompt-v1",
    )


def _selection(content: str, start: int, end: int) -> TextSelection:
    return TextSelection(
        start_char=start,
        end_char=end,
        selected_text_sha256=text_sha256(content[start:end]),
    )


def _system(
    path: Path,
    *,
    content: str = "",
) -> tuple[
    Database,
    ProjectRepository,
    ChapterProductionRepository,
    ChapterProductionService,
    JobRuntime,
    RecordingAdapter,
    str,
    str,
]:
    database = Database(path)
    database.initialize()
    projects = ProjectRepository(database)
    workspace = projects.create_project(
        CreateProjectRequest(
            title="回到九八年的南平",
            genre=Genre.URBAN_REBIRTH,
            rebirth_year=1998,
            rebirth_location="福建南平",
        )
    )
    chapter = workspace.chapters[0]
    if content:
        chapter = projects.update_chapter(
            chapter.id,
            UpdateChapterRequest(content=content, expected_revision=chapter.revision),
        )
    productions = ChapterProductionRepository(database)
    jobs = JobRepository(database)
    contexts = ContextRepository(database)
    creative_context = CreativeContextService(projects, contexts)
    adapter = RecordingAdapter()
    service = ChapterProductionService(
        projects,
        productions,
        jobs,
        AiGatewayManager(),
        ModelProfileRepository(database),
        contexts,
        creative_context,
        adapter=adapter,
    )
    runtime = JobRuntime(
        jobs,
        {
            JobKind.CHAPTER_BRIEF: service.handle,
            JobKind.CHAPTER_DRAFT: service.handle,
            JobKind.REVIEW: service.handle,
        },
    )
    return (
        database,
        projects,
        productions,
        service,
        runtime,
        adapter,
        workspace.project.id,
        chapter.id,
    )


def _create_ready_candidate(
    projects: ProjectRepository,
    productions: ChapterProductionRepository,
    project_id: str,
    chapter_id: str,
    *,
    content: str = "甲乙丙丁戊己庚辛",
    outline_content: ChapterOutline | None = None,
):  # type: ignore[no-untyped-def]
    chapter = next(
        item for item in projects.get_workspace(project_id).chapters if item.id == chapter_id
    )
    production = productions.create_production(
        project_id=project_id,
        chapter_id=chapter_id,
        expected_chapter_revision=chapter.revision,
        expected_chapter_content_sha256=text_sha256(chapter.content),
    )
    outline = productions.add_outline_candidate(
        production_id=production.id,
        outline=outline_content or _complete_outline(),
        label="作者确认章纲",
        trace=_trace(CreativeContextPurpose.BRIEF),
    )
    productions.record_preflight(
        production_id=production.id,
        outline_candidate_id=outline.id,
        expected_outline_revision=outline.current_version.revision,
        expected_outline_content_sha256=outline.current_version.content_sha256,
        checks={
            field: True
            for field in (
                "reader_promise",
                "opening_hook",
                "state_change",
                "emotional_payoff",
                "ending_cliffhanger",
            )
        },
        missing_fields=[],
    )
    candidate = productions.create_draft_candidate(
        production_id=production.id,
        outline_candidate_id=outline.id,
        expected_outline_revision=outline.current_version.revision,
        expected_outline_content_sha256=outline.current_version.content_sha256,
        content=content,
        label="AI 正文候选",
        trace=_trace(CreativeContextPurpose.DRAFT),
    )
    return production, outline, candidate, chapter


def test_repository_workflow_is_versioned_guarded_and_keeps_official_text_isolated(
    tmp_path: Path,
) -> None:
    database, projects, productions, *_rest, project_id, chapter_id = _system(
        tmp_path / "repository.db"
    )
    chapter = projects.get_workspace(project_id).chapters[0]
    production = productions.create_production(
        project_id=project_id,
        chapter_id=chapter_id,
        expected_chapter_revision=chapter.revision,
        expected_chapter_content_sha256=text_sha256(chapter.content),
    )
    replay = productions.create_production(
        project_id=project_id,
        chapter_id=chapter_id,
        expected_chapter_revision=chapter.revision,
        expected_chapter_content_sha256=text_sha256(chapter.content),
    )
    assert replay.id == production.id

    outline = productions.add_outline_candidate(
        production_id=production.id,
        outline=ChapterOutline(opening_hook="名单提前贴出"),
        label="待补章纲",
        trace=_trace(CreativeContextPurpose.BRIEF),
    )
    blocked = productions.record_preflight(
        production_id=production.id,
        outline_candidate_id=outline.id,
        expected_outline_revision=0,
        expected_outline_content_sha256=outline.current_version.content_sha256,
        checks={
            "reader_promise": False,
            "opening_hook": True,
            "state_change": False,
            "emotional_payoff": False,
            "ending_cliffhanger": False,
        },
        missing_fields=[
            "reader_promise",
            "state_change",
            "emotional_payoff",
            "ending_cliffhanger",
        ],
    )
    assert blocked.passed is False
    with pytest.raises(ChapterProductionConflictError, match="preflight_not_passed"):
        productions.create_draft_candidate(
            production_id=production.id,
            outline_candidate_id=outline.id,
            expected_outline_revision=0,
            expected_outline_content_sha256=outline.current_version.content_sha256,
            content="不应生成",
            label="被拦截候选",
            trace=_trace(CreativeContextPurpose.DRAFT),
        )

    outline = productions.edit_outline_candidate(
        production_id=production.id,
        candidate_id=outline.id,
        expected_outline_revision=outline.current_version.revision,
        expected_outline_content_sha256=outline.current_version.content_sha256,
        outline=_complete_outline(),
    )
    passed = productions.record_preflight(
        production_id=production.id,
        outline_candidate_id=outline.id,
        expected_outline_revision=outline.current_version.revision,
        expected_outline_content_sha256=outline.current_version.content_sha256,
        checks={
            field: True
            for field in (
                "reader_promise",
                "opening_hook",
                "state_change",
                "emotional_payoff",
                "ending_cliffhanger",
            )
        },
        missing_fields=[],
    )
    assert passed.passed is True
    candidate = productions.create_draft_candidate(
        production_id=production.id,
        outline_candidate_id=outline.id,
        expected_outline_revision=outline.current_version.revision,
        expected_outline_content_sha256=outline.current_version.content_sha256,
        content="甲乙丙丁戊己",
        label="AI 候选",
        trace=_trace(CreativeContextPurpose.DRAFT),
    )
    assert projects.get_workspace(project_id).chapters[0].content == ""

    locked = productions.lock_selection(
        production_id=production.id,
        candidate_id=candidate.id,
        expected_candidate_revision=0,
        expected_candidate_content_sha256=candidate.current_version.content_sha256,
        selection=_selection(candidate.current_version.content, 1, 3),
    )
    with pytest.raises(LockedSelectionError, match="selection_locked"):
        productions.replace_candidate_selection(
            production_id=production.id,
            candidate_id=candidate.id,
            expected_candidate_revision=0,
            expected_candidate_content_sha256=candidate.current_version.content_sha256,
            selection=EditableTextSelection(
                start_char=2,
                end_char=4,
                selected_text_sha256=text_sha256("丙丁"),
            ),
            replacement="不允许",
            operation=CandidateVersionOperation.AUTHOR_EDIT,
            instruction="author_edit",
        )
    productions.unlock_selection(
        production_id=production.id,
        candidate_id=candidate.id,
        lock_id=locked.id,
        expected_candidate_revision=0,
        expected_candidate_content_sha256=candidate.current_version.content_sha256,
    )
    edited = productions.replace_candidate_selection(
        production_id=production.id,
        candidate_id=candidate.id,
        expected_candidate_revision=0,
        expected_candidate_content_sha256=candidate.current_version.content_sha256,
        selection=EditableTextSelection(
            start_char=2,
            end_char=4,
            selected_text_sha256=text_sha256("丙丁"),
        ),
        replacement="新文",
        operation=CandidateVersionOperation.AUTHOR_EDIT,
        instruction="author_edit",
    )
    restored = productions.undo_candidate(
        production_id=production.id,
        candidate_id=candidate.id,
        expected_candidate_revision=edited.current_version.revision,
        expected_candidate_content_sha256=edited.current_version.content_sha256,
        target_version_id=None,
    )
    assert restored.current_version.content == candidate.current_version.content
    assert [
        item.revision for item in productions.list_candidate_versions(production.id, candidate.id)
    ] == [0, 1, 2]

    with database.connect() as connection:
        before = connection.execute(
            "SELECT COUNT(*) FROM chapter_production_events WHERE production_id = ?",
            (production.id,),
        ).fetchone()[0]
    assert productions.get_current_production(project_id, chapter_id).id == production.id
    with database.connect() as connection:
        after = connection.execute(
            "SELECT COUNT(*) FROM chapter_production_events WHERE production_id = ?",
            (production.id,),
        ).fetchone()[0]
    assert after == before


def test_merge_provenance_and_atomic_whole_adoption_are_replay_safe(tmp_path: Path) -> None:
    _database, projects, productions, *_rest, project_id, chapter_id = _system(
        tmp_path / "adopt.db"
    )
    production, outline, first, chapter = _create_ready_candidate(
        projects, productions, project_id, chapter_id, content="甲乙丙丁"
    )
    second = productions.create_draft_candidate(
        production_id=production.id,
        outline_candidate_id=outline.id,
        expected_outline_revision=outline.current_version.revision,
        expected_outline_content_sha256=outline.current_version.content_sha256,
        content="戊己庚辛",
        label="备选",
        trace=_trace(CreativeContextPurpose.DRAFT),
    )
    sources = [
        MergeSource(
            candidate_id=item.id,
            candidate_version_id=item.current_version.id,
            candidate_revision=item.current_version.revision,
            candidate_content_sha256=item.current_version.content_sha256,
            start_char=0,
            end_char=len(item.current_version.content),
            selected_text_sha256=item.current_version.content_sha256,
        )
        for item in (first, second)
    ]
    merged = productions.merge_candidates(
        production_id=production.id,
        request=MergeCandidatesRequest(sources=sources, label="合并候选", separator="|"),
    )
    assert merged.current_version.content == "甲乙丙丁|戊己庚辛"
    assert productions.list_merge_sources(production.id, merged.id) == sources

    request = AdoptCandidateRequest(
        expected_candidate_revision=merged.current_version.revision,
        expected_candidate_content_sha256=merged.current_version.content_sha256,
        expected_chapter_revision=chapter.revision,
        expected_chapter_content_sha256=text_sha256(chapter.content),
        mode=AdoptionMode.WHOLE,
        idempotency_key="adopt-0001",
    )
    outcome = productions.adopt_candidate(
        production_id=production.id,
        candidate_id=merged.id,
        request=request,
    )
    replay = productions.adopt_candidate(
        production_id=production.id,
        candidate_id=merged.id,
        request=request,
    )
    assert replay.id == outcome.id
    assert outcome.chapter_version_id is not None
    canonical = productions.get_applied_version(outcome.id)
    assert canonical.id == outcome.chapter_version_id
    assert canonical.content == merged.current_version.content
    saved = projects.get_workspace(project_id).chapters[0]
    assert saved.content == merged.current_version.content
    assert saved.revision == chapter.revision + 1
    with pytest.raises(ChapterProductionConflictError, match="idempotency_key_reused"):
        productions.adopt_candidate(
            production_id=production.id,
            candidate_id=merged.id,
            request=request.model_copy(update={"expected_chapter_revision": 99}),
        )


def test_partial_adoption_uses_hash_guarded_ranges(tmp_path: Path) -> None:
    _database, projects, productions, *_rest, project_id, chapter_id = _system(
        tmp_path / "partial.db", content="甲乙丙丁"
    )
    production, _outline, candidate, chapter = _create_ready_candidate(
        projects, productions, project_id, chapter_id, content="新天地"
    )
    outcome = productions.adopt_candidate(
        production_id=production.id,
        candidate_id=candidate.id,
        request=AdoptCandidateRequest(
            expected_candidate_revision=0,
            expected_candidate_content_sha256=candidate.current_version.content_sha256,
            expected_chapter_revision=chapter.revision,
            expected_chapter_content_sha256=text_sha256(chapter.content),
            mode=AdoptionMode.PARTIAL,
            candidate_selection=_selection(candidate.current_version.content, 0, 2),
            chapter_selection=_selection(chapter.content, 1, 3),
            idempotency_key="partial-0001",
        ),
    )
    assert outcome.adoption_detail["mode"] == "partial"
    assert projects.get_workspace(project_id).chapters[0].content == "甲新天丁"


def test_approved_chapter_cannot_be_overwritten_by_a_candidate(tmp_path: Path) -> None:
    database, projects, productions, *_rest, project_id, chapter_id = _system(
        tmp_path / "approved.db"
    )
    production, _outline, candidate, chapter = _create_ready_candidate(
        projects, productions, project_id, chapter_id
    )
    with database.connect() as connection:
        connection.execute("UPDATE chapters SET status = 'approved' WHERE id = ?", (chapter_id,))
    request = AdoptCandidateRequest(
        expected_candidate_revision=0,
        expected_candidate_content_sha256=candidate.current_version.content_sha256,
        expected_chapter_revision=chapter.revision,
        expected_chapter_content_sha256=text_sha256(chapter.content),
        mode=AdoptionMode.WHOLE,
        idempotency_key="approved-001",
    )
    with pytest.raises(ChapterProductionConflictError, match="approved_chapter_immutable"):
        productions.adopt_candidate(
            production_id=production.id,
            candidate_id=candidate.id,
            request=request,
        )
    assert projects.get_workspace(project_id).chapters[0].content == chapter.content


def test_adopted_expansion_drafts_directly_from_formal_outline(tmp_path: Path) -> None:
    db, projects, productions, service, runtime, adapter, pid, cid = _system(tmp_path / "book.db")
    director = DirectorRepository(db)
    gateway = DirectorGateway()
    project = projects.get_workspace(pid).project
    startup = gateway.propose_director_startup(json.dumps({
        "project_anchor": project.model_dump(mode="json"), "candidate_count": 3,
    }))
    director.select_startup_candidate(
        pid, "旧厂", DirectorStartupCandidate(
            **startup.candidates[0].model_dump(), id="candidate", ordinal=1,
        ), None,
    )
    plan = gateway.expand_book_blueprint('{"chapter_count":4}')
    director.apply_expansion(pid, plan, 0)
    chapter = projects.get_chapter(cid)
    assert chapter.chapter_number == 1
    assert all(getattr(chapter, f) == getattr(plan.chapters[0], f) for f in PREWRITE_FIELDS)
    production = productions.create_production(
        project_id=pid, chapter_id=cid, expected_chapter_revision=chapter.revision,
        expected_chapter_content_sha256=text_sha256(chapter.content),
    )
    assert production.state.value == "outline_ready"
    outline, = productions.get_snapshot(production.id).outlines
    version = outline.current_version
    assert outline.label == "沿用本章正式章纲"
    assert version.operation.value == "author_edit"
    assert version.trace is version.source_job_id is version.parent_version_id is None
    assert version.content.title == chapter.title
    assert all(getattr(version.content, f) == getattr(chapter, f) for f in PREWRITE_FIELDS)
    assert [e.event_type for e in productions.list_events(production.id)] == [
        "production_created", "outline_carried_forward",
    ]
    request = GenerateDraftRequest(
        outline_candidate_id=outline.id, expected_outline_revision=version.revision,
        expected_outline_content_sha256=version.content_sha256,
    )
    preview = service.preview_draft(production.id, request)
    assert adapter.outline_calls == adapter.draft_calls == 0
    job = service.submit_draft(production.id, SubmitDraftJobRequest(
        **request.model_dump(), context_packet_id=preview.context_packet_id,
        context_packet_sha256=preview.context_packet_sha256,
    ))
    assert runtime.run_once()
    candidate = service.get_candidate_result(production.id, job.id, job.workflow)
    assert candidate.source_outline_version_id == version.id
    assert all(getattr(chapter, f) in candidate.current_version.content for f in PREWRITE_FIELDS)
    assert adapter.draft_calls == 1 and adapter.outline_calls == 0
    assert projects.get_chapter(cid) == chapter

    preview = service.preview_outline(production.id, GenerateOutlineRequest())
    assert adapter.outline_calls == 0
    job = service.submit_outline(production.id, SubmitOutlineJobRequest(
        context_packet_id=preview.context_packet_id, context_packet_sha256=preview.context_packet_sha256,
    ))
    assert runtime.run_once()
    replacement = service.get_outline_result(production.id, job.id)
    assert replacement.current_version.content != version.content
    assert productions.get_snapshot(production.id).outlines == [outline, replacement]
    assert adapter.outline_calls == 1
    assert projects.get_chapter(cid) == chapter


def test_legacy_created_round_is_seeded_once_on_write_only(tmp_path: Path) -> None:
    db, projects, productions, _, _, adapter, pid, cid = _system(tmp_path / "legacy.db")
    chapter = projects.update_chapter_brief(cid, UpdateChapterBriefRequest(
        **_complete_outline().model_dump(exclude={"scene_beats"}), expected_revision=0,
    ))
    with db.connect() as connection:
        connection.execute(
            """INSERT INTO chapter_productions VALUES
               ('legacy', ?, ?, ?, ?, 'created', 0, NULL, ?, ?)""",
            (pid, cid, chapter.revision, text_sha256(chapter.content),
             chapter.updated_at, chapter.updated_at),
        )
    assert productions.get_current_production(pid, cid).state.value == "created"
    assert productions.get_snapshot("legacy").outlines == []
    assert productions.list_events("legacy") == []
    for _ in range(2):
        production = productions.create_production(
            project_id=pid, chapter_id=cid, expected_chapter_revision=chapter.revision,
            expected_chapter_content_sha256=text_sha256(chapter.content),
        )
        assert production.id == "legacy" and production.revision == 1
        assert production.state.value == "outline_ready"
        assert len(productions.get_snapshot("legacy").outlines) == 1
        assert len(productions.list_events("legacy")) == 1
    assert projects.get_chapter(cid) == chapter
    assert adapter.outline_calls == 0


@pytest.mark.parametrize("edit", ["body", "brief", "cleared", "initially_empty"])
def test_restart_chooses_current_formal_outline_only_if_changed_or_no_candidate(
    tmp_path: Path, edit: str,
) -> None:
    _, projects, productions, _, _, adapter, pid, cid = _system(tmp_path / "restart.db")
    brief = _complete_outline().model_dump(exclude={"scene_beats"})
    chapter = projects.get_chapter(cid)
    if edit != "initially_empty":
        chapter = projects.update_chapter_brief(cid, UpdateChapterBriefRequest(
            **brief, expected_revision=chapter.revision,
        ))
    old = productions.create_production(
        project_id=pid, chapter_id=cid, expected_chapter_revision=chapter.revision,
        expected_chapter_content_sha256=text_sha256(chapter.content),
    )
    if edit == "initially_empty":
        assert old.state.value == "created" and old.current_outline_candidate_id is None
    else:
        prior = productions.add_outline_candidate(
            production_id=old.id, label="重拟候选", trace=_trace(CreativeContextPurpose.BRIEF),
            outline=_complete_outline().model_copy(update={"opening_hook": "上一轮另拟的开头"}),
        )
    before = productions.get_snapshot(old.id)
    if edit == "body":
        chapter = projects.update_chapter(cid, UpdateChapterRequest(
            content="只改正文", expected_revision=chapter.revision,
        ))
    else:
        brief["opening_hook"] = "  " if edit == "cleared" else "作者重新确定的开头"
        chapter = projects.update_chapter_brief(cid, UpdateChapterBriefRequest(
            **brief, expected_revision=chapter.revision,
        ))
    restarted = productions.restart_production(
        production_id=old.id, expected_production_revision=before.production.revision,
        expected_chapter_revision=chapter.revision,
        expected_chapter_content_sha256=text_sha256(chapter.content),
    )
    outlines = productions.get_snapshot(restarted.id).outlines
    if edit == "cleared":
        assert restarted.state.value == "created" and not outlines
    else:
        outline, = outlines
        if edit == "body":
            assert outline.current_version.parent_version_id == prior.current_version.id
            assert outline.current_version.content == prior.current_version.content
        else:
            assert outline.current_version.parent_version_id is None
            assert outline.current_version.content.opening_hook == chapter.opening_hook
    assert projects.get_chapter(cid) == chapter
    assert productions.get_snapshot(old.id) == before
    assert adapter.outline_calls == 0


@pytest.mark.parametrize("changed", [True, False])
def test_legacy_restart_can_compare_the_frozen_brief_packet(tmp_path: Path, changed: bool) -> None:
    db, projects, productions, service, runtime, adapter, pid, cid = _system(tmp_path / "old.db")
    chapter = projects.get_chapter(cid)
    old = productions.create_production(
        project_id=pid, chapter_id=cid, expected_chapter_revision=chapter.revision,
        expected_chapter_content_sha256=text_sha256(chapter.content),
    )
    with db.connect() as connection:
        connection.execute(
            """UPDATE chapter_production_events
               SET detail_json = json_remove(detail_json, '$.formal_outline_sha256')
               WHERE production_id = ?""", (old.id,),
        )
    preview = service.preview_outline(old.id, GenerateOutlineRequest())
    job = service.submit_outline(old.id, SubmitOutlineJobRequest(
        context_packet_id=preview.context_packet_id, context_packet_sha256=preview.context_packet_sha256,
    ))
    assert runtime.run_once()
    prior = service.get_outline_result(old.id, job.id)
    if changed:
        chapter = projects.update_chapter_brief(cid, UpdateChapterBriefRequest(
            **_complete_outline().model_dump(exclude={"scene_beats"}), expected_revision=chapter.revision,
        ))
    else:
        chapter = projects.update_chapter(cid, UpdateChapterRequest(
            content="只改正文", expected_revision=chapter.revision,
        ))
    restarted = productions.restart_production(
        production_id=old.id, expected_production_revision=productions.get_production(old.id).revision,
        expected_chapter_revision=chapter.revision,
        expected_chapter_content_sha256=text_sha256(chapter.content),
    )
    current, = productions.get_snapshot(restarted.id).outlines
    if changed:
        assert current.current_version.content.opening_hook == chapter.opening_hook
        assert current.current_version.parent_version_id is None
    else:
        assert current.current_version.content == prior.current_version.content
        assert current.current_version.parent_version_id == prior.current_version.id
    assert adapter.outline_calls == 1


def test_demo_model_flow_only_materializes_candidates_until_author_adopts(tmp_path: Path) -> None:
    (
        _database,
        projects,
        productions,
        service,
        runtime,
        adapter,
        project_id,
        chapter_id,
    ) = _system(tmp_path / "service.db")
    chapter = projects.get_workspace(project_id).chapters[0]
    production = productions.create_production(
        project_id=project_id,
        chapter_id=chapter_id,
        expected_chapter_revision=chapter.revision,
        expected_chapter_content_sha256=text_sha256(chapter.content),
    )
    outline_preview = service.preview_outline(
        production.id, GenerateOutlineRequest(author_intent="先救下父亲")
    )
    outline_job = service.submit_outline(
        production.id,
        SubmitOutlineJobRequest(
            author_intent="先救下父亲",
            context_packet_id=outline_preview.context_packet_id,
            context_packet_sha256=outline_preview.context_packet_sha256,
        ),
    )
    assert runtime.run_once() is True
    assert service.jobs.get_job(outline_job.id).state == JobState.SUCCEEDED
    outline = service.get_outline_result(production.id, outline_job.id)
    guard = OutlineGuard(
        outline_candidate_id=outline.id,
        expected_outline_revision=outline.current_version.revision,
        expected_outline_content_sha256=outline.current_version.content_sha256,
    )
    assert service.preflight(production.id, guard).passed is True

    draft_request = GenerateDraftRequest(**guard.model_dump(), author_intent="保留现实代价")
    draft_preview = service.preview_draft(production.id, draft_request)
    draft_job = service.submit_draft(
        production.id,
        SubmitDraftJobRequest(
            **draft_request.model_dump(),
            context_packet_id=draft_preview.context_packet_id,
            context_packet_sha256=draft_preview.context_packet_sha256,
        ),
    )
    assert runtime.run_once() is True
    candidate = service.get_candidate_result(production.id, draft_job.id, draft_job.workflow)
    assert candidate.current_version.trace is not None
    assert projects.get_workspace(project_id).chapters[0].content == ""

    review_request = ReviewCandidateRequest(
        expected_candidate_revision=candidate.current_version.revision,
        expected_candidate_content_sha256=candidate.current_version.content_sha256,
    )
    review_preview = service.preview_review(production.id, candidate.id, review_request)
    review_job = service.submit_review(
        production.id,
        candidate.id,
        SubmitReviewJobRequest(
            **review_request.model_dump(),
            context_packet_id=review_preview.context_packet_id,
            context_packet_sha256=review_preview.context_packet_sha256,
        ),
    )
    assert runtime.run_once() is True
    review = service.get_review_result(production.id, candidate.id, review_job.id)
    assert len(review.findings) == 7
    rhythm = [item.summary for item in review.findings if item.dimension == ReviewDimension.SERIAL_RHYTHM]
    assert len(rhythm) == 2
    assert any("缺少读者承诺、情绪回报" in summary for summary in rhythm)
    assert any("章尾拉力" in summary for summary in rhythm)
    assert {item.dimension for item in review.findings} == EXTERNAL_REVIEW_DIMENSIONS | {
        ReviewDimension.SERIAL_RHYTHM
    }
    assert adapter.review_calls == 5
    assert adapter.contexts
    assert all('"creative_context"' in item for item in adapter.contexts)
    assert all(
        "source_segment_ids" not in item and "source_refs" not in item for item in adapter.contexts
    )


def test_author_edit_during_model_call_blocks_stale_candidate_materialization(
    tmp_path: Path,
) -> None:
    (
        _database,
        projects,
        productions,
        service,
        runtime,
        adapter,
        project_id,
        chapter_id,
    ) = _system(tmp_path / "drift.db")
    chapter = projects.get_workspace(project_id).chapters[0]
    production = productions.create_production(
        project_id=project_id,
        chapter_id=chapter_id,
        expected_chapter_revision=chapter.revision,
        expected_chapter_content_sha256=text_sha256(chapter.content),
    )
    outline = productions.add_outline_candidate(
        production_id=production.id,
        outline=_complete_outline(),
        label="已确认章纲",
        trace=_trace(CreativeContextPurpose.BRIEF),
    )
    guard = OutlineGuard(
        outline_candidate_id=outline.id,
        expected_outline_revision=outline.current_version.revision,
        expected_outline_content_sha256=outline.current_version.content_sha256,
    )
    assert service.preflight(production.id, guard).passed is True
    request = GenerateDraftRequest(**guard.model_dump())
    preview = service.preview_draft(production.id, request)
    job = service.submit_draft(
        production.id,
        SubmitDraftJobRequest(
            **request.model_dump(),
            context_packet_id=preview.context_packet_id,
            context_packet_sha256=preview.context_packet_sha256,
        ),
    )
    adapter.on_draft = lambda: projects.update_chapter(
        chapter_id,
        UpdateChapterRequest(content="作者并发修改", expected_revision=chapter.revision),
    )

    assert runtime.run_once() is True
    failed = service.jobs.get_job(job.id)
    assert failed.state == JobState.FAILED
    assert failed.error_code == "chapter_changed"
    assert productions.get_snapshot(production.id).candidates == []
    assert projects.get_workspace(project_id).chapters[0].content == "作者并发修改"
    assert adapter.draft_calls == 1


def test_api_create_and_get_are_idempotent_and_get_is_pure(tmp_path: Path) -> None:
    database_path = tmp_path / "api.db"
    with TestClient(create_app(database_path, defer_job_runtime=True)) as client:
        workspace = client.post(
            "/api/projects",
            json={
                "title": "回到九八年的南平",
                "genre": "urban_rebirth",
                "rebirth_year": 1998,
                "rebirth_location": "福建南平",
            },
        ).json()
        project_id = workspace["project"]["id"]
        chapter = workspace["chapters"][0]
        body = {
            "expected_chapter_revision": chapter["revision"],
            "expected_chapter_content_sha256": sha256(chapter["content"].encode()).hexdigest(),
        }
        created = client.post(
            f"/api/projects/{project_id}/chapters/{chapter['id']}/productions",
            json=body,
        )
        replay = client.post(
            f"/api/projects/{project_id}/chapters/{chapter['id']}/productions",
            json=body,
        )
        assert created.status_code == 201, created.text
        assert replay.status_code == 201, replay.text
        assert replay.json()["production"]["id"] == created.json()["production"]["id"]
        production_id = created.json()["production"]["id"]
        with client.app.state.repository.database.connect() as connection:
            before = connection.execute(
                "SELECT COUNT(*) FROM chapter_production_events "
                "WHERE production_id = ?",
                (production_id,),
            ).fetchone()[0]
        fetched = client.get(f"/api/chapter-productions/{production_id}")
        assert fetched.status_code == 200
        assert fetched.json() == created.json()
        with client.app.state.repository.database.connect() as connection:
            after = connection.execute(
                "SELECT COUNT(*) FROM chapter_production_events "
                "WHERE production_id = ?",
                (production_id,),
            ).fetchone()[0]
        assert after == before
        conflict = client.post(
            f"/api/projects/{project_id}/chapters/{chapter['id']}/productions",
            json={**body, "expected_chapter_revision": 99},
        )
        assert conflict.status_code == 409
        assert conflict.json()["detail"]["code"] == "chapter_changed"
        updated = client.app.state.repository.update_chapter(
            chapter["id"], UpdateChapterRequest(content="更新正文", expected_revision=chapter["revision"]),
        )
        restart_body = {
            "expected_production_revision": created.json()["production"]["revision"],
            "expected_chapter_revision": updated.revision,
            "expected_chapter_content_sha256": text_sha256(updated.content),
        }
        restart_url = f"/api/chapter-productions/{production_id}/restart"
        conflict = client.post(restart_url, json={**restart_body, "expected_production_revision": 99})
        assert conflict.status_code == 409
        assert conflict.json()["detail"]["code"] == "production_changed"
        conflict = client.post(restart_url, json={**restart_body, "expected_chapter_revision": 99})
        assert conflict.status_code == 409
        assert conflict.json()["detail"]["code"] == "chapter_changed"
        assert client.post(restart_url, json={**restart_body, "expected_chapter_revision": -1}).status_code == 422
        restarted = client.post(restart_url, json=restart_body)
        assert restarted.status_code == 201, restarted.text
        assert restarted.json()["production"]["id"] != production_id
        with client.app.state.repository.database.connect() as connection:
            connection.execute("UPDATE chapters SET status = 'approved' WHERE id = ?", (chapter["id"],))
        blocked = client.post(restart_url, json=restart_body)
        assert blocked.status_code == 409
        assert blocked.json()["detail"]["code"] == "approved_chapter_immutable"


def test_bound_outline_preview_returns_immutable_source_and_checks_ownership(tmp_path: Path) -> None:
    with TestClient(create_app(tmp_path / "bound-preview.db", defer_job_runtime=True)) as client:
        workspace = client.post("/api/projects", json={
            "title": "绑定章纲预览", "genre": "urban_rebirth",
            "rebirth_year": 1998, "rebirth_location": "南平",
        }).json()
        projects = client.app.state.repository
        productions = client.app.state.chapter_production_repository
        production, outline, candidate, _chapter = _create_ready_candidate(
            projects, productions, workspace["project"]["id"], workspace["chapters"][0]["id"],
        )
        productions.edit_outline_candidate(
            production_id=production.id, candidate_id=outline.id,
            expected_outline_revision=outline.current_version.revision,
            expected_outline_content_sha256=outline.current_version.content_sha256,
            outline=_complete_outline().model_copy(update={"opening_hook": "后来修改的章纲"}),
        )
        url = f"/api/chapter-productions/{production.id}/candidates/{candidate.id}/bound-outline"
        before = productions.get_snapshot(production.id)
        response = client.get(url)
        assert response.status_code == 200, response.text
        assert response.json()["id"] == outline.current_version.id
        assert response.json()["content"]["opening_hook"] == outline.current_version.content.opening_hook
        assert productions.get_snapshot(production.id) == before
        assert client.get(url.replace(production.id, "00000000-0000-4000-8000-000000000001")).status_code == 404
        assert client.get(url.replace(candidate.id, "00000000-0000-4000-8000-000000000002")).status_code == 404
        with projects.database.connect() as connection:
            connection.execute(
                "UPDATE chapter_draft_candidates SET source_outline_revision = 999 WHERE id = ?",
                (candidate.id,),
            )
        mismatch = client.get(url)
        assert mismatch.status_code == 409
        assert mismatch.json()["detail"]["code"] == "outline_candidate_changed"


@pytest.mark.parametrize("author_fill", [False, True])
def test_archive_round_trip_preserves_candidate_lineage_and_canonical_version(
    tmp_path: Path, author_fill: bool,
) -> None:
    (
        database,
        projects,
        productions,
        service,
        runtime,
        _adapter,
        project_id,
        chapter_id,
    ) = _system(tmp_path / "archive.db")
    chapter = projects.get_workspace(project_id).chapters[0]
    production = productions.create_production(
        project_id=project_id,
        chapter_id=chapter_id,
        expected_chapter_revision=chapter.revision,
        expected_chapter_content_sha256=text_sha256(chapter.content),
    )
    outline_preview = service.preview_outline(production.id, GenerateOutlineRequest())
    outline_job = service.submit_outline(
        production.id,
        SubmitOutlineJobRequest(
            context_packet_id=outline_preview.context_packet_id,
            context_packet_sha256=outline_preview.context_packet_sha256,
        ),
    )
    assert runtime.run_once() is True
    outline = service.get_outline_result(production.id, outline_job.id)
    if author_fill:
        outline = productions.edit_outline_candidate(
            production_id=production.id, candidate_id=outline.id,
            expected_outline_revision=outline.current_version.revision,
            expected_outline_content_sha256=outline.current_version.content_sha256,
            outline=outline.current_version.content.model_copy(update={"ending_cliffhanger": "悬" * 301}),
        )
    guard = OutlineGuard(
        outline_candidate_id=outline.id,
        expected_outline_revision=outline.current_version.revision,
        expected_outline_content_sha256=outline.current_version.content_sha256,
    )
    assert service.preflight(production.id, guard).passed is True
    draft_request = GenerateDraftRequest(**guard.model_dump())
    draft_preview = service.preview_draft(production.id, draft_request)
    draft_job = service.submit_draft(
        production.id,
        SubmitDraftJobRequest(
            **draft_request.model_dump(),
            context_packet_id=draft_preview.context_packet_id,
            context_packet_sha256=draft_preview.context_packet_sha256,
        ),
    )
    assert runtime.run_once() is True
    candidate = service.get_candidate_result(production.id, draft_job.id, draft_job.workflow)
    outcome = productions.adopt_candidate(
        production_id=production.id,
        candidate_id=candidate.id,
        request=AdoptCandidateRequest(
            expected_candidate_revision=candidate.current_version.revision,
            expected_candidate_content_sha256=candidate.current_version.content_sha256,
            expected_chapter_revision=chapter.revision,
            expected_chapter_content_sha256=text_sha256(chapter.content),
            mode=AdoptionMode.WHOLE,
            idempotency_key="archive-adopt-001",
            adopt_bound_outline=author_fill,
            author_bound_outline_fill=(AuthorBoundOutlineFill(ending_cliffhanger="😀" * 300) if author_fill else None),
        ),
    )
    archives = ProjectArchiveService(database)
    archive = archives.export_project(project_id)
    assert archive["format_version"] == 18
    restored_project_id = archives.import_project(canonical_json(archive))

    with database.connect() as connection:
        restored_production = connection.execute(
            "SELECT id FROM chapter_productions WHERE project_id = ?",
            (restored_project_id,),
        ).fetchone()
        assert restored_production is not None
        restored_outcome = connection.execute(
            """
            SELECT o.id, o.chapter_version_id, v.source_id, v.content
            FROM chapter_writing_outcomes o
            JOIN chapter_versions v ON v.id = o.chapter_version_id
            JOIN chapter_productions p ON p.id = o.production_id
            WHERE p.project_id = ?
            """,
            (restored_project_id,),
        ).fetchone()
        assert restored_outcome is not None
        assert restored_outcome["chapter_version_id"] is not None
        assert restored_outcome["source_id"] == restored_outcome["id"]
        assert restored_outcome["content"] == candidate.current_version.content
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    restored_snapshot = productions.get_snapshot(str(restored_production["id"]))
    assert restored_snapshot.production.state.value == "adopted"
    assert len(restored_snapshot.outcomes) == 1
    assert restored_snapshot.outcomes[0].id != outcome.id
    assert (
        projects.get_workspace(restored_project_id).chapters[0].content
        == candidate.current_version.content
    )
    if author_fill:
        restored_chapter = projects.get_workspace(restored_project_id).chapters[0]
        assert restored_chapter.ending_cliffhanger == "😀" * 300
        restored_detail = restored_snapshot.outcomes[0].adoption_detail["bound_outline"]
        assert restored_detail["author_fill"] == {"ending_cliffhanger": "😀" * 300}
        assert restored_detail["author_filled_fields"] == ["ending_cliffhanger"]
        assert restored_detail["outline_version_id"] == restored_snapshot.outcomes[0].source_outline_version_id


@pytest.mark.parametrize("stage", ["empty", "outline", "candidate"])
def test_restart_preserves_old_round_and_carries_outline_without_stale_checks(
    tmp_path: Path, stage: str,
) -> None:
    database, projects, productions, service, runtime, _adapter, project_id, chapter_id = _system(
        tmp_path / f"restart-{stage}.db"
    )
    chapter = projects.get_chapter(chapter_id)
    production = productions.create_production(
        project_id=project_id,
        chapter_id=chapter_id,
        expected_chapter_revision=chapter.revision,
        expected_chapter_content_sha256=text_sha256(chapter.content),
    )
    if stage != "empty":
        preview = service.preview_outline(production.id, GenerateOutlineRequest())
        job = service.submit_outline(
            production.id, SubmitOutlineJobRequest(
                context_packet_id=preview.context_packet_id,
                context_packet_sha256=preview.context_packet_sha256,
            ),
        )
        assert runtime.run_once()
        outline = service.get_outline_result(production.id, job.id)
        if stage == "candidate":
            guard = OutlineGuard(
                outline_candidate_id=outline.id,
                expected_outline_revision=outline.current_version.revision,
                expected_outline_content_sha256=outline.current_version.content_sha256,
            )
            assert service.preflight(production.id, guard).passed
            preview = service.preview_draft(production.id, GenerateDraftRequest(**guard.model_dump()))
            job = service.submit_draft(
                production.id, SubmitDraftJobRequest(
                    **guard.model_dump(), context_packet_id=preview.context_packet_id,
                    context_packet_sha256=preview.context_packet_sha256,
                ),
            )
            assert runtime.run_once()
    before = productions.get_snapshot(production.id)
    chapter = projects.update_chapter(
        chapter_id, UpdateChapterRequest(content="作者更新后的正文", expected_revision=chapter.revision),
    )
    request = {
        "production_id": production.id,
        "expected_production_revision": before.production.revision,
        "expected_chapter_revision": chapter.revision,
        "expected_chapter_content_sha256": text_sha256(chapter.content),
    }
    restarted = productions.restart_production(**request)
    assert restarted.id != production.id
    assert productions.restart_production(**request).id == restarted.id
    assert productions.get_snapshot(production.id) == before
    assert productions.get_current_production(project_id, chapter_id).id == restarted.id
    current = productions.get_snapshot(restarted.id)
    assert current.production.base_chapter_revision == chapter.revision
    assert current.candidates == current.preflight_checks == current.reviews == []
    if stage == "empty":
        assert current.outlines == []
    else:
        assert current.outlines[0].current_version.content == before.outlines[0].current_version.content
        assert current.outlines[0].current_version.parent_version_id == before.outlines[0].current_version.id
        assert current.outlines[0].current_version.trace is None
        with pytest.raises(ChapterProductionConflictError, match="chapter_changed"):
            productions.edit_outline_candidate(
                production_id=production.id, candidate_id=before.outlines[0].id,
                expected_outline_revision=before.outlines[0].current_version.revision,
                expected_outline_content_sha256=before.outlines[0].current_version.content_sha256,
                outline=_complete_outline(),
            )
    assert projects.get_chapter(chapter_id).content == "作者更新后的正文"
    archives = ProjectArchiveService(database)
    archives.import_project(canonical_json(archives.export_project(project_id)))
    with database.connect() as connection:
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.parametrize("confirmed", [False, True])
@pytest.mark.parametrize("existing_author_brief", [False, True])
def test_explicit_bound_outline_adoption_fills_only_blanks_and_can_enter_review(
    tmp_path: Path, confirmed: bool, existing_author_brief: bool,
) -> None:
    database, projects, productions, *_rest, project_id, chapter_id = _system(
        tmp_path / f"bound-outline-{confirmed}.db"
    )
    if existing_author_brief:
        projects.update_chapter_brief(
            chapter_id, UpdateChapterBriefRequest(
                expected_revision=0, title="作者标题", reader_promise="作者亲自确定的承诺",
                opening_hook="", state_change="", emotional_payoff="", ending_cliffhanger="",
            ),
        )
    production, outline, candidate, chapter = _create_ready_candidate(
        projects, productions, project_id, chapter_id,
    )
    # Editing the current outline must not silently change the draft's bound version.
    productions.edit_outline_candidate(
        production_id=production.id, candidate_id=outline.id,
        expected_outline_revision=0,
        expected_outline_content_sha256=outline.current_version.content_sha256,
        outline=_complete_outline().model_copy(update={"opening_hook": "另一条故事线的钩子"}),
    )
    request = AdoptCandidateRequest(
        expected_candidate_revision=0,
        expected_candidate_content_sha256=candidate.current_version.content_sha256,
        expected_chapter_revision=chapter.revision,
        expected_chapter_content_sha256=text_sha256(chapter.content),
        adopt_bound_outline=confirmed,
        idempotency_key="bound-outline-adopt",
    )
    outcome = productions.adopt_candidate(
        production_id=production.id, candidate_id=candidate.id, request=request,
    )
    saved = projects.get_chapter(chapter_id)
    assert saved.title == chapter.title
    if existing_author_brief:
        assert saved.reader_promise == "作者亲自确定的承诺"
    else:
        assert saved.reader_promise == (outline.current_version.content.reader_promise if confirmed else "")
    assert saved.revision == chapter.revision + 1
    assert saved.content == candidate.current_version.content
    assert saved.opening_hook == (outline.current_version.content.opening_hook if confirmed else "")
    if confirmed:
        assert outcome.adoption_detail["bound_outline"]["preserved_fields"] == (
            ["reader_promise"] if existing_author_brief else []
        )
        reviewed = projects.transition_chapter(
            chapter_id, TransitionChapterRequest(
                target_status=ChapterStatus.REVIEWING, expected_revision=saved.revision,
            ),
        )
        assert reviewed.status == ChapterStatus.REVIEWING
    assert productions.adopt_candidate(
        production_id=production.id, candidate_id=candidate.id, request=request,
    ).id == outcome.id
    legacy_request = request.model_dump(mode="json", exclude={"author_bound_outline_fill"})
    if not confirmed:
        legacy_request.pop("adopt_bound_outline")
    expected_digest = canonical_sha256({"candidate_id": candidate.id, "request": legacy_request})
    with database.connect() as connection:
        assert connection.execute(
            "SELECT request_sha256 FROM chapter_writing_outcomes WHERE id = ?", (outcome.id,),
        ).fetchone()[0] == expected_digest


def test_oversized_bound_outline_does_not_partially_adopt_or_truncate(tmp_path: Path) -> None:
    _database, projects, productions, *_rest, project_id, chapter_id = _system(
        tmp_path / "oversized-bound-outline.db"
    )
    production, _outline, candidate, chapter = _create_ready_candidate(
        projects, productions, project_id, chapter_id,
        outline_content=_complete_outline().model_copy(update={"ending_cliffhanger": "悬" * 301}),
    )
    before = productions.get_snapshot(production.id)
    with pytest.raises(ChapterProductionConflictError, match="bound_outline_field_too_long"):
        productions.adopt_candidate(
            production_id=production.id, candidate_id=candidate.id,
            request=AdoptCandidateRequest(
                expected_candidate_revision=0,
                expected_candidate_content_sha256=candidate.current_version.content_sha256,
                expected_chapter_revision=chapter.revision,
                expected_chapter_content_sha256=text_sha256(chapter.content),
                adopt_bound_outline=True, idempotency_key="too-long-bound-outline",
            ),
        )
    assert projects.get_chapter(chapter_id) == chapter
    assert productions.get_snapshot(production.id) == before


def test_fragment_merge_uses_code_points_order_hashes_and_preserves_source_locks(tmp_path: Path) -> None:
    _database, projects, productions, *_rest, project_id, chapter_id = _system(
        tmp_path / "fragment-merge.db"
    )
    production, outline, first, chapter = _create_ready_candidate(
        projects, productions, project_id, chapter_id, content="开场𠮷😀甲乙结尾",
    )
    second = productions.create_draft_candidate(
        production_id=production.id, outline_candidate_id=outline.id,
        expected_outline_revision=0,
        expected_outline_content_sha256=outline.current_version.content_sha256,
        content="另开头丙丁结尾", label="另一个候选", trace=_trace(CreativeContextPurpose.DRAFT),
    )
    productions.lock_selection(
        production_id=production.id, candidate_id=first.id,
        expected_candidate_revision=0,
        expected_candidate_content_sha256=first.current_version.content_sha256,
        selection=_selection(first.current_version.content, 4, 6),
    )
    before_first = productions.get_candidate(production.id, first.id)
    sources = [
        MergeSource(
            candidate_id=item.id, candidate_version_id=item.current_version.id,
            candidate_revision=0, candidate_content_sha256=item.current_version.content_sha256,
            start_char=start, end_char=end,
            selected_text_sha256=text_sha256(item.current_version.content[start:end]),
        )
        for item, start, end in ((second, 3, 5), (first, 2, 6))
    ]
    before = productions.get_snapshot(production.id)
    for update, code in (
        ({"selected_text_sha256": "0" * 64}, "selection_changed"),
        ({"end_char": 99}, "selection_out_of_bounds"),
        ({"candidate_revision": 99}, "candidate_changed"),
    ):
        with pytest.raises(ChapterProductionConflictError, match=code):
            productions.merge_candidates(
                production_id=production.id,
                request=MergeCandidatesRequest(sources=[sources[0].model_copy(update=update), sources[1]]),
            )
        assert productions.get_snapshot(production.id) == before
    merged = productions.merge_candidates(
        production_id=production.id,
        request=MergeCandidatesRequest(sources=sources, label="按作者顺序拼接片段"),
    )
    assert merged.current_version.content == "丙丁\n\n𠮷😀甲乙"
    assert productions.list_merge_sources(production.id, merged.id) == sources
    assert productions.get_candidate(production.id, first.id) == before_first
    assert projects.get_chapter(chapter_id) == chapter
    with pytest.raises(ChapterProductionConflictError, match="bound_outline_unavailable"):
        productions.adopt_candidate(
            production_id=production.id, candidate_id=merged.id,
            request=AdoptCandidateRequest(
                expected_candidate_revision=0,
                expected_candidate_content_sha256=merged.current_version.content_sha256,
                expected_chapter_revision=chapter.revision,
                expected_chapter_content_sha256=text_sha256(chapter.content),
                adopt_bound_outline=True, idempotency_key="merged-has-no-bound-outline",
            ),
        )
    assert projects.get_chapter(chapter_id) == chapter
    assert productions.get_candidate(production.id, merged.id).state.value == "available"


@pytest.mark.parametrize("author_fill", [False, True])
def test_bound_outline_adoption_rolls_back_all_writes_on_late_transaction_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, author_fill: bool,
) -> None:
    database, projects, productions, *_rest, project_id, chapter_id = _system(
        tmp_path / "bound-outline-rollback.db"
    )
    production, _outline, candidate, chapter = _create_ready_candidate(
        projects, productions, project_id, chapter_id,
    )
    before = productions.get_snapshot(production.id)
    with database.connect() as connection:
        version_count = connection.execute("SELECT COUNT(*) FROM chapter_versions").fetchone()[0]

    def fail_after_outcome_insert(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("simulated late transaction failure")

    monkeypatch.setattr(productions, "_transition", fail_after_outcome_insert)
    with pytest.raises(RuntimeError, match="simulated late transaction failure"):
        productions.adopt_candidate(
            production_id=production.id, candidate_id=candidate.id,
            request=AdoptCandidateRequest(
                expected_candidate_revision=0,
                expected_candidate_content_sha256=candidate.current_version.content_sha256,
                expected_chapter_revision=chapter.revision,
                expected_chapter_content_sha256=text_sha256(chapter.content),
                adopt_bound_outline=True, idempotency_key="rollback-bound-outline",
                author_bound_outline_fill=(
                    AuthorBoundOutlineFill(ending_cliffhanger="作者填写的最终悬念")
                    if author_fill else None
                ),
            ),
        )
    assert projects.get_chapter(chapter_id) == chapter
    assert productions.get_snapshot(production.id) == before
    with database.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM chapter_versions").fetchone()[0] == version_count


@pytest.mark.parametrize("value", ["", " \n\t", "悬" * 301, 123, None, "悬\x00念"])
def test_author_bound_outline_fill_rejects_invalid_text(value: object) -> None:
    with pytest.raises(ValidationError):
        AuthorBoundOutlineFill.model_validate({"ending_cliffhanger": value})
    with pytest.raises(ValidationError):
        AuthorBoundOutlineFill.model_validate({"unexpected_field": "不能越过白名单"})


def test_author_bound_outline_fill_requires_explicit_whole_adoption() -> None:
    base = {
        "expected_candidate_revision": 0, "expected_candidate_content_sha256": "a" * 64,
        "expected_chapter_revision": 0, "expected_chapter_content_sha256": "b" * 64,
        "idempotency_key": "author-fill-guard",
        "author_bound_outline_fill": {"ending_cliffhanger": " 作者精简的悬念 "},
    }
    for update in ({}, {"mode": "partial", "adopt_bound_outline": True}):
        with pytest.raises(ValidationError):
            AdoptCandidateRequest.model_validate({**base, **update})
    request = AdoptCandidateRequest.model_validate({**base, "adopt_bound_outline": True})
    assert request.author_bound_outline_fill is not None
    assert request.author_bound_outline_fill.ending_cliffhanger == "作者精简的悬念"
    assert AuthorBoundOutlineFill(ending_cliffhanger="😀" * 300).ending_cliffhanger == "😀" * 300


@pytest.mark.parametrize("source_ending", ["", "悬" * 301])
def test_author_bound_outline_fill_adopts_atomically_and_keeps_source_lineage(
    tmp_path: Path, source_ending: str,
) -> None:
    _database, projects, productions, *_rest, project_id, chapter_id = _system(tmp_path / "author-fill.db")
    production, outline, candidate, chapter = _create_ready_candidate(
        projects, productions, project_id, chapter_id,
        outline_content=_complete_outline().model_copy(update={"ending_cliffhanger": source_ending}),
    )
    request = AdoptCandidateRequest(
        expected_candidate_revision=0,
        expected_candidate_content_sha256=candidate.current_version.content_sha256,
        expected_chapter_revision=chapter.revision,
        expected_chapter_content_sha256=text_sha256(chapter.content),
        adopt_bound_outline=True, idempotency_key="author-fill-adopt",
        author_bound_outline_fill=AuthorBoundOutlineFill(ending_cliffhanger="😀" * 300),
    )
    outcome = productions.adopt_candidate(production_id=production.id, candidate_id=candidate.id, request=request)
    saved = projects.get_chapter(chapter_id)
    assert saved.content == candidate.current_version.content
    assert saved.revision == chapter.revision + 1
    assert saved.ending_cliffhanger == "😀" * 300
    assert saved.opening_hook == outline.current_version.content.opening_hook
    assert productions.get_bound_outline(production.id, candidate.id) == outline.current_version
    assert outcome.source_outline_version_id == outline.current_version.id
    assert outcome.source_outline_content_sha256 == outline.current_version.content_sha256
    detail = outcome.adoption_detail["bound_outline"]
    assert detail["outline_version_id"] == outline.current_version.id
    assert detail["author_filled_fields"] == ["ending_cliffhanger"]
    assert detail["author_fill"] == {"ending_cliffhanger": "😀" * 300}
    assert productions.adopt_candidate(production_id=production.id, candidate_id=candidate.id, request=request).id == outcome.id
    with pytest.raises(ChapterProductionConflictError, match="idempotency_key_reused"):
        productions.adopt_candidate(
            production_id=production.id, candidate_id=candidate.id,
            request=request.model_copy(update={
                "author_bound_outline_fill": AuthorBoundOutlineFill(ending_cliffhanger="另一个结局"),
            }),
        )
    assert projects.transition_chapter(
        chapter_id, TransitionChapterRequest(target_status=ChapterStatus.REVIEWING, expected_revision=saved.revision),
    ).status == ChapterStatus.REVIEWING


def test_author_bound_outline_fill_cannot_overwrite_existing_author_field(tmp_path: Path) -> None:
    _database, projects, productions, *_rest, project_id, chapter_id = _system(tmp_path / "author-fill-overwrite.db")
    projects.update_chapter_brief(chapter_id, UpdateChapterBriefRequest(
        expected_revision=0, reader_promise="作者原本的承诺",
        opening_hook="", state_change="", ending_cliffhanger="",
    ))
    production, _outline, candidate, chapter = _create_ready_candidate(projects, productions, project_id, chapter_id)
    before = productions.get_snapshot(production.id)
    with pytest.raises(ChapterProductionConflictError, match="bound_outline_author_overwrite"):
        productions.adopt_candidate(
            production_id=production.id, candidate_id=candidate.id,
            request=AdoptCandidateRequest(
                expected_candidate_revision=0,
                expected_candidate_content_sha256=candidate.current_version.content_sha256,
                expected_chapter_revision=chapter.revision,
                expected_chapter_content_sha256=text_sha256(chapter.content),
                adopt_bound_outline=True, idempotency_key="cannot-replace-author",
                author_bound_outline_fill=AuthorBoundOutlineFill(
                    reader_promise="不应覆盖", ending_cliffhanger="其他空项也不应部分写入",
                ),
            ),
        )
    assert projects.get_chapter(chapter_id) == chapter
    assert productions.get_snapshot(production.id) == before


def test_api_author_bound_outline_fill_validates_and_reports_existing_field_conflict(tmp_path: Path) -> None:
    database_path = tmp_path / "author-fill-api.db"
    _database, projects, productions, *_rest, project_id, chapter_id = _system(database_path)
    projects.update_chapter_brief(chapter_id, UpdateChapterBriefRequest(
        expected_revision=0, reader_promise="保留作者承诺",
        opening_hook="", state_change="", ending_cliffhanger="",
    ))
    production, _outline, candidate, chapter = _create_ready_candidate(projects, productions, project_id, chapter_id)
    body = {
        "expected_candidate_revision": 0,
        "expected_candidate_content_sha256": candidate.current_version.content_sha256,
        "expected_chapter_revision": chapter.revision,
        "expected_chapter_content_sha256": text_sha256(chapter.content),
        "adopt_bound_outline": True, "idempotency_key": "api-author-fill",
    }
    url = f"/api/chapter-productions/{production.id}/candidates/{candidate.id}/adopt"
    before = productions.get_snapshot(production.id)
    with TestClient(create_app(database_path, defer_job_runtime=True)) as client:
        for fill in ({"ending_cliffhanger": " \n"}, {"ending_cliffhanger": "悬" * 301}, {"unknown": "不能混入"}):
            assert client.post(url, json={**body, "author_bound_outline_fill": fill}).status_code == 422
        refused = client.post(url, json={
            **body, "author_bound_outline_fill": {"reader_promise": "试图覆盖作者内容"},
        })
        assert refused.status_code == 409
        assert refused.json()["detail"]["code"] == "bound_outline_author_overwrite"
        assert "不能" in refused.json()["detail"]["message"]
        assert projects.get_chapter(chapter_id) == chapter
        assert productions.get_snapshot(production.id) == before
        adopted = client.post(url, json={
            **body, "author_bound_outline_fill": {"ending_cliffhanger": "作者精简的悬念"},
        })
        assert adopted.status_code == 200, adopted.text
        assert adopted.json()["adoption_detail"]["bound_outline"]["author_filled_fields"] == ["ending_cliffhanger"]
        assert projects.get_chapter(chapter_id).reader_promise == chapter.reader_promise
        assert projects.get_chapter(chapter_id).ending_cliffhanger == "作者精简的悬念"


def test_candidate_review_groups_only_the_target_pair(tmp_path: Path) -> None:
    _, projects, productions, service, runtime, _, pid, cid = _system(tmp_path / "pair.db")
    brief = _complete_outline().model_dump(exclude={"scene_beats", "title"})
    projects.update_chapter_brief(cid, UpdateChapterBriefRequest(
        **brief, title="旧厂", expected_revision=0,
    ))
    for number in range(2, 5):
        projects.create_chapter(pid, CreateChapterRequest(
            **brief, title=f"追单{number}", expected_last_chapter_number=number - 1,
        ))
    production, _, candidate, _ = _create_ready_candidate(projects, productions, pid, cid)
    request = ReviewCandidateRequest(
        expected_candidate_revision=candidate.current_version.revision,
        expected_candidate_content_sha256=candidate.current_version.content_sha256,
    )
    preview = service.preview_review(production.id, candidate.id, request)
    job = service.submit_review(production.id, candidate.id, SubmitReviewJobRequest(
        **request.model_dump(), context_packet_id=preview.context_packet_id,
        context_packet_sha256=preview.context_packet_sha256,
    ))
    assert runtime.run_once()
    review = service.get_review_result(production.id, candidate.id, job.id)
    local, = [item for item in review.findings if item.dimension in LOCAL_REVIEW_DIMENSIONS]
    assert all(text in local.summary for text in (
        "第 1 章", "旧厂", "第 2 章", "追单2", "读者承诺", "开篇钩子", "情绪回报", "章尾悬念",
    ))
    assert "追单3" not in local.summary and local.summary.count("。") >= 2
    assert local.suggestion


def test_unpriced_loopback_profile_needs_cost_confirmation(tmp_path: Path) -> None:
    _, projects, productions, service, _, _, pid, cid = _system(tmp_path / "pricing.db")
    production, _, candidate, _ = _create_ready_candidate(projects, productions, pid, cid)
    profile = service.profiles.create_profile(CreateModelProfileRequest(
        name="未定价线路", provider=ProviderKind.OPENAI_COMPATIBLE,
        base_url="http://127.0.0.1:11434/v1", model="fixture",
    ))
    service.adapter = None
    service.manager.activate_profile(profile, "fixture", key_source="session")
    request = ReviewCandidateRequest(
        expected_candidate_revision=candidate.current_version.revision,
        expected_candidate_content_sha256=candidate.current_version.content_sha256,
    )
    preview = service.preview_review(production.id, candidate.id, request)
    assert preview.estimated_cost_microusd is None
    with pytest.raises(ChapterProductionRequestError, match="unknown_cost_not_confirmed"):
        service.submit_review(production.id, candidate.id, SubmitReviewJobRequest(
            **request.model_dump(), context_packet_id=preview.context_packet_id,
            context_packet_sha256=preview.context_packet_sha256,
        ))


def test_candidate_review_uses_five_compatible_calls_and_two_local_rules(tmp_path: Path) -> None:
    db, projects, productions, service, runtime, _, pid, cid = _system(tmp_path / "review.db")
    later = projects.create_chapter(pid, CreateChapterRequest(expected_last_chapter_number=1))
    with db.connect() as connection:
        connection.execute(
            "INSERT INTO story_facts VALUES ('later', ?, ?, 'state_change', '父亲收到了订单', ?)",
            (pid, later.id, later.updated_at),
        )
    production, _, candidate, _ = _create_ready_candidate(
        projects, productions, pid, cid, content="父亲收到了订单。"
    )
    profile = service.profiles.create_profile(
        CreateModelProfileRequest(
            name="默认线路",
            provider=ProviderKind.OPENAI_COMPATIBLE,
            base_url="https://provider.test/v1",
            model="compatible-test",
            input_cost_microusd_per_million=1_000_000,
            output_cost_microusd_per_million=2_000_000,
        )
    )
    service.adapter = None
    service.manager.activate_profile(profile, "fixture", key_source="session")
    gateway = service.manager.gateway()
    assert isinstance(gateway, OpenAiGateway)
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        calls.append(json.loads(request.content)["messages"][0]["content"])
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl_fixture",
                "object": "chat.completion",
                "created": 1,
                "model": profile.model,
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": '{"findings":[]}'},
                    }
                ],
            },
        )

    gateway.adapter.client = openai_client(handler)
    request = ReviewCandidateRequest(
        expected_candidate_revision=candidate.current_version.revision,
        expected_candidate_content_sha256=candidate.current_version.content_sha256,
    )
    preview = service.preview_review(production.id, candidate.id, request)
    job = service.submit_review(
        production.id,
        candidate.id,
        SubmitReviewJobRequest(
            **request.model_dump(),
            context_packet_id=preview.context_packet_id,
            context_packet_sha256=preview.context_packet_sha256,
            confirm_external_processing=True,
            confirm_unknown_cost=True,
            max_estimated_cost_microusd=1_000_000,
        ),
    )
    assert runtime.run_once()
    detail = service.jobs.get_job_detail(job.id)
    assert detail.state == JobState.SUCCEEDED, detail.error_message
    assert preview.estimated_calls == job.estimated_calls == len(calls) == len(detail.attempts) == 5
    assert detail.completed_calls == 5
    assert detail.progress_current == detail.progress_total == 7
    assert all(
        any(REVIEW_INSTRUCTIONS[d] in call for call in calls) for d in EXTERNAL_REVIEW_DIMENSIONS
    )
    for dimension in LOCAL_REVIEW_DIMENSIONS:
        assert service.jobs.find_artifact(job.id, f"review:{dimension.value}").provider == "local"
    result = service.get_review_result(production.id, candidate.id, job.id)
    assert any("章尾拉力" in item.summary for item in result.findings)
    assert any("提前使用了后续章节" in item.summary for item in result.findings)
    assert (
        preview.estimated_input_tokens
        == service.contexts.get_packet(preview.context_packet_id).used_tokens * 5
    )
    assert preview.estimated_output_tokens == 6_000
    assert preview.estimated_cost_microusd == preview.estimated_input_tokens + 12_000
    assert "5 次" in preview.content_scope
    assert projects.get_workspace(pid).chapters[0].content == ""


def test_chapter_local_processing_failure_is_safe_and_retryable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, projects, productions, service, runtime, adapter, pid, cid = _system(tmp_path / "local.db")
    production, _, _, _ = _create_ready_candidate(projects, productions, pid, cid)
    preview = service.preview_outline(production.id, GenerateOutlineRequest())
    job = service.submit_outline(
        production.id,
        SubmitOutlineJobRequest(
            context_packet_id=preview.context_packet_id,
            context_packet_sha256=preview.context_packet_sha256,
        ),
    )

    def broken(_: OutlineGenerationInput) -> None:
        raise KeyError("internal_key")

    with monkeypatch.context() as patch:
        patch.setattr(adapter, "propose_outline", broken)
        assert runtime.run_once()
    failed = service.jobs.get_job(job.id)
    assert failed.state == JobState.FAILED
    assert failed.error_code == "local_processing_failed"
    assert "本地处理失败" in failed.error_message and "internal_key" not in failed.error_message
    service.jobs.retry_job(job.id)
    assert runtime.run_once()
    assert service.jobs.get_job(job.id).state == JobState.SUCCEEDED
