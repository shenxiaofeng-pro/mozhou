import json
from collections.abc import Callable
from hashlib import sha256
from uuid import NAMESPACE_URL, uuid5

from pydantic import BaseModel, Field

from app.ai import (
    AiGateway,
    AiGatewayManager,
    AiNotConfiguredError,
    AiProviderError,
    consume_ai_call_metrics,
    require_compiled_context_gateway,
)
from app.context import (
    ContextCompiler,
    ContextPacket,
    ContextPacketNotFoundError,
    ContextRepository,
    ContextTaskType,
    CreativeContextBlockedError,
    CreativeContextChangedError,
    CreativeContextCompileRequest,
    CreativeContextPurpose,
    CreativeContextService,
    CreativeContextSubject,
    CreativeContextSubjectKind,
)
from app.context.compiler import estimate_tokens
from app.context.plan_repository import PlanRebaseRepository
from app.creative_safety import CreativeSafetyProvenance
from app.director.repository import (
    DirectorNotFoundError,
    DirectorRepository,
    InvalidDirectorChangeError,
)
from app.director.rules import regeneration_impact
from app.jobs.models import AttemptState, ChunkState, Job, JobKind
from app.jobs.repository import JobNotFoundError, JobRepository
from app.jobs.runtime import JobExecutionContext, JobExecutionError
from app.models import (
    AiChapterBriefProposal,
    AiStatus,
    ApplyDirectorProposalRequest,
    BookBlueprint,
    BookBlueprintField,
    Chapter,
    ChapterStatus,
    DirectorChapterPipelineRequest,
    DirectorChapterPipelineResult,
    DirectorExpansionDraft,
    DirectorExpansionProposal,
    DirectorExpansionRequest,
    DirectorFieldDraft,
    DirectorFieldProposal,
    DirectorFieldRegenerationRequest,
    DirectorOutboundPreview,
    DirectorPipelineStage,
    DirectorPlanningSnapshot,
    DirectorPreReview,
    DirectorPreReviewFinding,
    DirectorStartupCandidate,
    DirectorStartupDraftSet,
    DirectorStartupProposalSet,
    DirectorStartupRequest,
    DirectorWorkflow,
    OriginalityStatus,
    ReferenceApplicationLifecycleState,
    SelectDirectorCandidateRequest,
    TopicDecisionVersion,
    Workspace,
)
from app.providers import (
    AiErrorCategory,
    AiTaskType,
    ModelProfile,
    ModelProfileNotFoundError,
    ModelProfileRepository,
)
from app.repository import (
    InvalidChapterStateError,
    OriginalityGateBlockedError,
    ProjectRepository,
    StaleRevisionError,
)
from app.topic_decisions import (
    StaleTopicDecisionError,
    TopicDecisionNotConfirmedError,
    TopicDecisionService,
)

DIRECTOR_PROMPT_VERSION = "book-director-v2"


def _canonical_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _estimated_cost(
    input_tokens: int,
    output_tokens: int,
    calls: int,
    input_rate: int | None,
    output_rate: int | None,
) -> int | None:
    if input_rate is None or output_rate is None:
        return None
    return (input_tokens * input_rate * calls + output_tokens * output_rate + 999_999) // 1_000_000


class DirectorJobInput(BaseModel):
    workflow: DirectorWorkflow
    project_id: str
    prompt_version: str
    request: dict[str, object]
    topic_decision_revision: int | None = None
    topic_content_sha256: str | None = None
    creative_safety: CreativeSafetyProvenance | None = None
    context_packet_id: str | None = None
    context_packet_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    context_compiler_version: str | None = None
    context_dependency_fingerprint_sha256: str | None = Field(
        default=None,
        pattern=r"^[0-9a-f]{64}$",
    )


class DirectorService:
    def __init__(
        self,
        repository: ProjectRepository,
        director: DirectorRepository,
        jobs: JobRepository,
        manager: AiGatewayManager,
        profiles: ModelProfileRepository | None = None,
        contexts: ContextRepository | None = None,
        compiler: ContextCompiler | None = None,
        creative_context: CreativeContextService | None = None,
        plan_rebase: PlanRebaseRepository | None = None,
    ) -> None:
        self.repository = repository
        self.director = director
        self.jobs = jobs
        self.manager = manager
        self.profiles = profiles
        self.contexts = contexts or ContextRepository(repository.database)
        self.compiler = compiler or ContextCompiler()
        self.creative_context = creative_context or CreativeContextService(
            repository,
            self.contexts,
            compiler=self.compiler,
        )
        self.plan_rebase = plan_rebase
        self.topics = TopicDecisionService(repository.database, jobs, manager, profiles)

    def preview_startup(
        self,
        project_id: str,
        request: DirectorStartupRequest,
    ) -> DirectorOutboundPreview:
        workspace = self._load_workspace(project_id)
        topic = self._startup_topic_version(project_id, request)
        packet = self._compile_director_packet(
            workspace,
            CreativeContextPurpose.STARTUP,
            author_intent=(
                topic.content.premise if topic is not None else request.idea
            ),
            reality_anchor=(
                topic.content.reality_anchor if topic is not None else request.reality_anchor
            ),
            candidate_count=request.candidate_count,
        )
        return self._preview(
            DirectorWorkflow.STARTUP,
            packet,
            output_tokens=4_000,
            calls=1,
            data_types=self._startup_data_types(topic),
            content_scope=f"生成 {request.candidate_count} 个开书方向；不写正文",
        )

    def submit_startup(self, project_id: str, request: DirectorStartupRequest) -> Job:
        if not request.confirm_external_processing:
            raise ValueError("external_processing_not_confirmed")
        topic = self._startup_topic_version(project_id, request)
        preview = self.preview_startup(project_id, request)
        self._check_cost_limit(preview, request.max_estimated_cost_microusd)
        return self._create_job(
            project_id,
            DirectorWorkflow.STARTUP,
            request.model_dump(mode="json"),
            preview,
            topic_decision_revision=topic.revision if topic is not None else None,
            topic_content_sha256=topic.content_sha256 if topic is not None else None,
            context_packet=self._preview_packet(preview),
        )

    def get_startup_result(self, job_id: str) -> DirectorStartupProposalSet:
        self._require_workflow(job_id, DirectorWorkflow.STARTUP)
        artifact = self.jobs.find_artifact(job_id, "director_startup")
        if artifact is None:
            raise ValueError("startup_result_unavailable")
        return DirectorStartupProposalSet.model_validate_json(artifact.payload)

    def select_startup_candidate(
        self,
        project_id: str,
        request: SelectDirectorCandidateRequest,
    ) -> BookBlueprint:
        job = self._require_workflow(request.job_id, DirectorWorkflow.STARTUP)
        task_input = DirectorJobInput.model_validate(self.jobs.load_input(job.id))
        if job.project_id != project_id or task_input.project_id != project_id:
            raise DirectorNotFoundError(project_id)
        self._require_job_creative_safety(job, task_input)
        self._require_frozen_startup_source(project_id, task_input, for_job=False)
        result = self.get_startup_result(request.job_id)
        if result.project_id != project_id:
            raise DirectorNotFoundError(project_id)
        try:
            candidate = next(item for item in result.candidates if item.id == request.candidate_id)
        except StopIteration as error:
            raise DirectorNotFoundError(request.candidate_id) from error
        blueprint = self.director.select_startup_candidate(
            project_id,
            result.idea,
            candidate,
            request.expected_blueprint_revision,
            adopt_title=request.adopt_title,
            creative_safety=task_input.creative_safety,
        )
        if self.plan_rebase is not None:
            self.plan_rebase.bind_current_planning(project_id)
        return blueprint

    def preview_expansion(
        self,
        project_id: str,
        request: DirectorExpansionRequest,
    ) -> DirectorOutboundPreview:
        workspace = self._load_workspace(project_id)
        self._require_blueprint_revision(project_id, request.expected_revision)
        packet = self._compile_director_packet(
            workspace,
            CreativeContextPurpose.EXPANSION,
            author_intent=request.author_intent,
            chapter_count=request.chapter_count,
        )
        return self._preview(
            DirectorWorkflow.EXPANSION,
            packet,
            output_tokens=6_000,
            calls=1,
            data_types=["已确认整书蓝图", "字段锁", "人物与资源状态", "已确认现实资料"],
            content_scope=f"主要人物、第一卷与未来 {request.chapter_count} 章计划；不写正文",
        )

    def submit_expansion(self, project_id: str, request: DirectorExpansionRequest) -> Job:
        if not request.confirm_external_processing:
            raise ValueError("external_processing_not_confirmed")
        preview = self.preview_expansion(project_id, request)
        self._check_cost_limit(preview, request.max_estimated_cost_microusd)
        return self._create_job(
            project_id,
            DirectorWorkflow.EXPANSION,
            request.model_dump(mode="json"),
            preview,
            context_packet=self._preview_packet(preview),
        )

    def get_expansion_result(self, job_id: str) -> DirectorExpansionProposal:
        self._require_workflow(job_id, DirectorWorkflow.EXPANSION)
        artifact = self.jobs.find_artifact(job_id, "director_expansion")
        if artifact is None:
            raise ValueError("expansion_result_unavailable")
        return DirectorExpansionProposal.model_validate_json(artifact.payload)

    def apply_expansion(
        self,
        project_id: str,
        request: ApplyDirectorProposalRequest,
    ) -> DirectorPlanningSnapshot:
        job = self._require_workflow(request.job_id, DirectorWorkflow.EXPANSION)
        self._require_job_creative_safety(
            job, DirectorJobInput.model_validate(self.jobs.load_input(job.id))
        )
        proposal = self.get_expansion_result(request.job_id)
        if proposal.project_id != project_id:
            raise DirectorNotFoundError(project_id)
        blueprint, volumes, chapters = self.director.apply_expansion(
            project_id,
            DirectorExpansionDraft.model_validate(proposal.model_dump()),
            request.expected_revision,
            creative_safety=DirectorJobInput.model_validate(
                self.jobs.load_input(job.id)
            ).creative_safety,
        )
        planning = DirectorPlanningSnapshot(
            book_blueprint=blueprint,
            volume_plans=volumes,
            rolling_chapter_plans=chapters,
        )
        if self.plan_rebase is not None:
            self.plan_rebase.bind_current_planning(project_id)
        return planning

    def preview_field_regeneration(
        self,
        project_id: str,
        request: DirectorFieldRegenerationRequest,
    ) -> DirectorOutboundPreview:
        workspace = self._load_workspace(project_id)
        blueprint = self._require_blueprint_revision(project_id, request.expected_revision)
        if blueprint.locks[request.target_field]:
            raise ValueError("target_field_locked")
        packet = self._compile_director_packet(
            workspace,
            CreativeContextPurpose.FIELD,
            author_intent=request.author_intent,
            target_field=request.target_field,
        )
        return self._preview(
            DirectorWorkflow.FIELD_REGENERATION,
            packet,
            output_tokens=1_200,
            calls=1,
            data_types=["整书蓝图", "字段锁", "作者修改意图"],
            content_scope=f"只生成字段 {request.target_field.value} 的候选，不自动应用",
        )

    def submit_field_regeneration(
        self,
        project_id: str,
        request: DirectorFieldRegenerationRequest,
    ) -> Job:
        if not request.confirm_external_processing:
            raise ValueError("external_processing_not_confirmed")
        preview = self.preview_field_regeneration(project_id, request)
        self._check_cost_limit(preview, request.max_estimated_cost_microusd)
        return self._create_job(
            project_id,
            DirectorWorkflow.FIELD_REGENERATION,
            request.model_dump(mode="json"),
            preview,
            context_packet=self._preview_packet(preview),
        )

    def get_field_result(self, job_id: str) -> DirectorFieldProposal:
        self._require_workflow(job_id, DirectorWorkflow.FIELD_REGENERATION)
        artifact = self.jobs.find_artifact(job_id, "director_field")
        if artifact is None:
            raise ValueError("field_result_unavailable")
        return DirectorFieldProposal.model_validate_json(artifact.payload)

    def apply_field_result(
        self,
        project_id: str,
        request: ApplyDirectorProposalRequest,
    ) -> BookBlueprint:
        job = self._require_workflow(request.job_id, DirectorWorkflow.FIELD_REGENERATION)
        self._require_job_creative_safety(
            job, DirectorJobInput.model_validate(self.jobs.load_input(job.id))
        )
        return self.director.apply_field_proposal(
            project_id,
            self.get_field_result(request.job_id),
            request.expected_revision,
            creative_safety=DirectorJobInput.model_validate(
                self.jobs.load_input(job.id)
            ).creative_safety,
        )

    def preview_chapter_pipeline(
        self,
        chapter_id: str,
        request: DirectorChapterPipelineRequest,
    ) -> DirectorOutboundPreview:
        workspace, chapter = self._load_pipeline_chapter(
            chapter_id,
            request.expected_revision,
        )
        packet = self.creative_context.compile(
            workspace,
            CreativeContextCompileRequest(
                purpose=CreativeContextPurpose.BRIEF,
                subject=CreativeContextSubject(
                    kind=CreativeContextSubjectKind.CHAPTER,
                    id=chapter.id,
                    revision=chapter.revision,
                ),
                author_intent=request.author_intent,
                token_budget=request.context_token_budget,
            ),
        )
        draft_output_tokens = min(
            12_000,
            max(1_000, (workspace.project.chapter_target_words * 12 + 9) // 10),
        )
        reruns_brief = request.rerun_from in {
            DirectorPipelineStage.CONTEXT,
            DirectorPipelineStage.BRIEF,
        }
        output_tokens = draft_output_tokens + (1_200 if reruns_brief else 0)
        calls = 2 if reruns_brief else 1
        return self._preview(
            DirectorWorkflow.CHAPTER_PIPELINE,
            packet,
            output_tokens=output_tokens,
            calls=calls,
            data_types=[
                "上下文包",
                "整书蓝图与滚动章纲",
                "正式事实与人物状态",
                "已确认现实资料",
                "已通过原创性门禁的抽象蓝图",
            ],
            content_scope=(
                f"第 {chapter.chapter_number} 章：上下文→章纲→预审→完整正文候选；"
                "不覆盖正文或正式事实"
            ),
        )

    def submit_chapter_pipeline(
        self,
        chapter_id: str,
        request: DirectorChapterPipelineRequest,
    ) -> Job:
        if not request.confirm_external_processing:
            raise ValueError("external_processing_not_confirmed")
        workspace, _chapter = self._load_pipeline_chapter(
            chapter_id,
            request.expected_revision,
        )
        if request.parent_job_id is not None:
            parent = self._require_workflow(
                request.parent_job_id,
                DirectorWorkflow.CHAPTER_PIPELINE,
            )
            if parent.chapter_id != chapter_id:
                raise ValueError("pipeline_parent_mismatch")
        preview = self.preview_chapter_pipeline(chapter_id, request)
        self._check_cost_limit(preview, request.max_estimated_cost_microusd)
        payload = request.model_dump(mode="json")
        payload["chapter_id"] = chapter_id
        return self._create_job(
            workspace.project.id,
            DirectorWorkflow.CHAPTER_PIPELINE,
            payload,
            preview,
            chapter_id=chapter_id,
            parent_job_id=request.parent_job_id,
            progress_total=4,
            context_packet=self._preview_packet(preview),
        )

    def get_chapter_pipeline_result(self, job_id: str) -> DirectorChapterPipelineResult:
        job = self._require_workflow(job_id, DirectorWorkflow.CHAPTER_PIPELINE)
        task_input = DirectorJobInput.model_validate(self.jobs.load_input(job_id))
        self._require_job_creative_safety(job, task_input)
        brief_artifact = self.jobs.find_artifact(job_id, "pipeline_brief")
        review_artifact = self.jobs.find_artifact(job_id, "pipeline_pre_review")
        draft_artifact = self.jobs.find_artifact(job_id, "pipeline_draft")
        if (
            job.chapter_id is None
            or brief_artifact is None
            or review_artifact is None
            or draft_artifact is None
        ):
            raise ValueError("pipeline_result_unavailable")
        pipeline_request, _chapter_id = self._parse_chapter_pipeline_input(task_input)
        expected_revision = pipeline_request.expected_revision
        run_id = str(uuid5(NAMESPACE_URL, f"mozhou:{job.id}:pipeline-generation-run"))
        run = self.repository.materialize_generation_run(
            run_id,
            job.chapter_id,
            expected_revision,
            draft_artifact.payload,
            job.provider,
            job.model,
            creative_safety=task_input.creative_safety,
        )
        return DirectorChapterPipelineResult(
            job_id=job.id,
            project_id=job.project_id,
            chapter_id=job.chapter_id,
            chapter_revision=expected_revision,
            completed_stages=list(DirectorPipelineStage),
            brief=AiChapterBriefProposal.model_validate_json(brief_artifact.payload),
            pre_review=DirectorPreReview.model_validate_json(review_artifact.payload),
            draft=run,
        )

    @staticmethod
    def _parse_chapter_pipeline_input(
        task_input: DirectorJobInput,
    ) -> tuple[DirectorChapterPipelineRequest, object]:
        """Separate the trusted job envelope from the public request payload.

        ``chapter_id`` is injected by the submit path so the worker can bind the
        frozen request to its job.  All remaining fields still go through the
        public, fail-closed request model, so an unexpected client field cannot
        be hidden in a persisted job.
        """
        request_payload = dict(task_input.request)
        chapter_id = request_payload.pop("chapter_id", None)
        request = DirectorChapterPipelineRequest.model_validate(request_payload)
        return request, chapter_id

    def handle(self, context: JobExecutionContext, job: Job) -> None:
        if job.kind != JobKind.REVIEW:
            raise JobExecutionError("invalid_job_kind", "总导演任务类型无效")
        try:
            workflow = DirectorWorkflow(job.workflow)
        except ValueError as error:
            raise JobExecutionError("invalid_workflow", "总导演任务工作流无效") from error
        task_input = DirectorJobInput.model_validate(self.jobs.load_input(job.id))
        if task_input.workflow != workflow or task_input.project_id != job.project_id:
            raise JobExecutionError("invalid_input", "总导演任务输入无效")
        self._require_job_creative_safety(job, task_input, for_job=True)
        self._load_workspace(job.project_id)
        if workflow == DirectorWorkflow.STARTUP:
            startup_request = DirectorStartupRequest.model_validate(task_input.request)
            topic = self._require_frozen_startup_source(
                job.project_id,
                task_input,
                for_job=True,
            )
            context_text = self._require_job_context(
                job,
                task_input,
                CreativeContextPurpose.STARTUP,
            ).rendered_context
            gateway = self._gateway_for_job(job)
            self._run_ai_chunk(
                context,
                job,
                artifact_key="director_startup",
                step="AI 正在比较开书方向",
                call=lambda: self._startup_payload(
                    job,
                    gateway,
                    context_text,
                    startup_request,
                    topic,
                ),
            )
            return
        if workflow == DirectorWorkflow.EXPANSION:
            expansion_request = DirectorExpansionRequest.model_validate(task_input.request)
            blueprint = self._require_blueprint_revision(
                job.project_id, expansion_request.expected_revision
            )
            context_text = self._require_job_context(
                job,
                task_input,
                CreativeContextPurpose.EXPANSION,
            ).rendered_context
            gateway = self._gateway_for_job(job)
            self._run_ai_chunk(
                context,
                job,
                artifact_key="director_expansion",
                step="AI 正在展开人物、卷纲与近章计划",
                call=lambda: self._expansion_payload(job, gateway, context_text, blueprint),
            )
            return
        if workflow == DirectorWorkflow.FIELD_REGENERATION:
            field_request = DirectorFieldRegenerationRequest.model_validate(task_input.request)
            blueprint = self._require_blueprint_revision(
                job.project_id, field_request.expected_revision
            )
            if blueprint.locks[field_request.target_field]:
                raise JobExecutionError("field_locked", "目标字段已锁定，未调用模型")
            context_text = self._require_job_context(
                job,
                task_input,
                CreativeContextPurpose.FIELD,
            ).rendered_context
            gateway = self._gateway_for_job(job)
            self._run_ai_chunk(
                context,
                job,
                artifact_key="director_field",
                step=f"AI 正在重生成 {field_request.target_field.value}",
                call=lambda: self._field_payload(
                    job, gateway, context_text, blueprint, field_request
                ),
            )
            return
        if workflow == DirectorWorkflow.CHAPTER_PIPELINE:
            frozen_brief_packet = self._require_job_context(
                job,
                task_input,
                CreativeContextPurpose.BRIEF,
            )
            self._handle_chapter_pipeline(
                context,
                job,
                task_input,
                frozen_brief_packet,
            )
            return
        raise JobExecutionError("unsupported_workflow", "总导演工作流尚未实现")

    def _handle_chapter_pipeline(
        self,
        context: JobExecutionContext,
        job: Job,
        task_input: DirectorJobInput,
        frozen_brief_packet: ContextPacket,
    ) -> None:
        request, chapter_id = self._parse_chapter_pipeline_input(task_input)
        if not isinstance(chapter_id, str) or job.chapter_id != chapter_id:
            raise JobExecutionError("invalid_input", "单章流水线任务输入无效")
        workspace, chapter = self._load_pipeline_chapter(
            chapter_id,
            request.expected_revision,
        )
        gateway = self._gateway_for_job(job)
        self._inherit_pipeline_artifacts(job, request)

        context.checkpoint()
        brief_packet = self._pipeline_context_packet(
            job,
            workspace,
            chapter,
            request,
            task_type=ContextTaskType.CHAPTER_BRIEF,
            artifact_key="pipeline_brief_context",
            frozen_packet=frozen_brief_packet,
        )
        self._complete_local_stage(
            job,
            ordinal=0,
            artifact_key="pipeline_brief_context",
            progress_after=1,
            step="章节上下文已冻结",
        )

        def create_brief() -> str:
            proposal = require_compiled_context_gateway(
                gateway
            ).propose_brief_from_context(brief_packet.rendered_context)
            if not isinstance(proposal, AiChapterBriefProposal):
                raise AiProviderError("AI 未返回可用章纲")
            return proposal.model_dump_json()

        self._run_ai_chunk(
            context,
            job,
            artifact_key="pipeline_brief",
            step="AI 正在设计完整章纲",
            call=create_brief,
            ordinal=1,
            progress_total=4,
            progress_before=1,
            progress_after=2,
            completion_step="章纲候选已生成",
        )
        brief_artifact = self.jobs.find_artifact(job.id, "pipeline_brief")
        if brief_artifact is None:
            raise JobExecutionError("missing_artifact", "单章流水线缺少章纲候选")
        brief = AiChapterBriefProposal.model_validate_json(brief_artifact.payload)

        review_artifact = self.jobs.find_artifact(job.id, "pipeline_pre_review")
        if review_artifact is None:
            review = self._pre_review(workspace, chapter, brief)
            self.jobs.put_artifact(
                job.id,
                kind=job.workflow,
                artifact_key="pipeline_pre_review",
                payload=review.model_dump_json(),
                content_type="application/json",
                provider="local",
                model="director-pre-review-v1",
                metadata={"chapter_id": chapter.id, "chapter_revision": chapter.revision},
            )
        else:
            review = DirectorPreReview.model_validate_json(review_artifact.payload)
        self._complete_local_stage(
            job,
            ordinal=2,
            artifact_key="pipeline_pre_review",
            progress_after=3,
            step="章纲预审已完成",
        )
        if not review.passed:
            raise JobExecutionError("pre_review_blocked", "章纲预审未通过，正文模型未调用")

        # A pipeline has two provider calls. Recheck the submit-time packet after
        # the brief call so the draft can never silently switch to a newer topic,
        # profile or blueprint halfway through the same job.
        frozen_brief_packet = self._require_job_context(
            job,
            task_input,
            CreativeContextPurpose.BRIEF,
        )

        candidate_chapter = chapter.model_copy(
            update={
                "title": brief.title,
                "reader_promise": brief.reader_promise,
                "opening_hook": brief.opening_hook,
                "state_change": brief.state_change,
                "emotional_payoff": brief.emotional_payoff,
                "ending_cliffhanger": brief.ending_cliffhanger,
            }
        )
        draft_packet = self._pipeline_context_packet(
            job,
            workspace,
            candidate_chapter,
            request,
            task_type=ContextTaskType.CHAPTER_DRAFT,
            artifact_key="pipeline_draft_context",
            dependency_anchor=frozen_brief_packet,
        )

        def create_draft() -> str:
            candidate = require_compiled_context_gateway(
                gateway
            ).draft_chapter_from_context(draft_packet.rendered_context)
            if not 300 <= len(candidate) <= 100_000:
                raise AiProviderError("AI 返回的正文长度不符合要求")
            return candidate

        self._run_ai_chunk(
            context,
            job,
            artifact_key="pipeline_draft",
            step="AI 正在写完整章节候选",
            call=create_draft,
            ordinal=3,
            progress_total=4,
            progress_before=3,
            progress_after=4,
            completion_step="完整章节候选已生成，等待作者决定",
            content_type="text/plain",
        )
        draft_artifact = self.jobs.find_artifact(job.id, "pipeline_draft")
        if draft_artifact is None:
            raise JobExecutionError("missing_artifact", "单章流水线缺少正文候选")
        self.repository.materialize_generation_run(
            str(uuid5(NAMESPACE_URL, f"mozhou:{job.id}:pipeline-generation-run")),
            chapter.id,
            request.expected_revision,
            draft_artifact.payload,
            job.provider,
            job.model,
            creative_safety=task_input.creative_safety,
        )

    def _pipeline_context_packet(
        self,
        job: Job,
        workspace: Workspace,
        chapter: Chapter,
        request: DirectorChapterPipelineRequest,
        *,
        task_type: ContextTaskType,
        artifact_key: str,
        frozen_packet: ContextPacket | None = None,
        dependency_anchor: ContextPacket | None = None,
    ) -> ContextPacket:
        purpose = (
            CreativeContextPurpose.BRIEF
            if task_type == ContextTaskType.CHAPTER_BRIEF
            else CreativeContextPurpose.DRAFT
        )
        artifact = self.jobs.find_artifact(job.id, artifact_key)
        if artifact is not None:
            packet = ContextPacket.model_validate_json(artifact.payload)
            if (
                packet.project_id != workspace.project.id
                or packet.chapter_id != chapter.id
                or packet.chapter_revision != chapter.revision
                or packet.task_type != task_type
                or packet.purpose != purpose
                or (
                    frozen_packet is not None
                    and (
                        packet.id != frozen_packet.id
                        or packet.packet_sha256 != frozen_packet.packet_sha256
                    )
                )
            ):
                raise JobExecutionError("context_mismatch", "流水线上下文来源校验失败")
            try:
                packet = self.creative_context.require_current(
                    packet,
                    preserve_frozen_subject=(task_type == ContextTaskType.CHAPTER_DRAFT),
                )
            except (CreativeContextBlockedError, CreativeContextChangedError) as error:
                raise JobExecutionError(
                    "creative_context_changed",
                    "流水线上下文依赖已变化，模型未调用",
                ) from error
            self._require_pipeline_dependency_anchor(packet, dependency_anchor)
            return packet
        if frozen_packet is not None:
            packet = frozen_packet
        else:
            compile_workspace = workspace
            if task_type == ContextTaskType.CHAPTER_DRAFT:
                compile_workspace = workspace.model_copy(
                    update={
                        "chapters": [
                            chapter if item.id == chapter.id else item
                            for item in workspace.chapters
                        ]
                    }
                )
            packet = self.creative_context.compile(
                compile_workspace,
                CreativeContextCompileRequest(
                    purpose=purpose,
                    subject=CreativeContextSubject(
                        kind=CreativeContextSubjectKind.CHAPTER,
                        id=chapter.id,
                        revision=chapter.revision,
                    ),
                    author_intent=request.author_intent,
                    token_budget=request.context_token_budget,
                ),
            )
        self._require_pipeline_dependency_anchor(packet, dependency_anchor)
        try:
            self.creative_context.require_current(
                packet,
                preserve_frozen_subject=(task_type == ContextTaskType.CHAPTER_DRAFT),
            )
        except (CreativeContextBlockedError, CreativeContextChangedError) as error:
            raise JobExecutionError(
                "creative_context_changed",
                "流水线上下文依赖已变化，模型未调用",
            ) from error
        creative_safety = DirectorJobInput.model_validate(
            self.jobs.load_input(job.id)
        ).creative_safety
        self.jobs.put_artifact(
            job.id,
            kind="context_packet",
            artifact_key=artifact_key,
            payload=packet.model_dump_json(),
            content_type="application/json",
            provider="local",
            model=packet.compiler_version,
            metadata={
                "context_packet_id": packet.id,
                "packet_sha256": packet.packet_sha256,
                "task_type": task_type.value,
                "creative_safety": (
                    creative_safety.model_dump(mode="json")
                    if creative_safety is not None
                    else None
                ),
            },
        )
        return packet

    @staticmethod
    def _require_pipeline_dependency_anchor(
        packet: ContextPacket,
        dependency_anchor: ContextPacket | None,
    ) -> None:
        if dependency_anchor is None:
            return
        anchored = dependency_anchor.dependency_snapshot.model_copy(
            update={"subject_sha256": packet.dependency_snapshot.subject_sha256}
        )
        if anchored != packet.dependency_snapshot:
            raise JobExecutionError(
                "creative_context_changed",
                "流水线中的选题、写作模式或蓝图已变化，正文模型未调用",
            )

    def _complete_local_stage(
        self,
        job: Job,
        *,
        ordinal: int,
        artifact_key: str,
        progress_after: int,
        step: str,
    ) -> None:
        if self.jobs.find_artifact(job.id, artifact_key) is None:
            raise JobExecutionError("missing_artifact", "单章流水线本地阶段缺少产物")
        chunk, _created = self.jobs.ensure_chunk(
            job.id,
            kind=JobKind.REVIEW,
            ordinal=ordinal,
            idempotency_key=artifact_key,
            input_payload={"workflow": job.workflow, "stage": artifact_key},
        )
        if chunk.state != ChunkState.SUCCEEDED:
            if chunk.state != ChunkState.RUNNING:
                chunk = self.jobs.transition_chunk(chunk.id, ChunkState.RUNNING)
            self.jobs.transition_chunk(chunk.id, ChunkState.SUCCEEDED)
        self.jobs.update_progress(
            job.id,
            current=progress_after,
            total=4,
            step=step,
        )

    def _inherit_pipeline_artifacts(
        self,
        job: Job,
        request: DirectorChapterPipelineRequest,
    ) -> None:
        if request.parent_job_id is None or request.rerun_from == DirectorPipelineStage.CONTEXT:
            return
        stage_rank = {
            DirectorPipelineStage.CONTEXT: 0,
            DirectorPipelineStage.BRIEF: 1,
            DirectorPipelineStage.PRE_REVIEW: 2,
            DirectorPipelineStage.DRAFT: 3,
        }
        reusable = (
            (DirectorPipelineStage.CONTEXT, "pipeline_brief_context"),
            (DirectorPipelineStage.BRIEF, "pipeline_brief"),
            (DirectorPipelineStage.PRE_REVIEW, "pipeline_pre_review"),
        )
        for stage, artifact_key in reusable:
            if stage_rank[stage] >= stage_rank[request.rerun_from]:
                continue
            source = self.jobs.find_artifact(request.parent_job_id, artifact_key)
            if source is None:
                raise JobExecutionError(
                    "parent_artifact_missing",
                    "父任务缺少可复用阶段，请从更早阶段重跑",
                )
            self.jobs.put_artifact(
                job.id,
                kind=source.kind,
                artifact_key=artifact_key,
                payload=source.payload,
                content_type=source.content_type,
                provider=source.provider,
                provider_profile_id=source.provider_profile_id,
                model=source.model,
                metadata={**source.metadata, "reused_from_job_id": request.parent_job_id},
            )

    @staticmethod
    def _pre_review(
        workspace: Workspace,
        chapter: Chapter,
        brief: AiChapterBriefProposal,
    ) -> DirectorPreReview:
        rolling = next(
            (
                item
                for item in workspace.rolling_chapter_plans
                if item.chapter_number == chapter.chapter_number
            ),
            None,
        )
        findings: list[DirectorPreReviewFinding] = []
        if rolling is None:
            findings.append(
                DirectorPreReviewFinding(
                    severity="info",
                    field="rolling_plan",
                    message="本章没有滚动计划，章纲只受整书蓝图与当前上下文约束。",
                )
            )
        else:
            comparisons = (
                ("reader_promise", rolling.reader_promise, brief.reader_promise),
                ("opening_hook", rolling.opening_hook, brief.opening_hook),
                ("state_change", rolling.state_change, brief.state_change),
                ("emotional_payoff", rolling.emotional_payoff, brief.emotional_payoff),
                ("ending_cliffhanger", rolling.ending_cliffhanger, brief.ending_cliffhanger),
            )
            for field, planned, proposed in comparisons:
                if planned.casefold() == proposed.casefold():
                    continue
                findings.append(
                    DirectorPreReviewFinding(
                        severity="warning",
                        field=field,
                        message="章纲候选与已确认滚动计划表述不同，采用前请核对状态变化是否一致。",
                    )
                )
        return DirectorPreReview(passed=True, findings=findings)

    def _run_ai_chunk(
        self,
        context: JobExecutionContext,
        job: Job,
        *,
        artifact_key: str,
        step: str,
        call: Callable[[], str],
        ordinal: int = 0,
        progress_total: int = 1,
        progress_before: int = 0,
        progress_after: int = 1,
        completion_step: str = "总导演候选已生成",
        content_type: str = "application/json",
    ) -> None:
        chunk, _created = self.jobs.ensure_chunk(
            job.id,
            kind=JobKind.REVIEW,
            ordinal=ordinal,
            idempotency_key=artifact_key,
            input_payload={"workflow": job.workflow, "prompt_version": DIRECTOR_PROMPT_VERSION},
        )
        artifact = self.jobs.find_artifact(job.id, artifact_key)
        if artifact is not None:
            if chunk.state != ChunkState.SUCCEEDED:
                if chunk.state != ChunkState.RUNNING:
                    chunk = self.jobs.transition_chunk(chunk.id, ChunkState.RUNNING)
                self.jobs.transition_chunk(chunk.id, ChunkState.SUCCEEDED)
            self.jobs.update_progress(
                job.id,
                current=progress_after,
                total=progress_total,
                step="复用已完成的总导演候选",
            )
            return
        if chunk.state == ChunkState.SUCCEEDED:
            raise JobExecutionError("missing_artifact", "已完成总导演任务缺少产物")
        context.checkpoint()
        if chunk.state != ChunkState.RUNNING:
            chunk = self.jobs.transition_chunk(chunk.id, ChunkState.RUNNING)
        self.jobs.update_progress(
            job.id,
            current=progress_before,
            total=progress_total,
            step=step,
        )
        attempt = self.jobs.start_attempt(
            job.id,
            chunk_id=chunk.id,
            provider=job.provider,
            provider_profile_id=job.provider_profile_id,
            model=job.model,
        )
        gateway = self._gateway_for_job(job)
        try:
            payload = call()
        except AiProviderError as error:
            metrics = consume_ai_call_metrics(gateway)
            self.jobs.finish_attempt(
                attempt.id,
                AttemptState.FAILED,
                duration_ms=error.duration_ms or (metrics.duration_ms if metrics else None),
                input_tokens=metrics.usage.input_tokens if metrics else None,
                output_tokens=metrics.usage.output_tokens if metrics else None,
                estimated_cost_microusd=metrics.estimated_cost_microusd if metrics else None,
                error_code=error.category.value,
                error_message=error.safe_message,
            )
            self.jobs.transition_chunk(
                chunk.id,
                ChunkState.FAILED,
                error_code=error.category.value,
                error_message=error.safe_message,
            )
            raise JobExecutionError(error.category.value, error.safe_message) from error
        except Exception as error:
            self.jobs.finish_attempt(
                attempt.id,
                AttemptState.FAILED,
                error_code="provider_error",
                error_message="模型服务未完成总导演任务",
            )
            self.jobs.transition_chunk(
                chunk.id,
                ChunkState.FAILED,
                error_code="provider_error",
                error_message="模型服务未完成总导演任务",
            )
            raise JobExecutionError(
                "provider_error", "模型服务未完成总导演任务，可安全重试"
            ) from error
        creative_safety = DirectorJobInput.model_validate(
            self.jobs.load_input(job.id)
        ).creative_safety
        self.jobs.put_artifact(
            job.id,
            chunk_id=chunk.id,
            kind=job.workflow,
            artifact_key=artifact_key,
            payload=payload,
            content_type=content_type,
            provider=job.provider,
            provider_profile_id=job.provider_profile_id,
            model=job.model,
            metadata={
                "prompt_version": DIRECTOR_PROMPT_VERSION,
                "creative_safety": (
                    creative_safety.model_dump(mode="json")
                    if creative_safety is not None
                    else None
                ),
            },
        )
        metrics = consume_ai_call_metrics(gateway)
        self.jobs.finish_attempt(
            attempt.id,
            AttemptState.SUCCEEDED,
            input_tokens=metrics.usage.input_tokens if metrics else None,
            output_tokens=metrics.usage.output_tokens if metrics else None,
            duration_ms=metrics.duration_ms if metrics else None,
            estimated_cost_microusd=metrics.estimated_cost_microusd if metrics else None,
        )
        self.jobs.transition_chunk(chunk.id, ChunkState.SUCCEEDED)
        self.jobs.update_progress(
            job.id,
            current=progress_after,
            total=progress_total,
            step=completion_step,
        )

    def _startup_payload(
        self,
        job: Job,
        gateway: AiGateway,
        context_text: str,
        request: DirectorStartupRequest,
        topic: TopicDecisionVersion | None,
    ) -> str:
        draft = gateway.propose_director_startup(context_text)
        if not isinstance(draft, DirectorStartupDraftSet):
            raise AiProviderError("AI 未返回可用的开书方向")
        if len(draft.candidates) != request.candidate_count:
            raise AiProviderError(
                "AI 返回的开书方向数量不符合要求",
                category=AiErrorCategory.INVALID_RESPONSE,
                safe_message="模型返回的开书方向数量不符合要求，可重试",
            )
        return DirectorStartupProposalSet(
            job_id=job.id,
            project_id=job.project_id,
            idea=topic.content.premise if topic is not None else request.idea,
            candidates=[
                DirectorStartupCandidate(
                    id=str(uuid5(NAMESPACE_URL, f"mozhou:{job.id}:startup:{ordinal}")),
                    ordinal=ordinal,
                    **candidate.model_dump(),
                )
                for ordinal, candidate in enumerate(draft.candidates, start=1)
            ],
        ).model_dump_json()

    @staticmethod
    def _expansion_payload(
        job: Job,
        gateway: AiGateway,
        context_text: str,
        blueprint: BookBlueprint,
    ) -> str:
        draft = gateway.expand_book_blueprint(context_text)
        if not isinstance(draft, DirectorExpansionDraft):
            raise AiProviderError("AI 未返回可用的整书展开方案")
        return DirectorExpansionProposal(
            job_id=job.id,
            project_id=job.project_id,
            blueprint_revision=blueprint.revision,
            **draft.model_dump(),
        ).model_dump_json()

    @staticmethod
    def _field_payload(
        job: Job,
        gateway: AiGateway,
        context_text: str,
        blueprint: BookBlueprint,
        request: DirectorFieldRegenerationRequest,
    ) -> str:
        draft = gateway.regenerate_book_field(context_text)
        if not isinstance(draft, DirectorFieldDraft) or draft.target_field != request.target_field:
            raise AiProviderError("AI 返回了错误的蓝图字段")
        impact = regeneration_impact(blueprint, request.target_field)
        return DirectorFieldProposal(
            job_id=job.id,
            project_id=job.project_id,
            blueprint_revision=blueprint.revision,
            target_field=draft.target_field,
            value=draft.value,
            rationale=draft.rationale,
            downstream_affected=impact.downstream_affected,
        ).model_dump_json()

    def _create_job(
        self,
        project_id: str,
        workflow: DirectorWorkflow,
        request_payload: dict[str, object],
        preview: DirectorOutboundPreview,
        *,
        chapter_id: str | None = None,
        parent_job_id: str | None = None,
        progress_total: int = 1,
        topic_decision_revision: int | None = None,
        topic_content_sha256: str | None = None,
        context_packet: ContextPacket,
    ) -> Job:
        self.creative_context.require_usable(context_packet)
        _gateway, status = self._selected_gateway()
        creative_safety = self.repository.require_creative_safety(project_id)
        input_payload = DirectorJobInput(
            workflow=workflow,
            project_id=project_id,
            prompt_version=DIRECTOR_PROMPT_VERSION,
            request=request_payload,
            topic_decision_revision=topic_decision_revision,
            topic_content_sha256=topic_content_sha256,
            creative_safety=creative_safety,
            context_packet_id=context_packet.id,
            context_packet_sha256=context_packet.packet_sha256,
            context_compiler_version=context_packet.compiler_version,
            context_dependency_fingerprint_sha256=(
                context_packet.dependency_fingerprint_sha256
            ),
        ).model_dump(mode="json")
        idempotency_key = sha256(
            _canonical_json(
                {
                    **input_payload,
                    "provider": status.provider.value,
                    "profile_id": status.profile_id,
                    "model": status.model,
                }
            ).encode("utf-8")
        ).hexdigest()
        job, _created = self.jobs.create_job(
            project_id=project_id,
            kind=JobKind.REVIEW,
            workflow=workflow.value,
            idempotency_key=idempotency_key,
            input_payload=input_payload,
            provider=status.provider.value,
            provider_profile_id=status.profile_id,
            model=status.model,
            chapter_id=chapter_id,
            parent_job_id=parent_job_id,
            progress_total=progress_total,
            estimated_calls=preview.estimated_calls,
        )
        self.jobs.put_artifact(
            job.id,
            kind="context_packet",
            artifact_key="director_context",
            payload=context_packet.model_dump_json(),
            content_type="application/json",
            provider="local",
            model=context_packet.compiler_version,
            metadata={
                "context_packet_id": context_packet.id,
                "packet_sha256": context_packet.packet_sha256,
                "purpose": context_packet.purpose.value,
                "dependency_fingerprint_sha256": (
                    context_packet.dependency_fingerprint_sha256
                ),
            },
        )
        return job

    def _preview(
        self,
        workflow: DirectorWorkflow,
        packet: ContextPacket,
        *,
        output_tokens: int,
        calls: int,
        data_types: list[str],
        content_scope: str,
    ) -> DirectorOutboundPreview:
        context_text = packet.rendered_context
        _gateway, status = self._selected_gateway()
        profile = self._profile_for_status(status.profile_id)
        input_tokens = estimate_tokens(context_text)
        return DirectorOutboundPreview(
            workflow=workflow,
            profile_id=status.profile_id,
            profile_name=status.profile_name or "当前会话线路",
            provider=status.provider.value,
            model=status.model,
            data_types=data_types,
            content_scope=content_scope,
            character_count=len(context_text),
            estimated_input_tokens=input_tokens,
            estimated_output_tokens=output_tokens,
            estimated_calls=calls,
            estimated_cost_microusd=_estimated_cost(
                input_tokens,
                output_tokens,
                calls,
                profile.input_cost_microusd_per_million if profile else None,
                profile.output_cost_microusd_per_million if profile else None,
            ),
            context_packet=packet.model_dump(mode="json"),
        )

    @staticmethod
    def _preview_packet(preview: DirectorOutboundPreview) -> ContextPacket:
        if preview.context_packet is None:
            raise ValueError("creative_context_missing")
        return ContextPacket.model_validate(preview.context_packet)

    def _require_job_context(
        self,
        job: Job,
        task_input: DirectorJobInput,
        purpose: CreativeContextPurpose,
    ) -> ContextPacket:
        if (
            task_input.context_packet_id is None
            or task_input.context_packet_sha256 is None
            or task_input.context_compiler_version is None
            or task_input.context_dependency_fingerprint_sha256 is None
        ):
            raise JobExecutionError(
                "creative_context_missing",
                "旧任务缺少统一创作上下文快照，请重新预览后提交；模型未调用",
            )
        try:
            packet = self.contexts.get_packet(task_input.context_packet_id)
        except ContextPacketNotFoundError:
            artifact = self.jobs.find_artifact(job.id, "director_context")
            if artifact is None:
                raise JobExecutionError(
                    "creative_context_missing",
                    "任务冻结的创作上下文不存在，无法安全重放",
                ) from None
            try:
                packet = ContextPacket.model_validate_json(artifact.payload)
            except ValueError as error:
                raise JobExecutionError(
                    "creative_context_invalid",
                    "任务冻结的创作上下文无法解析，未调用模型",
                ) from error
        if (
            packet.id != task_input.context_packet_id
            or packet.project_id != job.project_id
            or packet.purpose != purpose
            or packet.packet_sha256 != task_input.context_packet_sha256
            or packet.compiler_version != task_input.context_compiler_version
            or packet.dependency_fingerprint_sha256
            != task_input.context_dependency_fingerprint_sha256
        ):
            raise JobExecutionError(
                "creative_context_invalid",
                "任务冻结的创作上下文完整性校验失败，未调用模型",
            )
        try:
            return self.creative_context.require_current(packet)
        except (CreativeContextBlockedError, CreativeContextChangedError) as error:
            raise JobExecutionError(
                "creative_context_changed",
                "创作上下文依赖已变化或超出预算，请重新预览后提交；模型未调用",
            ) from error

    def _compile_director_packet(
        self,
        workspace: Workspace,
        purpose: CreativeContextPurpose,
        *,
        author_intent: str,
        candidate_count: int = 3,
        chapter_count: int = 3,
        target_field: BookBlueprintField | None = None,
        reality_anchor: str = "",
    ) -> ContextPacket:
        if purpose == CreativeContextPurpose.STARTUP:
            subject = CreativeContextSubject(
                kind=CreativeContextSubjectKind.PROJECT,
                id=workspace.project.id,
            )
        else:
            blueprint = workspace.book_blueprint
            if blueprint is None:
                raise ValueError("creative_context_subject_not_found")
            subject = CreativeContextSubject(
                kind=CreativeContextSubjectKind.BOOK_BLUEPRINT,
                id=blueprint.id,
                revision=blueprint.revision,
            )
        return self.creative_context.compile(
            workspace,
            CreativeContextCompileRequest(
                purpose=purpose,
                subject=subject,
                token_budget=24_000,
                author_intent=author_intent,
                reality_anchor=reality_anchor,
                candidate_count=candidate_count,
                chapter_count=chapter_count,
                target_field=target_field,
            ),
        )

    @staticmethod
    def _check_cost_limit(
        preview: DirectorOutboundPreview,
        maximum: int | None,
    ) -> None:
        if (
            maximum is not None
            and preview.estimated_cost_microusd is not None
            and preview.estimated_cost_microusd > maximum
        ):
            raise ValueError("estimated_cost_exceeds_limit")

    def _selected_gateway(self) -> tuple[AiGateway, AiStatus]:
        profile = (
            self.profiles.get_task_profile(AiTaskType.REVIEW) if self.profiles is not None else None
        )
        gateway = self.manager.gateway_for(profile.id) if profile else self.manager.gateway()
        status = gateway.status()
        if not status.configured or (profile is not None and status.profile_id != profile.id):
            raise AiNotConfiguredError
        return gateway, status

    def _gateway_for_job(self, job: Job) -> AiGateway:
        gateway = self.manager.gateway_for(job.provider_profile_id)
        status = gateway.status()
        if (
            not status.configured
            or status.provider.value != job.provider
            or status.profile_id != job.provider_profile_id
            or status.model != job.model
        ):
            raise JobExecutionError(
                "provider_unavailable",
                "任务使用的模型配置当前不可用，请恢复配置后重试",
            )
        return gateway

    def _profile_for_status(self, profile_id: str | None) -> ModelProfile | None:
        if self.profiles is None or profile_id is None:
            return None
        try:
            return self.profiles.get_profile(profile_id)
        except ModelProfileNotFoundError:
            return None

    def _load_workspace(self, project_id: str) -> Workspace:
        workspace = self.repository.get_workspace(project_id)
        self.repository.require_creative_safety(project_id)
        if any(
            application.lifecycle_state == ReferenceApplicationLifecycleState.ACTIVE
            and application.originality_status != OriginalityStatus.PASSED
            for application in workspace.reference_pattern_applications
        ):
            raise OriginalityGateBlockedError("reference_blueprint_not_passed")
        return workspace

    def _load_pipeline_chapter(
        self,
        chapter_id: str,
        expected_revision: int,
    ) -> tuple[Workspace, Chapter]:
        workspace = self.repository.get_workspace_for_chapter(chapter_id)
        self.repository.require_creative_safety(workspace.project.id)
        self._ensure_originality_gate(workspace)
        try:
            chapter = next(item for item in workspace.chapters if item.id == chapter_id)
        except StopIteration as error:
            raise DirectorNotFoundError(chapter_id) from error
        if chapter.revision != expected_revision:
            raise StaleRevisionError(str(chapter.revision))
        if chapter.status not in {ChapterStatus.PLANNED, ChapterStatus.DRAFTED}:
            raise InvalidChapterStateError(chapter.status.value)
        blueprint = workspace.book_blueprint
        if blueprint is not None and blueprint.stale_fields:
            raise InvalidDirectorChangeError("blueprint_has_stale_fields")
        return workspace, chapter

    @staticmethod
    def _ensure_originality_gate(workspace: Workspace) -> None:
        if any(
            application.lifecycle_state == ReferenceApplicationLifecycleState.ACTIVE
            and application.originality_status != OriginalityStatus.PASSED
            for application in workspace.reference_pattern_applications
        ):
            raise OriginalityGateBlockedError("reference_blueprint_not_passed")

    def _require_blueprint_revision(self, project_id: str, revision: int) -> BookBlueprint:
        blueprint = self.director.require_book_blueprint(project_id)
        if blueprint.revision != revision:
            from app.director.repository import StaleDirectorRevisionError

            raise StaleDirectorRevisionError(str(blueprint.revision))
        return blueprint

    def _require_workflow(self, job_id: str, workflow: DirectorWorkflow) -> Job:
        job = self.jobs.get_job(job_id)
        if job.kind != JobKind.REVIEW or job.workflow != workflow.value:
            raise JobNotFoundError(job_id)
        return job

    def _require_job_creative_safety(
        self,
        job: Job,
        task_input: DirectorJobInput,
        *,
        for_job: bool = False,
    ) -> CreativeSafetyProvenance | None:
        try:
            current = self.repository.require_creative_safety(
                job.project_id, task_input.creative_safety
            )
        except OriginalityGateBlockedError as error:
            if not for_job:
                raise
            raise JobExecutionError(
                "creative_safety_changed",
                "创作安全依赖已变化，请重新预览后提交；模型未调用",
            ) from error
        if (
            current is not None
            and current.mode == "pattern_adaptation"
            and task_input.creative_safety is None
        ):
            if not for_job:
                raise OriginalityGateBlockedError("creative_safety_changed")
            raise JobExecutionError(
                "creative_safety_changed",
                "旧任务缺少创作安全快照，请重新预览后提交；模型未调用",
            )
        return current

    def _current_topic_version(self, project_id: str) -> TopicDecisionVersion:
        version = self.topics.get_confirmed_version(project_id)
        digest = sha256(
            _canonical_json(version.content.model_dump(mode="json")).encode("utf-8")
        ).hexdigest()
        if digest != version.content_sha256:
            raise TopicDecisionNotConfirmedError(project_id)
        return version

    def _legacy_topic_bypass_allowed(self, project_id: str) -> bool:
        decision = self.topics.get_decision(project_id)
        return self.topics.allows_legacy_startup(project_id, decision)

    def _startup_topic_version(
        self,
        project_id: str,
        request: DirectorStartupRequest,
    ) -> TopicDecisionVersion | None:
        try:
            topic = self._current_topic_version(project_id)
        except TopicDecisionNotConfirmedError:
            if (
                request.expected_topic_revision is None
                and self._legacy_topic_bypass_allowed(project_id)
            ):
                return None
            raise
        self._require_requested_topic_revision(topic, request)
        return topic

    @staticmethod
    def _require_requested_topic_revision(
        topic: TopicDecisionVersion,
        request: DirectorStartupRequest,
    ) -> None:
        if (
            request.expected_topic_revision is not None
            and request.expected_topic_revision != topic.revision
        ):
            raise StaleTopicDecisionError(str(topic.revision))

    def _require_frozen_startup_source(
        self,
        project_id: str,
        task_input: DirectorJobInput,
        *,
        for_job: bool,
    ) -> TopicDecisionVersion | None:
        if (
            task_input.topic_decision_revision is None
            and task_input.topic_content_sha256 is None
        ):
            request = DirectorStartupRequest.model_validate(task_input.request)
            if (
                request.expected_topic_revision is None
                and self._legacy_topic_bypass_allowed(project_id)
            ):
                return None
            if not for_job:
                raise TopicDecisionNotConfirmedError(project_id)
            raise JobExecutionError(
                "topic_changed",
                "选题状态已变化，请重新生成开书方向",
            )
        try:
            version = self._current_topic_version(project_id)
        except TopicDecisionNotConfirmedError as error:
            if not for_job:
                raise
            raise JobExecutionError(
                "topic_not_confirmed",
                "当前选题未确认，请确认后重新生成开书方向",
            ) from error
        if (
            task_input.topic_decision_revision is None
            or task_input.topic_content_sha256 is None
            or task_input.topic_decision_revision != version.revision
            or task_input.topic_content_sha256 != version.content_sha256
        ):
            if not for_job:
                raise TopicDecisionNotConfirmedError(project_id)
            raise JobExecutionError(
                "topic_changed",
                "当前选题已更新，请重新生成开书方向",
            )
        return version

    @staticmethod
    def _startup_data_types(topic: TopicDecisionVersion | None) -> list[str]:
        return [
            "已确认选题" if topic is not None else "旧作品本次创意",
            "项目锚点",
            "已确认现实资料",
            "已通过原创性门禁的抽象蓝图",
        ]
