import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.ai import (
    AiGateway,
    AiGatewayManager,
    AiNotConfiguredError,
    AiProviderError,
    build_chapter_context,
)
from app.archive import ProjectArchiveService, canonical_json
from app.craft_patterns import (
    CRAFT_ANALYSIS_WORKFLOW,
    CRAFT_FUSION_WORKFLOW,
    CRAFT_MAP_EVIDENCE_PROTOCOL_VERSION,
    CraftPatternRepository,
    CraftPatternService,
    InvalidCraftPatternError,
    _compact_reduction_materials,
    _source_evidence_anchors,
    _unique_source_span,
)
from app.database import Database
from app.jobs.models import AttemptState, Job, JobKind, JobState
from app.jobs.repository import JobRepository, JobRequiresNewPreflightError
from app.jobs.runtime import JobExecutionError, JobRuntime
from app.main import create_app
from app.models import (
    AiProvider,
    AiStatus,
    CraftPatternAnalysisPreviewRequest,
    CraftPatternAsset,
    CraftPatternAssetType,
    CraftPatternDimension,
    CraftPatternEvidence,
    CraftPatternFusionPreviewRequest,
    CraftPatternItem,
    CraftPatternLifecycleState,
    CraftPatternMapDraft,
    CraftPatternMapEvidenceDraft,
    CraftPatternMapItemDraft,
    CraftPatternMaterial,
    CraftPatternReductionDraft,
    CraftPatternReductionItemDraft,
    CreateProjectRequest,
    Genre,
    ImportReferenceWorkRequest,
    ReferenceRightsBasis,
    SubmitCraftPatternAnalysisRequest,
    SubmitCraftPatternFusionRequest,
    UpdateCraftPatternLifecycleRequest,
)
from app.project_trash.models import MoveToTrashRequest, RestoreProjectRequest
from app.project_trash.service import ProjectTrashService
from app.providers import ProviderCallMetrics, ProviderUsage, UpdateModelProfileRequest
from app.providers.models import AiErrorCategory, CreateModelProfileRequest, ProviderKind
from app.providers.repository import ModelProfileRepository
from app.repository import ProjectRepository, StaleRevisionError


def test_evidence_span_accepts_one_normalized_match_but_keeps_source_offsets() -> None:
    source = "山门之外，顾长安握住第１２３枚铜钱，听见钟声。"
    start, end = _unique_source_span(source, "顾长安握住第123枚铜钱")

    assert source[start:end] == "顾长安握住第１２３枚铜钱"

    expanded_source = "序章Straße尽头的钟声再次响起"
    start, end = _unique_source_span(
        expanded_source, "STRASSE尽头的钟声再次响起"
    )
    assert expanded_source[start:end] == "Straße尽头的钟声再次响起"


def test_evidence_span_rejects_multiple_normalized_matches() -> None:
    source = "顾长安握住第１２３枚铜钱。顾长安握住第123枚铜钱。"

    with pytest.raises(InvalidCraftPatternError, match="evidence_not_unique"):
        _unique_source_span(source, "顾长安握住第1²３枚铜钱")

    with pytest.raises(InvalidCraftPatternError, match="evidence_not_found"):
        _unique_source_span(
            "顾长安紧" + "。" * 241 + "握住铜钱", "顾长安紧握住铜钱"
        )


def test_source_evidence_anchors_are_stable_bounded_source_spans() -> None:
    source = (
        "第一章 山雨\n"
        + "少年沿着石阶向上，山门后的钟声一次比一次更近。" * 18
        + "\n他在雨里停下，记住了屋檐下那句警告。"
    )

    anchors = _source_evidence_anchors(source)

    assert anchors == _source_evidence_anchors(source)
    assert len(anchors) > 1
    assert [anchor.id for anchor in anchors] == [
        f"E{index:04d}" for index in range(1, len(anchors) + 1)
    ]
    assert all(anchor.text == source[anchor.start : anchor.end] for anchor in anchors)
    assert all(8 <= len(anchor.text) <= 240 for anchor in anchors)


def test_map_output_schema_uses_source_anchor_ids_instead_of_freeform_quotes() -> None:
    evidence_schema = CraftPatternMapEvidenceDraft.model_json_schema()

    assert "source_anchor_id" in evidence_schema["properties"]
    assert "source_anchor_id" in evidence_schema["required"]
    assert "evidence_text" not in evidence_schema["properties"]
    assert CraftPatternMapEvidenceDraft(
        work_id="work",
        segment_id="segment",
        source_anchor_id="e12",
        evidence_summary="抽象功能",
        confidence=0.9,
    ).source_anchor_id == "E0012"


def test_reduction_context_uses_short_local_refs_without_persisted_evidence_metadata() -> None:
    materials: list[CraftPatternMaterial] = []
    canonical_ids: list[str] = []
    for material_index in range(10):
        craft_items: list[CraftPatternItem] = []
        for item_index, dimension in enumerate(CraftPatternDimension):
            evidence: list[CraftPatternEvidence] = []
            for evidence_index in range(4):
                evidence_id = str(uuid4())
                canonical_ids.append(evidence_id)
                evidence.append(
                    CraftPatternEvidence(
                        id=evidence_id,
                        work_id=str(uuid4()),
                        work_title="参考作品",
                        segment_id=str(uuid4()),
                        stage_label=f"第 {material_index + 1} 阶段",
                        chapter_label=f"第 {item_index + 1} 章",
                        absolute_start_char=evidence_index * 100,
                        absolute_end_char=evidence_index * 100 + 80,
                        evidence_summary="只保留抽象叙事功能",
                        evidence_sha256="a" * 64,
                        confidence=0.9,
                    )
                )
            craft_items.append(
                CraftPatternItem(
                    dimension=dimension,
                    name=f"{dimension.value} technique",
                    observation="阶段观察" * 20,
                    transferable_rule="可迁移规则" * 20,
                    adaptation_risk="改编风险" * 10,
                    evidence=evidence,
                )
            )
        materials.append(
            CraftPatternMaterial(
                title=f"处理块 {material_index + 1}",
                summary="抽象技法摘要",
                craft_items=craft_items,
            )
        )

    compact, allowed = _compact_reduction_materials(materials)
    serialized = canonical_json(compact).decode("utf-8")

    assert len(allowed) == len(canonical_ids)
    assert set(allowed) == {
        f"R{ordinal:06d}" for ordinal in range(1, len(canonical_ids) + 1)
    }
    assert not any(evidence_id in serialized for evidence_id in canonical_ids)
    assert "evidence_sha256" not in serialized
    assert "absolute_start_char" not in serialized
    assert len(serialized) < 180_000


def test_reduction_allows_one_source_anchor_to_support_multiple_abstract_uses() -> None:
    evidence = CraftPatternEvidence(
        id=str(uuid4()),
        work_id=str(uuid4()),
        work_title="参考作品",
        segment_id=str(uuid4()),
        stage_label="第 1 阶段",
        chapter_label="第 1 章",
        absolute_start_char=10,
        absolute_end_char=90,
        evidence_summary="作为钩子",
        evidence_sha256="b" * 64,
        confidence=0.9,
    )
    second_use = evidence.model_copy(
        update={"evidence_summary": "作为信息差", "confidence": 0.8}
    )
    material = CraftPatternMaterial(
        title="同一证据的多重功能",
        summary="来源身份不变，抽象用途可不同。",
        craft_items=[
            CraftPatternItem(
                dimension=CraftPatternDimension.HOOK_MECHANICS,
                name="钩子",
                observation="引出问题",
                transferable_rule="先抛结果",
                adaptation_risk="避免模仿",
                evidence=[evidence],
            ),
            CraftPatternItem(
                dimension=CraftPatternDimension.INFORMATION_REVEAL,
                name="信息差",
                observation="延迟解答",
                transferable_rule="分层揭示",
                adaptation_risk="避免拖沓",
                evidence=[second_use],
            ),
        ],
    )

    _compact, allowed = _compact_reduction_materials([material])

    assert list(allowed) == ["R000001"]
    assert allowed["R000001"] == evidence

    forged_source = evidence.model_copy(update={"absolute_end_char": 91})
    forged_material = material.model_copy(
        update={
            "craft_items": [
                material.craft_items[0],
                material.craft_items[1].model_copy(update={"evidence": [forged_source]}),
            ]
        }
    )
    with pytest.raises(InvalidCraftPatternError, match="evidence_identity_collision"):
        _compact_reduction_materials([forged_material])


class CraftGateway:
    input_cost_microusd_per_million = 1_000_000
    output_cost_microusd_per_million = 1_000_000

    def __init__(self, *, profile_id: str | None = None) -> None:
        self.call_count = 0
        self.contexts: list[str] = []
        self.on_call: Callable[[int], None] | None = None
        self.fusion_first_source_only = False
        self.profile_id = profile_id
        self.map_anchor_override: str | None = None

    def status(self) -> AiStatus:
        return AiStatus(
            configured=True,
            provider=AiProvider.OPENAI,
            model="craft-test-v2",
            key_source="test",
            profile_id=self.profile_id,
            profile_name="拆书测试线路" if self.profile_id is not None else None,
        )

    def _called(self, context_text: str) -> None:
        self.call_count += 1
        self.contexts.append(context_text)
        if self.on_call is not None:
            self.on_call(self.call_count)

    def analyze_craft_pattern_chunk(self, context_text: str) -> CraftPatternMapDraft:
        self._called(context_text)
        value = json.loads(context_text)
        source = value["source"]
        anchor_id = self.map_anchor_override or value["evidence_catalog"][0][
            "source_anchor_id"
        ]
        return CraftPatternMapDraft(
            title="阶段处理块",
            summary="抽象技法观察",
            craft_items=[
                CraftPatternMapItemDraft(
                    dimension=dimension,
                    name=f"{dimension.value} technique",
                    observation=f"{dimension.value} observation",
                    transferable_rule=f"{dimension.value} transferable rule",
                    adaptation_risk=f"{dimension.value} adaptation risk",
                    evidence=[
                        CraftPatternMapEvidenceDraft(
                            work_id=source["work_id"],
                            segment_id=source["segment_id"],
                            source_anchor_id=anchor_id,
                            evidence_summary="abstract evidence function",
                            confidence=0.9,
                        )
                    ],
                )
                for dimension in CraftPatternDimension
            ],
        )

    def _reduce(self, context_text: str, title: str) -> CraftPatternReductionDraft:
        self._called(context_text)
        value = json.loads(context_text)
        evidence_by_segment: dict[str, str] = {}
        for material in value["materials"]:
            for item in material["craft_items"]:
                for evidence in item["evidence"]:
                    evidence_by_segment.setdefault(evidence["stage_label"], evidence["id"])
        evidence_ids = list(evidence_by_segment.values())
        return CraftPatternReductionDraft(
            title=title,
            summary="抽象演变规律",
            craft_items=[
                CraftPatternReductionItemDraft(
                    dimension=dimension,
                    name=f"{dimension.value} synthesis",
                    observation=f"{dimension.value} abstract observation",
                    transferable_rule=f"{dimension.value} abstract rule",
                    adaptation_risk=f"{dimension.value} recomposition risk",
                    evidence_ids=(
                        evidence_ids[index :: len(CraftPatternDimension)]
                        or [evidence_ids[index % len(evidence_ids)]]
                    ),
                )
                for index, dimension in enumerate(CraftPatternDimension)
            ],
        )

    def reduce_craft_pattern_stage(
        self, context_text: str
    ) -> CraftPatternReductionDraft:
        return self._reduce(context_text, "阶段卡")

    def evolve_craft_pattern_book(
        self, context_text: str
    ) -> CraftPatternReductionDraft:
        return self._reduce(context_text, "单书演变")

    def fuse_craft_pattern_assets(
        self, context_text: str
    ) -> CraftPatternReductionDraft:
        self._called(context_text)
        value = json.loads(context_text)
        evidence_by_parent: list[str] = []
        for asset in value["source_asset_versions"]:
            selected: str | None = None
            for item in asset["craft_items"]:
                for evidence in item["evidence"]:
                    selected = evidence["id"]
                    break
                if selected is not None:
                    break
            assert selected is not None
            evidence_by_parent.append(selected)
        evidence_ids = list(dict.fromkeys(evidence_by_parent))
        assert len(evidence_ids) >= 2
        if self.fusion_first_source_only:
            evidence_ids = evidence_ids[:1]
        return CraftPatternReductionDraft(
            title="多书融合",
            summary="跨作品抽象融合规律",
            craft_items=[
                CraftPatternReductionItemDraft(
                    dimension=dimension,
                    name=f"{dimension.value} fusion",
                    observation=f"{dimension.value} cross-book observation",
                    transferable_rule=f"{dimension.value} cross-book rule",
                    adaptation_risk=f"{dimension.value} recomposition risk",
                    evidence_ids=evidence_ids,
                )
                for dimension in CraftPatternDimension
            ],
        )


def _content(size: int, marker: str) -> str:
    blocks: list[str] = []
    index = 0
    total = 0
    while total < size:
        block = f"{marker}{index:08d}abcdefghijklmnopqrstuvwxyz\n"
        blocks.append(block)
        total += len(block)
        index += 1
    return "".join(blocks)[:size]


def _system(
    path: Path,
    *,
    manual_retry: bool = False,
) -> tuple[ProjectRepository, JobRepository, CraftPatternService, JobRuntime, CraftGateway, str]:
    database = Database(path)
    database.initialize()
    repository = ProjectRepository(database)
    project_id = repository.create_project(
        CreateProjectRequest(
            title="写作模式 v2",
            genre=Genre.URBAN_REBIRTH,
            rebirth_year=1998,
            rebirth_location="福建南平",
        )
    ).project.id
    jobs = JobRepository(database)
    gateway = CraftGateway()
    service = CraftPatternService(
        repository,
        jobs,
        AiGatewayManager(cast(AiGateway, gateway)),
        **({"retry_delays": (), "resume_delays": ()} if manual_retry else {}),
    )
    runtime = JobRuntime(jobs, {JobKind.REFERENCE_FUSION: service.handle})
    return repository, jobs, service, runtime, gateway, project_id


def _profiled_system(
    path: Path,
) -> tuple[
    ProjectRepository,
    JobRepository,
    CraftPatternService,
    JobRuntime,
    CraftGateway,
    AiGatewayManager,
    ModelProfileRepository,
    str,
]:
    database = Database(path)
    database.initialize()
    repository = ProjectRepository(database)
    project_id = repository.create_project(
        CreateProjectRequest(
            title="带持久化线路的写作模式",
            genre=Genre.URBAN_REBIRTH,
            rebirth_year=1998,
            rebirth_location="福建南平",
        )
    ).project.id
    jobs = JobRepository(database)
    profiles = ModelProfileRepository(database)
    profile = profiles.create_profile(
        CreateModelProfileRequest(
            name="拆书测试线路",
            provider=ProviderKind.OPENAI,
            base_url="https://api.openai.com/v1",
            model="craft-test-v2",
            input_cost_microusd_per_million=1_000_000,
            output_cost_microusd_per_million=1_000_000,
        )
    )
    gateway = CraftGateway(profile_id=profile.id)
    manager = AiGatewayManager(cast(AiGateway, gateway))
    service = CraftPatternService(repository, jobs, manager, profiles)
    runtime = JobRuntime(jobs, {JobKind.REFERENCE_FUSION: service.handle})
    return (
        repository,
        jobs,
        service,
        runtime,
        gateway,
        manager,
        profiles,
        project_id,
    )


def _import(
    repository: ProjectRepository,
    project_id: str,
    *,
    size: int,
    marker: str,
    segment_size: int,
) -> tuple[str, list[str]]:
    work = repository.import_reference_work(
        project_id,
        ImportReferenceWorkRequest(
            title=f"自有作品 {marker}",
            source_filename=f"{marker}.txt",
            rights_basis=ReferenceRightsBasis.SELF_OWNED,
            segment_target_characters=segment_size,
            content=_content(size, marker),
        ),
    )
    return work.id, [segment.id for segment in work.segments]


def _start_analysis(
    service: CraftPatternService, project_id: str, segment_ids: list[str], focus: str = "",
) -> Job:
    request = CraftPatternAnalysisPreviewRequest(
        selected_segment_ids=segment_ids, author_focus=focus,
    )
    preview = service.preview_analysis(project_id, request)
    return service.submit_analysis(
        project_id,
        SubmitCraftPatternAnalysisRequest(
            **request.model_dump(),
            confirm_external_processing=True,
            max_estimated_cost_microusd=preview.estimated_cost_microusd,
            expected_preflight_sha256=preview.preflight_sha256,
        ),
    )


def _abstract_evidence(
    *, work_id: str, segment_id: str, work_title: str, ordinal: int
) -> CraftPatternEvidence:
    return CraftPatternEvidence(
        id=str(uuid4()),
        work_id=work_id,
        work_title=work_title,
        segment_id=segment_id,
        stage_label=f"第 {ordinal} 阶段",
        chapter_label=None,
        absolute_start_char=ordinal * 10,
        absolute_end_char=ordinal * 10 + 8,
        evidence_summary=f"阶段 {ordinal} 的抽象证据功能",
        evidence_sha256=sha256(f"evidence-{segment_id}".encode()).hexdigest(),
        confidence=0.9,
    )


def _abstract_material(
    title: str, evidences: list[CraftPatternEvidence]
) -> CraftPatternMaterial:
    dimensions = list(CraftPatternDimension)
    return CraftPatternMaterial(
        title=title,
        summary="仅含结构化抽象规律",
        craft_items=[
            CraftPatternItem(
                dimension=dimension,
                name=f"{title}-{dimension.value}",
                observation=f"{dimension.value} abstract observation",
                transferable_rule=f"{dimension.value} transferable rule",
                adaptation_risk=f"{dimension.value} adaptation risk",
                evidence=(
                    evidences[index :: len(dimensions)]
                    or [evidences[index % len(evidences)]]
                ),
            )
            for index, dimension in enumerate(dimensions)
        ],
    )


def _materialize_abstract_book(
    repository: ProjectRepository,
    project_id: str,
    *,
    segment_count: int,
    marker: str,
) -> CraftPatternAsset:
    assets = CraftPatternRepository(repository.database)
    work_id = str(uuid4())
    work_title = f"已净化作品 {marker}"
    segment_ids = [str(uuid4()) for _ in range(segment_count)]
    evidences = [
        _abstract_evidence(
            work_id=work_id,
            segment_id=segment_id,
            work_title=work_title,
            ordinal=index,
        )
        for index, segment_id in enumerate(segment_ids, start=1)
    ]
    stage_assets = []
    for index, (segment_id, evidence) in enumerate(
        zip(segment_ids, evidences, strict=True), start=1
    ):
        stage_assets.append(
            assets.materialize_and_link(
                project_id=project_id,
                asset_type=CraftPatternAssetType.STAGE,
                generation_fingerprint_sha256=sha256(
                    f"{marker}-stage-{index}".encode()
                ).hexdigest(),
                source_fingerprint_sha256=sha256(
                    f"{marker}-source-{index}".encode()
                ).hexdigest(),
                source_job_id=None,
                output_ordinal=index - 1,
                source_work_ids=[work_id],
                source_segment_ids=[segment_id],
                source_asset_version_ids=[],
                material=_abstract_material(f"阶段 {index}", [evidence]),
                author_focus="",
                provider="test",
                provider_profile_id=None,
                profile_revision=None,
                model="abstract-fixture",
            )
        )
    return assets.materialize_and_link(
        project_id=project_id,
        asset_type=CraftPatternAssetType.BOOK_EVOLUTION,
        generation_fingerprint_sha256=sha256(f"{marker}-book".encode()).hexdigest(),
        source_fingerprint_sha256=sha256(
            f"{marker}-book-source".encode()
        ).hexdigest(),
        source_job_id=None,
        output_ordinal=segment_count,
        source_work_ids=[work_id],
        source_segment_ids=segment_ids,
        source_asset_version_ids=[asset.id for asset in stage_assets],
        material=_abstract_material(f"单书 {marker}", evidences),
        author_focus="",
        provider="test",
        provider_profile_id=None,
        profile_revision=None,
        model="abstract-fixture",
    )


@pytest.mark.parametrize(
    ("size", "segment_size", "expected_stages", "expected_calls"),
    [
        (30_000, 100_000, 1, 3),
        (500_000, 500_000, 1, 12),
        (3_000_000, 500_000, 6, 67),
    ],
)
def test_preflight_plans_long_work_at_three_levels(
    tmp_path: Path,
    size: int,
    segment_size: int,
    expected_stages: int,
    expected_calls: int,
) -> None:
    repository, _jobs, service, _runtime, _gateway, project_id = _system(
        tmp_path / f"plan-{size}.db"
    )
    _work_id, segment_ids = _import(
        repository,
        project_id,
        size=size,
        marker="A",
        segment_size=segment_size,
    )

    preview = service.preview_analysis(
        project_id,
        CraftPatternAnalysisPreviewRequest(selected_segment_ids=segment_ids),
    )

    assert preview.stage_card_count == expected_stages
    assert preview.book_evolution_count == 1
    assert preview.map_calls == expected_calls - expected_stages - 1
    assert preview.planned_calls == expected_calls
    assert preview.uncached_calls == expected_calls


def test_analysis_is_single_work_and_materializes_stage_then_book(
    tmp_path: Path,
) -> None:
    repository, jobs, service, runtime, gateway, project_id = _system(
        tmp_path / "analysis.db"
    )
    _first_work, first_ids = _import(
        repository, project_id, size=60_000, marker="A", segment_size=100_000
    )
    _second_work, second_ids = _import(
        repository, project_id, size=60_000, marker="B", segment_size=100_000
    )
    with pytest.raises(InvalidCraftPatternError, match="single_work_required"):
        service.preview_analysis(
            project_id,
            CraftPatternAnalysisPreviewRequest(
                selected_segment_ids=[first_ids[0], second_ids[0]]
            ),
        )

    preview = service.preview_analysis(
        project_id,
        CraftPatternAnalysisPreviewRequest(selected_segment_ids=first_ids),
    )
    job = service.submit_analysis(
        project_id,
        SubmitCraftPatternAnalysisRequest(
            selected_segment_ids=first_ids,
            confirm_external_processing=True,
            max_estimated_cost_microusd=preview.estimated_cost_microusd,
            expected_preflight_sha256=preview.preflight_sha256,
        ),
    )
    assert (
        jobs.load_input(job.id)["map_evidence_protocol_version"]
        == CRAFT_MAP_EVIDENCE_PROTOCOL_VERSION
    )
    assert job.workflow == CRAFT_ANALYSIS_WORKFLOW
    assert runtime.run_once() is True
    assert jobs.get_job(job.id).state == JobState.SUCCEEDED
    assets = CraftPatternRepository(repository.database).get_job_assets(job.id)
    assert [asset.asset_type.value for asset in assets] == ["stage", "book_evolution"]
    assert assets[1].source_asset_version_ids == [assets[0].id]
    assert gateway.call_count == preview.uncached_calls
    with repository.database.connect() as connection:
        persisted = "\n".join(
            str(row[0])
            for row in connection.execute(
                "SELECT craft_items_json FROM craft_pattern_assets"
            ).fetchall()
        )
    assert "evidence_text" not in persisted
    assert _content(60_000, "A")[:100] not in persisted
    with repository.database.connect() as connection:
        cache_metadata = [
            json.loads(str(row[0]))
            for row in connection.execute(
                "SELECT metadata_json FROM reference_analysis_cache"
            ).fetchall()
        ]
    assert cache_metadata
    assert all(
        item["map_evidence_protocol_version"]
        == CRAFT_MAP_EVIDENCE_PROTOCOL_VERSION
        for item in cache_metadata
    )


def test_invalid_anchor_retry_resumes_at_failed_chunk_and_preserves_artifacts(
    tmp_path: Path,
) -> None:
    repository, jobs, service, runtime, gateway, project_id = _system(
        tmp_path / "anchor-retry.db", manual_retry=True
    )
    _work_id, segment_ids = _import(
        repository, project_id, size=120_000, marker="A", segment_size=500_000
    )
    preview = service.preview_analysis(
        project_id,
        CraftPatternAnalysisPreviewRequest(selected_segment_ids=segment_ids),
    )
    job = service.submit_analysis(
        project_id,
        SubmitCraftPatternAnalysisRequest(
            selected_segment_ids=segment_ids,
            confirm_external_processing=True,
            max_estimated_cost_microusd=preview.estimated_cost_microusd,
            expected_preflight_sha256=preview.preflight_sha256,
        ),
    )

    # Simulate the persisted task created before source-anchor-v1 shipped.
    legacy_input = jobs.load_input(job.id)
    assert (
        legacy_input.pop("map_evidence_protocol_version")
        == CRAFT_MAP_EVIDENCE_PROTOCOL_VERSION
    )
    with repository.database.connect() as connection:
        connection.execute(
            "UPDATE jobs SET input_json = ? WHERE id = ?",
            (
                json.dumps(
                    legacy_input,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                job.id,
            ),
        )

    gateway.on_call = lambda call_number: (
        setattr(gateway, "map_anchor_override", "E9999")
        if call_number == 3
        else None
    )
    assert runtime.run_once() is True
    failed = jobs.get_job(job.id)
    assert failed.state == JobState.FAILED
    assert failed.progress_current == 2
    assert failed.error_code == "invalid_response_invalid_evidence_reference"
    completed_artifacts = jobs.get_job_detail(job.id).artifacts
    assert len(completed_artifacts) == 2
    preserved_artifacts = {
        artifact.artifact_key: (artifact.id, artifact.payload_sha256)
        for artifact in completed_artifacts
    }
    with repository.database.connect() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM reference_analysis_cache"
        ).fetchone()[0] == 0

    gateway.on_call = None
    gateway.map_anchor_override = None
    assert jobs.retry_job(job.id).state == JobState.QUEUED
    assert runtime.run_once() is True

    completed = jobs.get_job(job.id)
    assert completed.state == JobState.SUCCEEDED
    assert completed.progress_current == completed.progress_total
    assert gateway.call_count == preview.uncached_calls + 1
    resumed_artifacts = jobs.get_job_detail(job.id).artifacts
    assert {
        artifact.artifact_key: (artifact.id, artifact.payload_sha256)
        for artifact in resumed_artifacts
        if artifact.artifact_key in preserved_artifacts
    } == preserved_artifacts
    with repository.database.connect() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM reference_analysis_cache"
        ).fetchone()[0] == 0


def test_stage_reduction_failure_reports_real_step_and_resumes_after_maps(
    tmp_path: Path,
) -> None:
    repository, jobs, service, runtime, gateway, project_id = _system(
        tmp_path / "stage-reduction-retry.db", manual_retry=True
    )
    _work_id, segment_ids = _import(
        repository,
        project_id,
        size=500_000,
        marker="A",
        segment_size=500_000,
    )
    preview = service.preview_analysis(
        project_id,
        CraftPatternAnalysisPreviewRequest(selected_segment_ids=segment_ids),
    )
    assert preview.map_calls >= 10
    job = service.submit_analysis(
        project_id,
        SubmitCraftPatternAnalysisRequest(
            selected_segment_ids=segment_ids,
            confirm_external_processing=True,
            max_estimated_cost_microusd=preview.estimated_cost_microusd,
            expected_preflight_sha256=preview.preflight_sha256,
        ),
    )

    def fail_first_stage(call_number: int) -> None:
        if call_number == preview.map_calls + 1:
            raise AiProviderError(
                "fixture stage response failed",
                category=AiErrorCategory.INVALID_RESPONSE,
                safe_message="模型返回内容不符合要求，可重试当前阶段",
            )

    gateway.on_call = fail_first_stage
    assert runtime.run_once() is True
    failed = jobs.get_job(job.id)
    assert failed.state == JobState.FAILED
    assert failed.progress_current == preview.map_calls
    assert failed.current_step == "归纳 50 万字阶段卡"
    preserved_artifacts = {
        artifact.artifact_key: artifact.payload_sha256
        for artifact in jobs.get_job_detail(job.id).artifacts
    }
    assert len(preserved_artifacts) == preview.map_calls

    gateway.on_call = None
    assert jobs.retry_job(job.id).state == JobState.QUEUED
    assert runtime.run_once() is True
    completed = jobs.get_job(job.id)
    assert completed.state == JobState.SUCCEEDED
    assert gateway.call_count == preview.uncached_calls + 1
    assert {
        artifact.artifact_key: artifact.payload_sha256
        for artifact in jobs.get_job_detail(job.id).artifacts
        if artifact.artifact_key in preserved_artifacts
    } == preserved_artifacts


def test_active_persisted_profile_without_task_default_keeps_revision_snapshot(
    tmp_path: Path,
) -> None:
    (
        repository,
        jobs,
        service,
        runtime,
        gateway,
        _manager,
        profiles,
        project_id,
    ) = _profiled_system(tmp_path / "active-profile-fallback.db")
    _work_id, segment_ids = _import(
        repository, project_id, size=30_000, marker="A", segment_size=100_000
    )
    profile = profiles.list_profiles()[0]

    preview = service.preview_analysis(
        project_id,
        CraftPatternAnalysisPreviewRequest(selected_segment_ids=segment_ids),
    )
    job = service.submit_analysis(
        project_id,
        SubmitCraftPatternAnalysisRequest(
            selected_segment_ids=segment_ids,
            confirm_external_processing=True,
            max_estimated_cost_microusd=preview.estimated_cost_microusd,
            expected_preflight_sha256=preview.preflight_sha256,
        ),
    )

    assert jobs.load_input(job.id)["profile"]["revision"] == profile.revision
    assert runtime.run_once() is True
    assert jobs.get_job(job.id).state == JobState.SUCCEEDED
    assert gateway.call_count == preview.uncached_calls


def test_inactive_unchanged_profile_can_be_reactivated_and_resumed(
    tmp_path: Path,
) -> None:
    (
        repository,
        jobs,
        service,
        runtime,
        gateway,
        manager,
        profiles,
        project_id,
    ) = _profiled_system(tmp_path / "profile-reactivation.db")
    _work_id, segment_ids = _import(
        repository, project_id, size=30_000, marker="A", segment_size=100_000
    )
    preview = service.preview_analysis(
        project_id,
        CraftPatternAnalysisPreviewRequest(selected_segment_ids=segment_ids),
    )
    job = service.submit_analysis(
        project_id,
        SubmitCraftPatternAnalysisRequest(
            selected_segment_ids=segment_ids,
            confirm_external_processing=True,
            max_estimated_cost_microusd=preview.estimated_cost_microusd,
            expected_preflight_sha256=preview.preflight_sha256,
        ),
    )
    profile = profiles.list_profiles()[0]

    manager.unload_profile(profile.id)
    assert runtime.run_once() is True
    interrupted = jobs.get_job(job.id)
    assert interrupted.state == JobState.INTERRUPTED
    assert interrupted.error_code == "profile_not_active"
    assert gateway.call_count == 0

    service.manager = AiGatewayManager(
        cast(AiGateway, CraftGateway(profile_id=profile.id))
    )
    resumed = jobs.retry_job(job.id)
    assert resumed.state == JobState.QUEUED
    assert runtime.run_once() is True
    assert jobs.get_job(job.id).state == JobState.SUCCEEDED


def test_full_cache_needs_no_consent_and_focus_reuses_only_map(
    tmp_path: Path,
) -> None:
    repository, jobs, service, runtime, gateway, project_id = _system(
        tmp_path / "cache.db"
    )
    _work, segment_ids = _import(
        repository, project_id, size=120_000, marker="A", segment_size=500_000
    )
    preview = service.preview_analysis(
        project_id,
        CraftPatternAnalysisPreviewRequest(selected_segment_ids=segment_ids),
    )
    first = service.submit_analysis(
        project_id,
        SubmitCraftPatternAnalysisRequest(
            selected_segment_ids=segment_ids,
            confirm_external_processing=True,
            max_estimated_cost_microusd=preview.estimated_cost_microusd,
            expected_preflight_sha256=preview.preflight_sha256,
        ),
    )
    runtime.run_once()
    assert jobs.get_job(first.id).state == JobState.SUCCEEDED
    calls = gateway.call_count

    full_hit = service.preview_analysis(
        project_id,
        CraftPatternAnalysisPreviewRequest(selected_segment_ids=segment_ids),
    )
    assert full_hit.uncached_calls == 0
    assert full_hit.estimated_cost_microusd == 0
    cached_job = service.submit_analysis(
        project_id,
        SubmitCraftPatternAnalysisRequest(
            selected_segment_ids=segment_ids,
            expected_preflight_sha256=full_hit.preflight_sha256,
        ),
    )
    runtime.run_once()
    assert jobs.get_job(cached_job.id).state == JobState.SUCCEEDED
    assert gateway.call_count == calls

    changed_focus = service.preview_analysis(
        project_id,
        CraftPatternAnalysisPreviewRequest(
            selected_segment_ids=segment_ids,
            author_focus="重点观察情绪兑现",
        ),
    )
    assert changed_focus.cache_hit_calls == changed_focus.map_calls
    assert changed_focus.uncached_calls == 2


def test_fusion_uses_immutable_assets_after_raw_sources_are_purged(
    tmp_path: Path,
) -> None:
    repository, jobs, service, runtime, gateway, project_id = _system(
        tmp_path / "fusion.db"
    )
    book_assets = []
    work_ids = []
    for marker in ("A", "B"):
        work_id, segment_ids = _import(
            repository, project_id, size=60_000, marker=marker, segment_size=100_000
        )
        work_ids.append(work_id)
        preview = service.preview_analysis(
            project_id,
            CraftPatternAnalysisPreviewRequest(selected_segment_ids=segment_ids),
        )
        job = service.submit_analysis(
            project_id,
            SubmitCraftPatternAnalysisRequest(
                selected_segment_ids=segment_ids,
                confirm_external_processing=True,
                max_estimated_cost_microusd=preview.estimated_cost_microusd,
                expected_preflight_sha256=preview.preflight_sha256,
            ),
        )
        runtime.run_once()
        book_assets.append(CraftPatternRepository(repository.database).get_job_assets(job.id)[1])
    for work_id in work_ids:
        repository.purge_reference_work(work_id)

    fusion_preview = service.preview_fusion(
        project_id,
        CraftPatternFusionPreviewRequest(
            selected_asset_version_ids=[asset.id for asset in book_assets]
        ),
    )
    fusion_job = service.submit_fusion(
        project_id,
        SubmitCraftPatternFusionRequest(
            selected_asset_version_ids=[asset.id for asset in book_assets],
            confirm_external_processing=True,
            max_estimated_cost_microusd=fusion_preview.estimated_cost_microusd,
            expected_preflight_sha256=fusion_preview.preflight_sha256,
        ),
    )
    assert fusion_job.workflow == CRAFT_FUSION_WORKFLOW
    assert runtime.run_once() is True
    assert jobs.get_job(fusion_job.id).state == JobState.SUCCEEDED
    fusion_assets = CraftPatternRepository(repository.database).get_job_assets(fusion_job.id)
    assert [asset.asset_type.value for asset in fusion_assets] == ["fusion_material"]
    fusion_context = gateway.contexts[-1]
    assert "reference_text" not in fusion_context
    assert _content(60_000, "A")[:100] not in fusion_context


def test_v13_archive_restores_asset_parent_closure_without_raw_text(
    tmp_path: Path,
) -> None:
    repository, _jobs, service, runtime, _gateway, project_id = _system(
        tmp_path / "archive-source.db"
    )
    work_id, segment_ids = _import(
        repository, project_id, size=60_000, marker="A", segment_size=100_000
    )
    preview = service.preview_analysis(
        project_id,
        CraftPatternAnalysisPreviewRequest(selected_segment_ids=segment_ids),
    )
    service.submit_analysis(
        project_id,
        SubmitCraftPatternAnalysisRequest(
            selected_segment_ids=segment_ids,
            confirm_external_processing=True,
            max_estimated_cost_microusd=preview.estimated_cost_microusd,
            expected_preflight_sha256=preview.preflight_sha256,
        ),
    )
    runtime.run_once()
    repository.purge_reference_work(work_id)
    archive_service = ProjectArchiveService(repository.database)
    archive = archive_service.export_project(project_id)
    assert archive["format_version"] == 18
    assert archive["tables"]["reference_works"] == []
    assert len(archive["tables"]["craft_pattern_assets"]) == 2

    restored_same = archive_service.import_project(canonical_json(archive))
    same_assets = CraftPatternRepository(repository.database).get_assets_for_project(
        restored_same
    )
    assert len(same_assets) == 2

    fresh_database = Database(tmp_path / "archive-fresh.db")
    fresh_database.initialize()
    restored_fresh = ProjectArchiveService(fresh_database).import_project(
        canonical_json(archive)
    )
    fresh_assets = CraftPatternRepository(fresh_database).get_assets_for_project(
        restored_fresh
    )
    assert len(fresh_assets) == 2
    book = next(asset for asset in fresh_assets if asset.asset_type.value == "book_evolution")
    stage = next(asset for asset in fresh_assets if asset.asset_type.value == "stage")
    assert book.source_asset_version_ids == [stage.id]


def test_worker_validates_all_promised_cache_hits_before_any_billable_call(
    tmp_path: Path,
) -> None:
    repository, jobs, service, runtime, gateway, project_id = _system(
        tmp_path / "promised-cache-race.db"
    )
    _work_id, segment_ids = _import(
        repository, project_id, size=220_000, marker="A", segment_size=100_000
    )
    initial_preview = service.preview_analysis(
        project_id,
        CraftPatternAnalysisPreviewRequest(selected_segment_ids=segment_ids),
    )
    initial_job = service.submit_analysis(
        project_id,
        SubmitCraftPatternAnalysisRequest(
            selected_segment_ids=segment_ids,
            confirm_external_processing=True,
            max_estimated_cost_microusd=initial_preview.estimated_cost_microusd,
            expected_preflight_sha256=initial_preview.preflight_sha256,
        ),
    )
    runtime.run_once()
    assert jobs.get_job(initial_job.id).state == JobState.SUCCEEDED
    initial_nodes = jobs.load_input(initial_job.id)["nodes"]
    stage_nodes = [node for node in initial_nodes if node["level"] == "segment"]
    assert len(stage_nodes) >= 2
    book_node = next(node for node in initial_nodes if node["level"] == "book")
    with repository.database.connect() as connection:
        connection.execute(
            "DELETE FROM reference_analysis_cache WHERE cache_key IN (?, ?)",
            (stage_nodes[0]["cache_key"], book_node["cache_key"]),
        )

    preview = service.preview_analysis(
        project_id,
        CraftPatternAnalysisPreviewRequest(selected_segment_ids=segment_ids),
    )
    job = service.submit_analysis(
        project_id,
        SubmitCraftPatternAnalysisRequest(
            selected_segment_ids=segment_ids,
            confirm_external_processing=True,
            max_estimated_cost_microusd=preview.estimated_cost_microusd,
            expected_preflight_sha256=preview.preflight_sha256,
        ),
    )
    planned_nodes = jobs.load_input(job.id)["nodes"]
    first_miss = next(
        index
        for index, node in enumerate(planned_nodes)
        if not node["promised_cache_hit"]
    )
    later_hit = next(
        node
        for node in planned_nodes[first_miss + 1 :]
        if node["promised_cache_hit"]
    )
    with repository.database.connect() as connection:
        connection.execute(
            "DELETE FROM reference_analysis_cache WHERE cache_key = ?",
            (later_hit["cache_key"],),
        )
    calls_before = gateway.call_count

    assert runtime.run_once() is True
    failed = jobs.get_job(job.id)
    assert failed.state == JobState.FAILED
    assert failed.error_code == "preflight_cache_changed"
    assert gateway.call_count == calls_before


def test_unpromised_invalid_cache_is_ignored_and_confirmed_miss_runs(
    tmp_path: Path,
) -> None:
    repository, jobs, service, runtime, gateway, project_id = _system(
        tmp_path / "surprise-cache.db"
    )
    work_id, segment_ids = _import(
        repository, project_id, size=30_000, marker="A", segment_size=100_000
    )
    preview = service.preview_analysis(
        project_id,
        CraftPatternAnalysisPreviewRequest(selected_segment_ids=segment_ids),
    )
    job = service.submit_analysis(
        project_id,
        SubmitCraftPatternAnalysisRequest(
            selected_segment_ids=segment_ids,
            confirm_external_processing=True,
            max_estimated_cost_microusd=preview.estimated_cost_microusd,
            expected_preflight_sha256=preview.preflight_sha256,
        ),
    )
    first_node = jobs.load_input(job.id)["nodes"][0]
    repository.put_reference_analysis_cache(
        cache_key=first_node["cache_key"],
        asset_level=first_node["level"],
        reference_work_id=work_id,
        source_fingerprint_sha256=first_node["source_fingerprint_sha256"],
        prompt_version="craft-pattern-v2",
        provider=job.provider,
        model=job.model,
        payload="{}",
        metadata={"schema_version": 2},
        source_work_ids=[work_id],
    )

    assert runtime.run_once() is True
    completed_job = jobs.get_job(job.id)
    assert completed_job.state == JobState.SUCCEEDED, (
        completed_job.error_code,
        completed_job.error_message,
    )
    assert gateway.call_count == preview.planned_calls
    repaired = repository.get_reference_analysis_cache(first_node["cache_key"])
    assert repaired is not None
    assert repaired.payload != "{}"


def test_purge_during_provider_call_stops_further_calls_and_persistence(
    tmp_path: Path,
) -> None:
    repository, jobs, service, runtime, gateway, project_id = _system(
        tmp_path / "purge-race.db"
    )
    work_id, segment_ids = _import(
        repository, project_id, size=120_000, marker="A", segment_size=500_000
    )
    preview = service.preview_analysis(
        project_id,
        CraftPatternAnalysisPreviewRequest(selected_segment_ids=segment_ids),
    )
    job = service.submit_analysis(
        project_id,
        SubmitCraftPatternAnalysisRequest(
            selected_segment_ids=segment_ids,
            confirm_external_processing=True,
            max_estimated_cost_microusd=preview.estimated_cost_microusd,
            expected_preflight_sha256=preview.preflight_sha256,
        ),
    )
    gateway.on_call = lambda call_number: (
        repository.purge_reference_work(work_id) if call_number == 1 else None
    )

    assert runtime.run_once() is True
    failed = jobs.get_job(job.id)
    assert failed.state == JobState.FAILED
    assert failed.error_code == "craft_source_changed"
    assert gateway.call_count == 1
    assert CraftPatternRepository(repository.database).get_job_assets(job.id) == []
    assert jobs.get_job_detail(job.id).artifacts == []
    with repository.database.connect() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM reference_analysis_cache"
        ).fetchone()[0] == 0


def test_fusion_rejects_output_that_omits_a_selected_source_work(
    tmp_path: Path,
) -> None:
    repository, jobs, service, runtime, gateway, project_id = _system(
        tmp_path / "fusion-coverage.db"
    )
    book_assets = []
    for marker in ("A", "B"):
        _work_id, segment_ids = _import(
            repository, project_id, size=30_000, marker=marker, segment_size=100_000
        )
        preview = service.preview_analysis(
            project_id,
            CraftPatternAnalysisPreviewRequest(selected_segment_ids=segment_ids),
        )
        job = service.submit_analysis(
            project_id,
            SubmitCraftPatternAnalysisRequest(
                selected_segment_ids=segment_ids,
                confirm_external_processing=True,
                max_estimated_cost_microusd=preview.estimated_cost_microusd,
                expected_preflight_sha256=preview.preflight_sha256,
            ),
        )
        runtime.run_once()
        book_assets.append(
            CraftPatternRepository(repository.database).get_job_assets(job.id)[1]
        )
    fusion_preview = service.preview_fusion(
        project_id,
        CraftPatternFusionPreviewRequest(
            selected_asset_version_ids=[asset.id for asset in book_assets]
        ),
    )
    gateway.fusion_first_source_only = True
    fusion_job = service.submit_fusion(
        project_id,
        SubmitCraftPatternFusionRequest(
            selected_asset_version_ids=[asset.id for asset in book_assets],
            confirm_external_processing=True,
            max_estimated_cost_microusd=fusion_preview.estimated_cost_microusd,
            expected_preflight_sha256=fusion_preview.preflight_sha256,
        ),
    )

    assert runtime.run_once() is True
    failed = jobs.get_job(fusion_job.id)
    assert failed.state == JobState.FAILED
    assert failed.error_code == "invalid_response_incomplete_fusion_evidence"
    assert failed.error_message == "多书融合素材未覆盖全部来源作品，可从当前任务块重试"
    assert CraftPatternRepository(repository.database).get_job_assets(fusion_job.id) == []
    assert jobs.get_job_detail(fusion_job.id).artifacts == []
    fusion_node = jobs.load_input(fusion_job.id)["nodes"][0]
    assert repository.get_reference_analysis_cache(fusion_node["cache_key"]) is None


def test_promised_fusion_cache_rejects_forged_evidence_with_valid_id(
    tmp_path: Path,
) -> None:
    repository, jobs, service, runtime, gateway, project_id = _system(
        tmp_path / "forged-fusion-cache.db"
    )
    book_assets = []
    for marker in ("A", "B"):
        _work_id, segment_ids = _import(
            repository, project_id, size=30_000, marker=marker, segment_size=100_000
        )
        preview = service.preview_analysis(
            project_id,
            CraftPatternAnalysisPreviewRequest(selected_segment_ids=segment_ids),
        )
        job = service.submit_analysis(
            project_id,
            SubmitCraftPatternAnalysisRequest(
                selected_segment_ids=segment_ids,
                confirm_external_processing=True,
                max_estimated_cost_microusd=preview.estimated_cost_microusd,
                expected_preflight_sha256=preview.preflight_sha256,
            ),
        )
        runtime.run_once()
        book_assets.append(
            CraftPatternRepository(repository.database).get_job_assets(job.id)[1]
        )
    request = CraftPatternFusionPreviewRequest(
        selected_asset_version_ids=[asset.id for asset in book_assets]
    )
    preview = service.preview_fusion(project_id, request)
    first = service.submit_fusion(
        project_id,
        SubmitCraftPatternFusionRequest(
            selected_asset_version_ids=request.selected_asset_version_ids,
            confirm_external_processing=True,
            max_estimated_cost_microusd=preview.estimated_cost_microusd,
            expected_preflight_sha256=preview.preflight_sha256,
        ),
    )
    runtime.run_once()
    assert jobs.get_job(first.id).state == JobState.SUCCEEDED
    cached_preview = service.preview_fusion(project_id, request)
    assert cached_preview.uncached_calls == 0
    cached_job = service.submit_fusion(
        project_id,
        SubmitCraftPatternFusionRequest(
            selected_asset_version_ids=request.selected_asset_version_ids,
            expected_preflight_sha256=cached_preview.preflight_sha256,
        ),
    )
    node = jobs.load_input(cached_job.id)["nodes"][0]
    with repository.database.connect() as connection:
        payload = json.loads(
            connection.execute(
                "SELECT payload_json FROM reference_analysis_cache WHERE cache_key = ?",
                (node["cache_key"],),
            ).fetchone()[0]
        )
        payload["craft_items"][0]["evidence"][0]["work_title"] = "伪造来源标题"
        connection.execute(
            "UPDATE reference_analysis_cache SET payload_json = ? WHERE cache_key = ?",
            (json.dumps(payload, ensure_ascii=False), node["cache_key"]),
        )
    calls_before = gateway.call_count

    assert runtime.run_once() is True
    failed = jobs.get_job(cached_job.id)
    assert failed.state == JobState.FAILED
    assert failed.error_code == "preflight_cache_changed"
    assert gateway.call_count == calls_before
    assert CraftPatternRepository(repository.database).get_job_assets(cached_job.id) == []


def test_submit_rejects_pricing_cache_and_source_drift_without_creating_job(
    tmp_path: Path,
) -> None:
    repository, jobs, service, _runtime, gateway, project_id = _system(
        tmp_path / "preflight-drift.db"
    )
    work_id, segment_ids = _import(
        repository, project_id, size=30_000, marker="A", segment_size=100_000
    )
    request = CraftPatternAnalysisPreviewRequest(selected_segment_ids=segment_ids)

    pricing_preview = service.preview_analysis(project_id, request)
    gateway.input_cost_microusd_per_million += 1
    with pytest.raises(InvalidCraftPatternError, match="preflight_changed"):
        service.submit_analysis(
            project_id,
            SubmitCraftPatternAnalysisRequest(
                selected_segment_ids=segment_ids,
                confirm_external_processing=True,
                max_estimated_cost_microusd=pricing_preview.estimated_cost_microusd,
                expected_preflight_sha256=pricing_preview.preflight_sha256,
            ),
        )
    gateway.input_cost_microusd_per_million -= 1

    cache_preview = service.preview_analysis(project_id, request)
    planned = service._plan_analysis(project_id, request)
    node = planned.nodes[0]
    repository.put_reference_analysis_cache(
        cache_key=node.cache_key,
        asset_level=node.level,
        reference_work_id=work_id,
        source_fingerprint_sha256=node.source_fingerprint_sha256,
        prompt_version="craft-pattern-v2",
        provider="openai",
        model="craft-test-v2",
        payload="{}",
        metadata={"schema_version": 2},
        source_work_ids=[work_id],
    )
    with pytest.raises(InvalidCraftPatternError, match="preflight_changed"):
        service.submit_analysis(
            project_id,
            SubmitCraftPatternAnalysisRequest(
                selected_segment_ids=segment_ids,
                confirm_external_processing=True,
                max_estimated_cost_microusd=cache_preview.estimated_cost_microusd,
                expected_preflight_sha256=cache_preview.preflight_sha256,
            ),
        )
    with repository.database.connect() as connection:
        connection.execute("DELETE FROM reference_analysis_cache")

    source_preview = service.preview_analysis(project_id, request)
    with repository.database.connect() as connection:
        current = connection.execute(
            "SELECT content FROM reference_segments WHERE id = ?", (segment_ids[0],)
        ).fetchone()[0]
        changed = ("Z" if current[0] != "Z" else "Y") + current[1:]
        connection.execute(
            "UPDATE reference_segments SET content = ? WHERE id = ?",
            (changed, segment_ids[0]),
        )
    with pytest.raises(InvalidCraftPatternError, match="preflight_changed"):
        service.submit_analysis(
            project_id,
            SubmitCraftPatternAnalysisRequest(
                selected_segment_ids=segment_ids,
                confirm_external_processing=True,
                max_estimated_cost_microusd=source_preview.estimated_cost_microusd,
                expected_preflight_sha256=source_preview.preflight_sha256,
            ),
        )
    assert jobs.list_jobs(project_id) == []
    assert gateway.call_count == 0


def test_unknown_price_requires_explicit_confirmation_but_full_hit_costs_zero(
    tmp_path: Path,
) -> None:
    repository, jobs, service, runtime, gateway, project_id = _system(
        tmp_path / "unknown-price.db"
    )
    gateway.input_cost_microusd_per_million = None
    gateway.output_cost_microusd_per_million = None
    _work_id, segment_ids = _import(
        repository, project_id, size=30_000, marker="A", segment_size=100_000
    )
    preview = service.preview_analysis(
        project_id,
        CraftPatternAnalysisPreviewRequest(selected_segment_ids=segment_ids),
    )
    assert preview.estimated_cost_microusd is None
    with pytest.raises(InvalidCraftPatternError, match="unknown_cost_not_confirmed"):
        service.submit_analysis(
            project_id,
            SubmitCraftPatternAnalysisRequest(
                selected_segment_ids=segment_ids,
                confirm_external_processing=True,
                expected_preflight_sha256=preview.preflight_sha256,
            ),
        )
    job = service.submit_analysis(
        project_id,
        SubmitCraftPatternAnalysisRequest(
            selected_segment_ids=segment_ids,
            confirm_external_processing=True,
            confirm_unknown_cost=True,
            expected_preflight_sha256=preview.preflight_sha256,
        ),
    )
    runtime.run_once()
    assert jobs.get_job(job.id).state == JobState.SUCCEEDED

    cached = service.preview_analysis(
        project_id,
        CraftPatternAnalysisPreviewRequest(selected_segment_ids=segment_ids),
    )
    assert cached.uncached_calls == 0
    assert cached.estimated_cost_microusd == 0
    cached_job = service.submit_analysis(
        project_id,
        SubmitCraftPatternAnalysisRequest(
            selected_segment_ids=segment_ids,
            expected_preflight_sha256=cached.preflight_sha256,
        ),
    )
    runtime.run_once()
    assert jobs.get_job(cached_job.id).state == JobState.SUCCEEDED


def test_fusion_preflight_rejects_source_union_beyond_asset_schema_limit(
    tmp_path: Path,
) -> None:
    repository, jobs, service, _runtime, gateway, project_id = _system(
        tmp_path / "fusion-source-limit.db"
    )
    first = _materialize_abstract_book(
        repository, project_id, segment_count=33, marker="A"
    )
    second = _materialize_abstract_book(
        repository, project_id, segment_count=33, marker="B"
    )

    with pytest.raises(InvalidCraftPatternError, match="selection_too_large"):
        service.preview_fusion(
            project_id,
            CraftPatternFusionPreviewRequest(
                selected_asset_version_ids=[first.id, second.id]
            ),
        )
    assert jobs.list_jobs(project_id) == []
    assert gateway.call_count == 0


def test_analysis_materializes_book_with_more_than_thirty_stage_parents(
    tmp_path: Path,
) -> None:
    repository, jobs, service, runtime, _gateway, project_id = _system(
        tmp_path / "many-stages.db"
    )
    _work_id, segment_ids = _import(
        repository,
        project_id,
        size=3_100_000,
        marker="A",
        segment_size=100_000,
    )
    assert len(segment_ids) == 31
    preview = service.preview_analysis(
        project_id,
        CraftPatternAnalysisPreviewRequest(selected_segment_ids=segment_ids),
    )
    job = service.submit_analysis(
        project_id,
        SubmitCraftPatternAnalysisRequest(
            selected_segment_ids=segment_ids,
            confirm_external_processing=True,
            max_estimated_cost_microusd=preview.estimated_cost_microusd,
            expected_preflight_sha256=preview.preflight_sha256,
        ),
    )

    assert runtime.run_once() is True
    completed_job = jobs.get_job(job.id)
    assert completed_job.state == JobState.SUCCEEDED, (
        completed_job.error_code,
        completed_job.error_message,
    )
    assets = CraftPatternRepository(repository.database).get_job_assets(job.id)
    book = next(asset for asset in assets if asset.asset_type == CraftPatternAssetType.BOOK_EVOLUTION)
    assert len(book.source_asset_version_ids) == 31
    archive = ProjectArchiveService(repository.database).export_project(project_id)
    assert archive["format_version"] == 18
    assert len(archive["tables"]["craft_pattern_assets"]) == 32


def test_asset_lifecycle_global_summary_and_cross_project_reuse_survive_purge(
    tmp_path: Path,
) -> None:
    repository, _jobs, service, runtime, _gateway, project_id = _system(
        tmp_path / "asset-lifecycle.db"
    )
    work_id, segment_ids = _import(
        repository, project_id, size=30_000, marker="A", segment_size=100_000
    )
    preview = service.preview_analysis(
        project_id,
        CraftPatternAnalysisPreviewRequest(selected_segment_ids=segment_ids),
    )
    job = service.submit_analysis(
        project_id,
        SubmitCraftPatternAnalysisRequest(
            selected_segment_ids=segment_ids,
            confirm_external_processing=True,
            max_estimated_cost_microusd=preview.estimated_cost_microusd,
            expected_preflight_sha256=preview.preflight_sha256,
        ),
    )
    runtime.run_once()
    assets = CraftPatternRepository(repository.database)
    book = assets.get_job_assets(job.id)[1]
    archived = assets.update_lifecycle(
        project_id,
        book.id,
        UpdateCraftPatternLifecycleRequest(
            state=CraftPatternLifecycleState.ARCHIVED,
            expected_lifecycle_revision=0,
        ),
    )
    assert archived.lifecycle_state == CraftPatternLifecycleState.ARCHIVED
    with pytest.raises(StaleRevisionError, match="1"):
        assets.update_lifecycle(
            project_id,
            book.id,
            UpdateCraftPatternLifecycleRequest(
                state=CraftPatternLifecycleState.ACTIVE,
                expected_lifecycle_revision=0,
            ),
        )
    repository.purge_reference_work(work_id)
    active = assets.update_lifecycle(
        project_id,
        book.id,
        UpdateCraftPatternLifecycleRequest(
            state=CraftPatternLifecycleState.ACTIVE,
            expected_lifecycle_revision=1,
        ),
    )
    assert active.lifecycle_revision == 2

    second_project = repository.create_project(
        CreateProjectRequest(
            title="跨项目复用",
            genre=Genre.EASTERN_FANTASY,
            rebirth_year=0,
            rebirth_location="九州",
        )
    ).project.id
    reused = assets.reuse(second_project, book.id)
    assert reused.content_sha256 == book.content_sha256
    assert reused.lifecycle_state == CraftPatternLifecycleState.ACTIVE
    global_page = assets.list_global_summaries(
        for_project_id=second_project,
        asset_type=CraftPatternAssetType.BOOK_EVOLUTION,
        work_id=None,
        limit=20,
        offset=0,
    )
    summary = next(item for item in global_page.items if item.id == book.id)
    assert summary.content_sha256 == book.content_sha256
    assert summary.lifecycle_state == CraftPatternLifecycleState.ACTIVE
    assert not hasattr(summary, "craft_items")


def test_archive_import_never_runs_or_retries_active_and_failed_craft_jobs(
    tmp_path: Path,
) -> None:
    repository, jobs, service, _runtime, _gateway, project_id = _system(
        tmp_path / "archive-jobs-source.db"
    )
    _work_id, segment_ids = _import(
        repository, project_id, size=30_000, marker="A", segment_size=100_000
    )
    first_preview = service.preview_analysis(
        project_id,
        CraftPatternAnalysisPreviewRequest(
            selected_segment_ids=segment_ids,
            author_focus="queued",
        ),
    )
    _queued = service.submit_analysis(
        project_id,
        SubmitCraftPatternAnalysisRequest(
            selected_segment_ids=segment_ids,
            author_focus="queued",
            confirm_external_processing=True,
            max_estimated_cost_microusd=first_preview.estimated_cost_microusd,
            expected_preflight_sha256=first_preview.preflight_sha256,
        ),
    )
    second_preview = service.preview_analysis(
        project_id,
        CraftPatternAnalysisPreviewRequest(
            selected_segment_ids=segment_ids,
            author_focus="failed",
        ),
    )
    failed = service.submit_analysis(
        project_id,
        SubmitCraftPatternAnalysisRequest(
            selected_segment_ids=segment_ids,
            author_focus="failed",
            confirm_external_processing=True,
            max_estimated_cost_microusd=second_preview.estimated_cost_microusd,
            expected_preflight_sha256=second_preview.preflight_sha256,
        ),
    )
    jobs.transition_job(failed.id, JobState.RUNNING, event_type="leased")
    jobs.transition_job(
        failed.id,
        JobState.FAILED,
        event_type="failed",
        error_code="provider_error",
        error_message="safe failure",
    )
    archive = ProjectArchiveService(repository.database).export_project(project_id)

    target_database = Database(tmp_path / "archive-jobs-target.db")
    target_database.initialize()
    restored_project = ProjectArchiveService(target_database).import_project(
        canonical_json(archive)
    )
    target_jobs = JobRepository(target_database)
    restored_jobs = target_jobs.list_jobs(restored_project)
    assert {job.state for job in restored_jobs} == {
        JobState.INTERRUPTED,
        JobState.FAILED,
    }
    assert all(
        job.error_code == "restored_requires_resubmission" for job in restored_jobs
    )
    target_gateway = CraftGateway()
    target_repository = ProjectRepository(target_database)
    target_service = CraftPatternService(
        target_repository,
        target_jobs,
        AiGatewayManager(cast(AiGateway, target_gateway)),
    )
    target_runtime = JobRuntime(
        target_jobs, {JobKind.REFERENCE_FUSION: target_service.handle}
    )
    assert target_runtime.run_once() is False
    assert target_gateway.call_count == 0
    for restored_job in restored_jobs:
        with pytest.raises(JobRequiresNewPreflightError):
            target_jobs.retry_job(restored_job.id)


def test_raw_archive_partial_existing_parent_is_remapped_as_one_closed_graph(
    tmp_path: Path,
) -> None:
    repository, _jobs, service, runtime, _gateway, project_id = _system(
        tmp_path / "partial-closure.db"
    )
    _work_id, segment_ids = _import(
        repository, project_id, size=30_000, marker="A", segment_size=100_000
    )
    preview = service.preview_analysis(
        project_id,
        CraftPatternAnalysisPreviewRequest(selected_segment_ids=segment_ids),
    )
    job = service.submit_analysis(
        project_id,
        SubmitCraftPatternAnalysisRequest(
            selected_segment_ids=segment_ids,
            confirm_external_processing=True,
            max_estimated_cost_microusd=preview.estimated_cost_microusd,
            expected_preflight_sha256=preview.preflight_sha256,
        ),
    )
    runtime.run_once()
    asset_repository = CraftPatternRepository(repository.database)
    stage, book = asset_repository.get_job_assets(job.id)
    archive_service = ProjectArchiveService(repository.database)
    archive = archive_service.export_project(
        project_id, include_reference_assets=True
    )
    with repository.database.connect() as connection:
        connection.execute(
            "DELETE FROM craft_pattern_job_outputs WHERE asset_version_id = ?",
            (book.id,),
        )
        connection.execute(
            "DELETE FROM project_craft_pattern_assets WHERE asset_version_id = ?",
            (book.id,),
        )
        connection.execute("DELETE FROM craft_pattern_assets WHERE id = ?", (book.id,))

    restored_project = archive_service.import_project(canonical_json(archive))
    restored_assets = asset_repository.get_assets_for_project(restored_project)
    restored_stage = next(
        asset for asset in restored_assets if asset.asset_type == CraftPatternAssetType.STAGE
    )
    restored_book = next(
        asset
        for asset in restored_assets
        if asset.asset_type == CraftPatternAssetType.BOOK_EVOLUTION
    )
    assert restored_stage.id != stage.id
    assert restored_book.id != book.id
    assert restored_book.source_asset_version_ids == [restored_stage.id]
    assert restored_book.source_work_ids != book.source_work_ids


def test_v2_asset_cannot_enter_legacy_application_or_writing_context(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "v2-v1-isolation.db"
    repository, _jobs, service, runtime, _gateway, project_id = _system(database_path)
    _work_id, segment_ids = _import(
        repository, project_id, size=30_000, marker="A", segment_size=100_000
    )
    preview = service.preview_analysis(
        project_id,
        CraftPatternAnalysisPreviewRequest(selected_segment_ids=segment_ids),
    )
    job = service.submit_analysis(
        project_id,
        SubmitCraftPatternAnalysisRequest(
            selected_segment_ids=segment_ids,
            confirm_external_processing=True,
            max_estimated_cost_microusd=preview.estimated_cost_microusd,
            expected_preflight_sha256=preview.preflight_sha256,
        ),
    )
    runtime.run_once()
    asset = CraftPatternRepository(repository.database).get_job_assets(job.id)[0]

    with TestClient(create_app(database_path, defer_job_runtime=True)) as client:
        rejected = client.post(
            f"/api/projects/{project_id}/reference-pattern-cards/{asset.id}/applications",
            json={
                "selected_dimensions": ["era"],
                "application_note": "不应写入旧应用",
                "confirm_original_adaptation": True,
            },
        )
    assert rejected.status_code == 410
    assert rejected.json()["detail"]["code"] == "reference_v1_read_only"
    workspace = repository.get_workspace(project_id)
    assert workspace.reference_pattern_applications == []
    context = build_chapter_context(workspace, workspace.chapters[0], "")
    assert asset.id not in context
    assert asset.content_sha256 not in context


@pytest.mark.parametrize(
    ("failure", "call", "code"),
    [
        ("anchor", 2, "invalid_response_invalid_evidence_reference"),
        ("truncated", 3, "invalid_response"),
        ("timeout", 4, "timeout"),
        ("rate_limit", 2, "rate_limit"),
        ("server", 2, "unavailable"),
    ],
)
def test_automatic_node_retry_records_usage_and_preserves_earlier_nodes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str, call: int, code: str,
) -> None:
    monkeypatch.setattr("app.craft_patterns.REFERENCE_MAP_TARGET_CHARACTERS", 1000)
    repo, jobs, service, runtime, gateway, project = _system(tmp_path / "retry.db")
    _, segments = _import(repo, project, size=2000, marker="R", segment_size=100_000)
    job = _start_analysis(service, project, segments)
    waits: list[float] = []

    def observe(delay: float) -> None:
        current = jobs.get_job(job.id)
        assert current.state == JobState.RUNNING
        assert current.progress_current == call - 1
        assert f"第 {call} 块" in current.current_step
        assert "正在自动重试（2/3）" in current.current_step
        waits.append(delay)

    def fail_once(number: int) -> None:
        gateway.map_anchor_override = None
        if number == call:
            if failure == "anchor":
                gateway.map_anchor_override = "E9999"
            else:
                raise AiProviderError(
                    "private provider detail", category=AiErrorCategory(code),
                    safe_message="模型输出截断" if failure == "truncated" else "临时错误",
                    status_code=503 if failure == "server" else None,
                )

    service.wait = observe
    gateway.on_call = fail_once
    monkeypatch.setattr(
        gateway, "consume_last_call_metrics",
        lambda: ProviderCallMetrics(ProviderUsage(120, 80), 42, 200), raising=False,
    )
    assert runtime.run_once()
    detail = jobs.get_job_detail(job.id)
    assert detail.state == JobState.SUCCEEDED
    assert waits == [0.5]
    assert detail.completed_calls == gateway.call_count == 5
    assert len(detail.attempts) == 5 and len(detail.artifacts) == 4
    assert [chunk.attempt_count for chunk in detail.chunks] == [
        2 if index == call else 1 for index in range(1, 5)
    ]
    failed, succeeded = detail.attempts[call - 1:call + 1]
    assert failed.chunk_id == succeeded.chunk_id == detail.chunks[call - 1].id
    assert (failed.state, succeeded.state) == (AttemptState.FAILED, AttemptState.SUCCEEDED)
    assert failed.error_code == code and failed.error_message
    assert "private" not in failed.error_message
    assert all(
        (a.input_tokens, a.output_tokens, a.duration_ms, a.estimated_cost_microusd)
        == (120, 80, 42, 200) for a in detail.attempts
    )
    assert len(service.assets.get_job_assets(job.id)) == 2
    assert [event.event_type for event in detail.events] == [
        "created", "leased", "auto_retry", "completed",
    ]


def test_auto_resume_waits_across_restart_and_does_not_rerun_saved_nodes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC)
    monkeypatch.setattr("app.jobs.repository._now", lambda value=None: value or now)
    repo, jobs, service, runtime, gateway, project = _system(tmp_path / "auto.db")
    _, segments = _import(repo, project, size=2000, marker="A", segment_size=100_000)
    job = _start_analysis(service, project, segments)
    service.wait = lambda _: None

    def fail_stage(number: int) -> None:
        if 2 <= number <= 4:
            raise AiProviderError("truncated", category=AiErrorCategory.INVALID_RESPONSE)

    gateway.on_call = fail_stage
    assert runtime.run_once()
    queued = jobs.get_job_detail(job.id)
    assert queued.state == JobState.QUEUED and queued.lease_owner is None
    assert queued.progress_current == 1 and queued.error_code is None
    assert "正在自动继续（1/5）" in queued.current_step
    assert queued.events[-1].event_type == "auto_resume"
    assert queued.events[-1].detail["resume_count"] == 1
    assert len(queued.artifacts) == 1 and queued.completed_calls == 4
    new_jobs = JobRepository(Database(repo.database.path))
    resumed = CraftPatternService(repo, new_jobs, service.manager)
    worker = JobRuntime(new_jobs, {JobKind.REFERENCE_FUSION: resumed.handle})
    assert not worker.run_once()
    now += timedelta(seconds=2)
    assert worker.run_once()
    detail = new_jobs.get_job_detail(job.id)
    assert detail.state == JobState.SUCCEEDED
    assert [chunk.attempt_count for chunk in detail.chunks] == [1, 4, 1]
    assert queued.artifacts[0] in detail.artifacts
    assert detail.completed_calls == gateway.call_count == 6
    assert not any(event.to_state == JobState.FAILED for event in detail.events)


def test_five_automatic_resumes_are_durable_and_manual_retry_only_fills_gaps(
    tmp_path: Path,
) -> None:
    repo, jobs, service, _, gateway, project = _system(tmp_path / "bounded.db")
    _, segments = _import(repo, project, size=2000, marker="B", segment_size=100_000)
    job = _start_analysis(service, project, segments)

    def fail_stage(number: int) -> None:
        if number > 1:
            raise AiProviderError("timeout", category=AiErrorCategory.TIMEOUT)

    gateway.on_call = fail_stage
    for cycle in range(6):
        jobs = JobRepository(Database(repo.database.path))
        resumed = CraftPatternService(
            repo, jobs, service.manager, wait=lambda _: None, resume_delays=(0,) * 5,
        )
        worker = JobRuntime(jobs, {JobKind.REFERENCE_FUSION: resumed.handle})
        assert worker.run_once()
        assert jobs.get_job(job.id).state == (JobState.QUEUED if cycle < 5 else JobState.FAILED)
    failed = jobs.get_job_detail(job.id)
    assert not worker.run_once()
    assert failed.error_code == "timeout"
    assert "已完成 1/3 块，结果已保存，继续只补剩余块" in (failed.error_message or "")
    assert failed.completed_calls == gateway.call_count == 19
    assert [e.detail["resume_count"] for e in failed.events if e.event_type == "auto_resume"] == [
        1, 2, 3, 4, 5,
    ]
    gateway.on_call = None
    jobs.retry_job(job.id)
    assert worker.run_once()
    completed = jobs.get_job_detail(job.id)
    assert completed.state == JobState.SUCCEEDED
    assert completed.completed_calls == gateway.call_count == 21
    assert failed.artifacts[0] in completed.artifacts
    assert [chunk.attempt_count for chunk in completed.chunks] == [1, 19, 1]


@pytest.mark.parametrize("cancel_at", ["retry", "queued"])
def test_cancellation_stops_automatic_craft_recovery(tmp_path: Path, cancel_at: str) -> None:
    repo, jobs, service, runtime, gateway, project = _system(tmp_path / "cancel.db")
    _, segments = _import(repo, project, size=2000, marker="C", segment_size=100_000)
    job = _start_analysis(service, project, segments)
    gateway.map_anchor_override = "E9999"
    service.wait = lambda _: jobs.request_cancel(job.id) if cancel_at == "retry" else None
    assert runtime.run_once()
    if cancel_at == "queued":
        assert jobs.get_job(job.id).state == JobState.QUEUED
        jobs.request_cancel(job.id)
    assert jobs.get_job(job.id).state == JobState.CANCELLED
    assert gateway.call_count == (1 if cancel_at == "retry" else 3)
    assert not runtime.run_once()


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (AiProviderError("connection"), "unavailable"),
        (AiProviderError("auth", category=AiErrorCategory.AUTHENTICATION), "authentication"),
        (AiProviderError("quota", category=AiErrorCategory.RATE_LIMIT, retryable=False), "rate_limit"),
        (AiProviderError("model", category=AiErrorCategory.INVALID_RESPONSE, retryable=False), "invalid_response"),
        (AiNotConfiguredError(), "profile_not_active"),
        (JobExecutionError("provider_unavailable", "模型未配置"), "provider_unavailable"),
        (JobExecutionError("invalid_plan", "无效计划"), "invalid_plan"),
    ],
)
def test_unrecoverable_craft_error_never_retries(
    tmp_path: Path, error: Exception, code: str,
) -> None:
    repo, jobs, service, runtime, gateway, project = _system(tmp_path / "stop.db")
    _, segments = _import(repo, project, size=2000, marker="D", segment_size=100_000)
    job = _start_analysis(service, project, segments)

    def fail(_number: int) -> None:
        raise error

    gateway.on_call = fail
    assert runtime.run_once()
    detail = jobs.get_job_detail(job.id)
    assert detail.error_code == code
    assert detail.state == (JobState.INTERRUPTED if code == "profile_not_active" else JobState.FAILED)
    assert gateway.call_count == len(detail.attempts) == 1
    assert not any(event.event_type.startswith("auto_") for event in detail.events)
    assert not runtime.run_once()


def test_profile_drift_during_backoff_requires_new_preflight(tmp_path: Path) -> None:
    repo, jobs, service, runtime, gateway, project = _system(tmp_path / "drift.db")
    _, segments = _import(repo, project, size=2000, marker="E", segment_size=100_000)
    job = _start_analysis(service, project, segments)
    gateway.map_anchor_override = "E9999"
    service.wait = lambda _: setattr(gateway, "input_cost_microusd_per_million", 123)
    assert runtime.run_once()
    assert jobs.get_job(job.id).error_code == "profile_changed"
    assert gateway.call_count == 1 and not runtime.run_once()
    with pytest.raises(JobRequiresNewPreflightError):
        jobs.retry_job(job.id)


def test_saved_maps_outlive_partial_job_reconnect_repricing_and_model_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.craft_patterns.REFERENCE_MAP_TARGET_CHARACTERS", 1000)
    repo, jobs, service, runtime, gateway, manager, profiles, project = _profiled_system(
        tmp_path / "saved.db"
    )
    work, segments = _import(repo, project, size=2000, marker="S", segment_size=100_000)
    request = CraftPatternAnalysisPreviewRequest(selected_segment_ids=segments)
    initial = service.preview_analysis(project, request)
    assert (initial.saved_map_count, initial.new_map_count) == (0, 2)
    job = _start_analysis(service, project, segments)

    def stop_at_second_map(number: int) -> None:
        if number == 2:
            raise AiProviderError("auth", category=AiErrorCategory.AUTHENTICATION)

    gateway.on_call = stop_at_second_map
    assert runtime.run_once()
    assert jobs.get_job(job.id).progress_current == 1
    assert len(service.assets.saved_map_keys(work)) == 1
    with repo.database.connect() as connection:
        connection.execute("DELETE FROM jobs WHERE id = ?", (job.id,))
        assert not connection.execute("SELECT 1 FROM job_artifacts").fetchone()
    profile = profiles.list_profiles()[0]
    manager.unload_profile(profile.id)
    service.manager = AiGatewayManager(cast(AiGateway, CraftGateway(profile_id=profile.id)))
    partial = service.preview_analysis(project, request)
    assert (partial.saved_map_count, partial.new_map_count, partial.uncached_calls) == (1, 1, 3)
    profiles.update_profile(profile.id, UpdateModelProfileRequest(
        name="改名后的线路", provider=profile.provider, model=profile.model,
        base_url=profile.base_url, expected_revision=profile.revision,
        input_cost_microusd_per_million=2_000_000, output_cost_microusd_per_million=3_000_000,
    ))
    repriced = service.preview_analysis(project, request)
    assert repriced.preflight_sha256 != partial.preflight_sha256
    assert repriced.saved_map_count == 1 and repriced.new_map_count == 1
    assert repriced.estimated_cost_microusd == (
        2 * repriced.estimated_input_tokens + 3 * repriced.estimated_output_tokens
    )

    other = profiles.create_profile(CreateModelProfileRequest(
        name="另一条线路", provider=ProviderKind.OPENAI_COMPATIBLE,
        base_url="https://provider.test/v1", model="other-test",
        input_cost_microusd_per_million=1_000_000, output_cost_microusd_per_million=1_000_000,
    ))
    switched = CraftGateway(profile_id=other.id)
    status = switched.status().model_copy(update={
        "provider": AiProvider.OPENAI_COMPATIBLE, "model": other.model, "profile_name": other.name,
    })
    monkeypatch.setattr(switched, "status", lambda: status)
    service.manager = AiGatewayManager(cast(AiGateway, switched))
    preview = service.preview_analysis(project, request)
    assert (preview.saved_map_count, preview.new_map_count) == (1, 1)
    assert preview.estimated_cost_microusd == partial.estimated_cost_microusd
    assert (preview.estimated_cost_microusd or 0) < (initial.estimated_cost_microusd or 0)
    second = _start_analysis(service, project, segments)
    assert runtime.run_once()
    completed = jobs.get_job_detail(second.id)
    assert completed.state == JobState.SUCCEEDED
    assert [c.attempt_count for c in completed.chunks] == [0, 1, 1, 1]
    assert switched.call_count == preview.uncached_calls == 3
    reused = next(item for item in completed.artifacts if item.metadata["cache_hit"])
    assert (reused.provider, reused.model) == (profile.provider.value, profile.model)
    full_hit = service.preview_analysis(project, request)
    assert (full_hit.saved_map_count, full_hit.new_map_count, full_hit.uncached_calls) == (2, 0, 0)

    trash = ProjectTrashService(repo.database)
    impact = trash.impact(project)
    entry = trash.move_to_trash(project, MoveToTrashRequest(
        confirm_title=impact.title, expected_impact_sha256=impact.impact_sha256,
    ))
    trash.restore(project, RestoreProjectRequest(expected_trash_token=entry.trash_token))
    assert service.preview_analysis(project, request).saved_map_count == 2
    repo.purge_reference_work(work)
    assert not service.assets.saved_map_keys(work)
    _, new_segments = _import(repo, project, size=2000, marker="S", segment_size=100_000)
    fresh = service.preview_analysis(
        project, CraftPatternAnalysisPreviewRequest(selected_segment_ids=new_segments),
    )
    assert (fresh.saved_map_count, fresh.new_map_count) == (0, 2)


def test_v34_profile_keyed_maps_survive_database_backup_and_enforce_version_boundaries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo, jobs, service, runtime, gateway, project = _system(tmp_path / "v34.db")
    work, segments = _import(repo, project, size=2000, marker="V", segment_size=100_000)
    first = _start_analysis(service, project, segments)
    assert runtime.run_once()
    node = jobs.load_input(first.id)["nodes"][0]
    row = repo.get_reference_analysis_cache(node["cache_key"])
    assert row is not None
    # A pre-upgrade map has only the v34 version fields and a profile-bound key.
    old_key = sha256(b"old-profile-specific-key").hexdigest()
    repo.put_reference_analysis_cache(
        cache_key=old_key, asset_level="chunk", reference_work_id=work,
        source_fingerprint_sha256=row.source_fingerprint_sha256, prompt_version=row.prompt_version,
        provider=row.provider, model=row.model, payload=row.payload,
        metadata={k: v for k, v in row.metadata.items() if k.endswith("_version")},
        source_work_ids=[work],
    )
    backup = Database(tmp_path / "backup.db")
    with repo.database.connect() as connection:
        connection.execute("DELETE FROM reference_analysis_cache WHERE cache_key = ?", (row.cache_key,))
    with repo.database.connect() as connection, backup.connect() as target:
        connection.backup(target)
    backup.initialize()
    jobs = JobRepository(backup)
    service = CraftPatternService(ProjectRepository(backup), jobs, service.manager)
    runtime = JobRuntime(jobs, {JobKind.REFERENCE_FUSION: service.handle})
    gateway.input_cost_microusd_per_million = 123
    request = CraftPatternAnalysisPreviewRequest(selected_segment_ids=segments, author_focus="新重点")
    preview = service.preview_analysis(project, request)
    assert (preview.saved_map_count, preview.new_map_count, preview.uncached_calls) == (1, 0, 2)
    before = gateway.call_count
    second = _start_analysis(service, project, segments, "新重点")
    assert jobs.load_input(second.id)["nodes"][0]["cache_key"] == old_key
    assert runtime.run_once() and jobs.get_job(second.id).state == JobState.SUCCEEDED
    assert gateway.call_count == before + 2

    for name, next_version in (
        ("CRAFT_PATTERN_SCHEMA_VERSION", 3),
        ("CRAFT_PATTERN_PROMPT_VERSION", "new-prompt"),
        ("CRAFT_EVIDENCE_VALIDATOR_VERSION", "new-validator"),
        ("CRAFT_MAP_EVIDENCE_PROTOCOL_VERSION", "new-protocol"),
    ):
        with monkeypatch.context() as patch:
            patch.setattr(f"app.craft_patterns.{name}", next_version)
            changed = service.preview_analysis(project, request)
            assert (changed.saved_map_count, changed.new_map_count) == (0, 1)
    with backup.connect() as connection:
        connection.execute(
            "UPDATE reference_segments SET content = 'Z' || substr(content, 2) WHERE id = ?",
            (segments[0],),
        )
    changed = service.preview_analysis(project, request)
    assert (changed.saved_map_count, changed.new_map_count) == (0, 1)


def test_forged_saved_map_fails_before_any_billable_call(tmp_path: Path) -> None:
    repo, jobs, service, runtime, gateway, project = _system(tmp_path / "forged.db")
    _, segments = _import(repo, project, size=2000, marker="F", segment_size=100_000)
    _start_analysis(service, project, segments)
    assert runtime.run_once()
    job = _start_analysis(service, project, segments, "新重点")
    before = gateway.call_count
    with repo.database.connect() as connection:
        connection.execute(
            """UPDATE reference_analysis_cache
               SET payload_json = json_set(payload_json,
                 '$.craft_items[0].evidence[0].evidence_sha256', ?)
               WHERE asset_level = 'chunk'""", ("0" * 64,),
        )
    assert runtime.run_once()
    assert jobs.get_job(job.id).error_code == "preflight_cache_changed"
    assert not jobs.get_job_detail(job.id).attempts
    assert gateway.call_count == before
    assert not runtime.run_once()


def test_archived_auto_resume_is_history_even_when_due(tmp_path: Path) -> None:
    repo, jobs, service, runtime, gateway, project = _system(tmp_path / "archived.db")
    _, segments = _import(repo, project, size=2000, marker="H", segment_size=100_000)
    service.resume_delays = (0,)
    service.wait = lambda _: None

    def fail_after_map(call: int) -> None:
        if call > 1:
            raise AiProviderError("timeout", category=AiErrorCategory.TIMEOUT)

    gateway.on_call = fail_after_map
    job = _start_analysis(service, project, segments)
    assert runtime.run_once()
    assert jobs.get_job(job.id).state == JobState.QUEUED
    archive = ProjectArchiveService(repo.database).export_project(project, include_reference_assets=True)
    target = Database(tmp_path / "restored.db")
    target.initialize()
    restored = ProjectArchiveService(target).import_project(canonical_json(archive))
    target_jobs = JobRepository(target)
    original = target_jobs.list_jobs(restored)[0]
    detail = target_jobs.get_job_detail(original.id)
    assert detail.state == JobState.INTERRUPTED and detail.progress_current == 1
    assert detail.error_code == "restored_requires_resubmission"
    assert len(detail.attempts) == 4 and len(detail.artifacts) == 1
    assert detail.events[-1].event_type == "auto_resume"
    target_service = CraftPatternService(ProjectRepository(target), target_jobs, service.manager)
    worker = JobRuntime(target_jobs, {JobKind.REFERENCE_FUSION: target_service.handle})
    assert not worker.run_once()
    target_jobs.request_cancel(original.id)
    with pytest.raises(JobRequiresNewPreflightError):
        target_jobs.retry_job(original.id)
    assert gateway.call_count == 4 and not worker.run_once()
