from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.ai import AiGateway, AiNotConfiguredError, AiProviderError, consume_ai_call_metrics
from app.context.compiler import estimate_tokens
from app.creative_safety import CreativeSafetyProvenance
from app.jobs.models import AttemptState, Job, JobKind
from app.jobs.runtime import JobExecutionContext, JobExecutionError
from app.models import ChapterStatus, StoryEntityKind
from app.repository import NotFoundError, OriginalityGateBlockedError
from app.review.service import ReviewService, estimated_cost

from .models import (
    SHA256_PATTERN,
    CanonDeltaCandidateDraft,
    CanonKind,
    CanonReconciliationSnapshot,
    TimelineEventPayload,
)
from .reading_output import (
    OUTPUT_TOKENS,
    READING_INSTRUCTIONS,
    READING_WORKFLOW,
    ReadingOutput,
    VerifiedReading,
    verify_reading,
)
from .repository import (
    CanonReconciliationNotFoundError,
    CanonReconciliationRepository,
    CanonReconciliationStaleError,
    canonical_json,
    canonical_sha256,
    text_sha256,
)
from .service import record_conflicts


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=0)


class ReadingRequest(PreviewRequest):
    confirm_external_processing: Literal[True]
    preview_sha256: str = Field(pattern=SHA256_PATTERN)
    reread: bool = False
    protected_ids: list[str] = Field(default_factory=list, max_length=120)


class ReadingInput(ReadingRequest):
    reconciliation_id: str
    content_sha256: str
    input_sha256: str
    creative_safety: CreativeSafetyProvenance | None


class ReadingPreview(BaseModel):
    profile_name: str
    model: str
    character_count: int
    entity_count: int
    thread_count: int
    estimated_cost_microusd: int | None
    preview_sha256: str
    has_result: bool


@dataclass(frozen=True)
class _Plan:
    snapshot: CanonReconciliationSnapshot
    context: str
    body: str
    characters: list[str]
    gateway: AiGateway
    safety: CreativeSafetyProvenance | None
    content_sha256: str
    input_sha256: str
    preview: ReadingPreview
    previous: Job | None


def _same_fact(a: CanonDeltaCandidateDraft, b: CanonDeltaCandidateDraft, body: str) -> bool:
    local_event = a.evidence.source == "local" and a.kind == CanonKind.TIMELINE_EVENT
    if a.kind != b.kind and not local_event:
        return False
    # A repeated sentence need not have the same offsets. Compare the actual
    # quotation before comparing offsets of distinct clauses in one sentence.
    x, y = a.evidence, b.evidence
    if x.excerpt in y.excerpt or y.excerpt in x.excerpt:
        return True
    gap = body[min(x.end_char, y.end_char) - 1:max(x.start_char, y.start_char)]
    if not any(mark in gap for mark in "。！？!?；;\n\r"):
        return True
    if a.kind != b.kind or a.subject_key.casefold() != b.subject_key.casefold():
        return False
    left, right = a.payload.model_dump(), b.payload.model_dump()
    for field in ("state", "relation_type", "location", "knowledge", "status", "rank", "title"):
        if field in left:
            return str(left[field]).strip(" 。！？").casefold() == str(
                right[field]
            ).strip(" 。！？").casefold()
    return left == right


class CanonReadingService:
    def __init__(
        self, reconciliations: CanonReconciliationRepository, reviews: ReviewService,
    ) -> None:
        self.reconciliations = reconciliations
        self.reviews = reviews
        self.jobs = reviews.jobs

    def _plan(
        self, project_id: str, reconciliation_id: str,
        expected_safety: CreativeSafetyProvenance | None = None,
    ) -> _Plan:
        current = self.reconciliations.get_reconciliation(reconciliation_id)
        if current.project_id != project_id:
            raise CanonReconciliationNotFoundError(reconciliation_id)
        snapshot = self.reconciliations.get_latest_snapshot(
            project_id=project_id, chapter_id=current.chapter_id,
        )
        approval = snapshot.approval
        current = snapshot.reconciliation
        workspace = self.reviews.repository.get_workspace(project_id)
        chapter = next((c for c in workspace.chapters if c.id == current.chapter_id), None)
        if (
            current.id != reconciliation_id or current.state not in {"ready", "decided"}
            or chapter is None or chapter.status != ChapterStatus.APPROVED
            or chapter.revision != approval.chapter_revision
            or text_sha256(chapter.content) != approval.chapter_content_sha256
        ):
            raise CanonReconciliationStaleError(reconciliation_id)
        with self.reconciliations.database.connect() as connection:
            version = connection.execute(
                "SELECT content FROM chapter_versions WHERE id = ? AND chapter_id = ? "
                "AND source = 'approval' AND is_candidate = 0",
                (approval.chapter_version_id, approval.chapter_id),
            ).fetchone()
        if not version or version["content"] != chapter.content:
            raise CanonReconciliationStaleError(reconciliation_id)
        safety = self.reviews.repository.require_creative_safety(project_id, expected_safety)
        profile, name, provider, model = self.reviews.preview_profile(True)
        gateway = self.reviews.manager.gateway_for(profile.id if profile else None)
        status = gateway.status()
        if (
            not status.configured or status.model != model or status.provider.value != provider
            or status.profile_id != (profile.id if profile else None)
        ):
            raise AiNotConfiguredError
        entities = sorted(
            (e.kind.value, e.name, e.current_state) for e in workspace.story_entities
        )
        threads = sorted((t.title, t.status.value) for t in workspace.story_threads)
        context = canonical_json({
            "chapter": chapter.content,
            "entities": [{"kind": k, "name": n, "state": s} for k, n, s in entities],
            "threads": [{"title": t, "status": s} for t, s in threads],
        })
        schema = ReadingOutput.model_json_schema()
        tokens = estimate_tokens(READING_INSTRUCTIONS + canonical_json(schema) + context)
        cost = estimated_cost(
            tokens, OUTPUT_TOKENS, profile.input_cost_microusd_per_million if profile else None,
            profile.output_cost_microusd_per_million if profile else None,
        )
        # Consent covers prices, route and safety too. Updating a price or
        # restoring a project must not discard a result for identical content.
        content_sha256 = canonical_sha256({
            "context": context, "instructions": READING_INSTRUCTIONS, "schema": schema,
            "output_limit": OUTPUT_TOKENS,
        })
        fingerprint = canonical_sha256({
            "content": content_sha256, "profile": profile.model_dump() if profile else None,
            "provider": provider, "model": model, "profile_name": name,
            "safety": safety.model_dump() if safety else None, "cost": cost,
        })
        with self.reconciliations.database.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM jobs WHERE parent_job_id = ? AND project_id = ? AND workflow = ?
                  AND json_extract(input_json, '$.content_sha256') = ?
                ORDER BY created_at DESC, id DESC
                """, (current.job_id, project_id, READING_WORKFLOW, content_sha256),
            ).fetchall()
        previous = Job.model_validate(dict(rows[0])) if rows else None
        preview = ReadingPreview(
            profile_name=name, model=model, estimated_cost_microusd=cost,
            # Match WorkspaceShell's non-whitespace JavaScript string length.
            character_count=len("".join(chapter.content.replace("\ufeff", "").split()).encode(
                "utf-16-le"
            )) // 2,
            entity_count=len(entities),
            thread_count=len(threads), has_result=any(r["state"] == "succeeded" for r in rows),
            preview_sha256=canonical_sha256({
                "id": current.id, "revision": current.revision, "input": fingerprint,
                "previous": previous.id if previous else None,
                "state": previous.state if previous else None,
                "completed": previous.completed_at if previous else None,
            }),
        )
        return _Plan(
            snapshot, context, chapter.content,
            [n for k, n, _ in entities if k == StoryEntityKind.CHARACTER],
            gateway, safety, content_sha256, fingerprint, preview, previous,
        )

    def preview(
        self, project_id: str, reconciliation_id: str, request: PreviewRequest,
    ) -> ReadingPreview:
        plan = self._plan(project_id, reconciliation_id)
        if plan.snapshot.reconciliation.revision != request.expected_revision:
            raise CanonReconciliationStaleError(reconciliation_id)
        return plan.preview

    def submit(self, project_id: str, reconciliation_id: str, request: ReadingRequest) -> Job:
        plan = self._plan(project_id, reconciliation_id)
        current, previous = plan.snapshot.reconciliation, plan.previous
        last = self.jobs.load_input(previous.id) if previous else {}
        if previous and (
            previous.state in {"queued", "running", "pause_requested"}
            or previous.state == "succeeded" and (
                not request.reread or last.get("preview_sha256") == request.preview_sha256
            )
        ):
            if request.preview_sha256 not in (
                plan.preview.preview_sha256, last.get("preview_sha256"),
            ):
                raise CanonReconciliationStaleError(current.id)
            return previous
        if (
            current.revision != request.expected_revision
            or plan.preview.preview_sha256 != request.preview_sha256
            or request.reread != plan.preview.has_result
            or not set(request.protected_ids).issubset(
                c.id for c in plan.snapshot.canon_candidates if c.state in {"candidate", "skipped"}
            )
        ):
            raise CanonReconciliationStaleError(reconciliation_id)
        if (
            previous and previous.state in {"failed", "interrupted", "cancelled"}
            and previous.error_code != "restored_requires_resubmission"
        ):
            task_input = ReadingInput.model_validate(last)
            if (
                task_input.expected_revision == current.revision
                and task_input.input_sha256 == plan.input_sha256
                and set(task_input.protected_ids) == set(request.protected_ids)
            ):
                return self.jobs.retry_job(previous.id, confirmed_reading=True)
        task = ReadingInput(
            **request.model_dump(), reconciliation_id=current.id,
            input_sha256=plan.input_sha256, content_sha256=plan.content_sha256,
            creative_safety=plan.safety,
        )
        status = plan.gateway.status()
        job, _ = self.jobs.create_job(
            project_id=project_id, chapter_id=current.chapter_id, parent_job_id=current.job_id,
            kind=JobKind.REVIEW, workflow=READING_WORKFLOW,
            idempotency_key=f"canon-reading:{request.preview_sha256}",
            input_payload=task.model_dump(mode="json"), provider=status.provider.value,
            provider_profile_id=status.profile_id, model=status.model,
            estimated_calls=1, progress_total=2,
        )
        return job

    def handle(self, context: JobExecutionContext, job: Job) -> None:
        if job.progress_current == 2:
            return  # Candidates and this checkpoint were committed together.
        task = ReadingInput.model_validate(self.jobs.load_input(job.id))
        try:
            plan = self._plan(job.project_id, task.reconciliation_id, task.creative_safety)
            current = plan.snapshot.reconciliation
            if (
                job.parent_job_id != current.job_id or job.chapter_id != current.chapter_id
                or task.expected_revision != current.revision
                or task.input_sha256 != plan.input_sha256
                or plan.safety != task.creative_safety
            ):
                raise CanonReconciliationStaleError(current.id)
            context.checkpoint()
            artifact = self.jobs.find_artifact(job.id, "verified_reading")
            if artifact is None:
                self.jobs.update_progress(job.id, current=0, total=2, step="正在通读本章定稿")
                result = self._read(plan, job)
                self.jobs.put_artifact(
                    job.id, kind="canon_reading", artifact_key="verified_reading",
                    payload=result.model_dump_json(), content_type="application/json",
                    metadata=result.model_dump(exclude={"candidates"}),
                    provider=job.provider, model=job.model, provider_profile_id=job.provider_profile_id,
                )
            else:
                result = VerifiedReading.model_validate_json(artifact.payload)
            context.checkpoint()
            self.jobs.update_progress(job.id, current=1, total=2, step="正在核对原文并合并候选")
            self.reviews.repository.require_creative_safety(job.project_id, task.creative_safety)
            self._merge(plan, result, job, task.protected_ids)
        except (CanonReconciliationStaleError, CanonReconciliationNotFoundError, NotFoundError) as e:
            raise JobExecutionError(
                "reading_changed", "定稿、候选或发送内容已变化，请刷新后重新确认",
            ) from e
        except OriginalityGateBlockedError as e:
            raise JobExecutionError("creative_safety_changed", "请先完成当前蓝图原创性检查") from e
        except AiNotConfiguredError as e:
            raise JobExecutionError("provider_unavailable", "请先连接审校模型，再重新确认") from e

    def _read(self, plan: _Plan, job: Job) -> VerifiedReading:
        attempt = self.jobs.start_attempt(
            job.id, provider=job.provider, provider_profile_id=job.provider_profile_id,
            model=job.model,
        )
        try:
            output = plan.gateway.read_chapter_facts(plan.context)
        except (AiProviderError, TimeoutError) as error:
            metrics = consume_ai_call_metrics(plan.gateway)
            if isinstance(error, TimeoutError):
                code, message = "timeout", "模型服务超时，请稍后重试"
            else:
                code, message = error.category.value, error.safe_message
            self.jobs.finish_attempt(
                attempt.id, AttemptState.FAILED, error_code=code, error_message=message,
                duration_ms=error.duration_ms if isinstance(error, AiProviderError) else None,
                input_tokens=metrics.usage.input_tokens if metrics else None,
                output_tokens=metrics.usage.output_tokens if metrics else None,
                estimated_cost_microusd=metrics.estimated_cost_microusd if metrics else None,
            )
            raise JobExecutionError(code, message) from error
        metrics = consume_ai_call_metrics(plan.gateway)
        self.jobs.finish_attempt(
            attempt.id, AttemptState.SUCCEEDED,
            input_tokens=metrics.usage.input_tokens if metrics else None,
            output_tokens=metrics.usage.output_tokens if metrics else None,
            duration_ms=metrics.duration_ms if metrics else None,
            estimated_cost_microusd=metrics.estimated_cost_microusd if metrics else None,
        )
        return verify_reading(output, plan.snapshot.approval, plan.body, plan.characters)

    def _merge(
        self, plan: _Plan, result: VerifiedReading,
        job: Job, protected_ids: list[str],
    ) -> None:
        snapshot = plan.snapshot
        records = {
            (r.kind, r.subject_key.casefold()): r
            for r in self.reconciliations.list_canon_records(job.project_id)
        }
        remove: set[str] = set()
        additions: list[CanonDeltaCandidateDraft] = []
        added_keys: set[tuple[CanonKind, str]] = set()
        for draft in result.candidates:
            duplicates = [c for c in snapshot.canon_candidates if _same_fact(c, draft, plan.body)]
            if any(c.state != "candidate" or c.id in protected_ids for c in duplicates):
                continue
            if any(_same_fact(c, draft, plan.body) for c in additions):
                continue
            # Two distinct changes to one ledger key cannot both overwrite the
            # same revision. Keep the separate occurrence on the novel timeline.
            key = (draft.kind, draft.subject_key.casefold())
            if key in added_keys or any(
                c.state in {"candidate", "skipped"} and c not in duplicates and c.id not in remove
                and (c.kind, c.subject_key.casefold()) == key for c in snapshot.canon_candidates
            ):
                draft = draft.model_copy(update={
                    "kind": CanonKind.TIMELINE_EVENT, "subject_key": draft.summary,
                    "payload": TimelineEventPayload(title=draft.summary, summary=draft.summary),
                })
                key = (draft.kind, draft.subject_key.casefold())
                if key in added_keys or any(
                    _same_fact(c, draft, plan.body) for c in [*snapshot.canon_candidates, *additions]
                ):
                    continue
            next_remove = remove.union(c.id for c in duplicates)
            if len(snapshot.canon_candidates) - len(next_remove) + len(additions) >= 120:
                continue
            remove = next_remove
            added_keys.add(key)
            record = records.get(key)
            draft.conflicts = record_conflicts(record, draft.payload.model_dump(mode="json"))
            additions.append(draft)
        self.reconciliations.revise_candidates(snapshot, additions, remove, reading_job=job)
