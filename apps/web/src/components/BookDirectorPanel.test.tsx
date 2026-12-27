import type {
  BookBlueprint,
  BookBlueprintContent,
  Chapter,
  CreativePlanImpactPreview,
  DirectorChapterPipelineResult,
  DirectorOutboundPreview,
  Job,
  PatternOriginalityGateState,
  PatternOriginalityReport,
  Project,
  WorkspaceSummary,
} from '@mozhou/contracts'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { checkModelSetup, mockConnected, mockDisconnected } from '../modelTestHelpers'
import { api } from '../api'
import { BookDirectorPanel } from './BookDirectorPanel'

const project: Project = {
  id: '05f14cb8-d0ed-4489-bc20-31c44c1efbba',
  title: '回到九八年的南平',
  genre: 'urban_rebirth',
  rebirth_year: 1998,
  rebirth_location: '福建南平',
  chapter_target_words: 3000,
  safety_buffer_chapters: 3,
  created_at: '2026-08-11T00:00:00Z',
  updated_at: '2026-08-11T00:00:00Z',
}

const sha = (value: string) => value.repeat(64)

const legacyOriginalityGate: PatternOriginalityGateState = {
  project_id: project.id,
  state: 'legacy',
  reason: 'legacy_project',
  requires_check: false,
  adoption: null,
  blueprint_id: null,
  blueprint_revision: null,
  blueprint_content_sha256: null,
  latest_report: null,
  report_is_current: false,
}

const currentCreativeImpact: CreativePlanImpactPreview = {
  project_id: project.id,
  current_dependency: {
    schema_version: 1,
    topic: null,
    writing_pattern_profile: null,
    writing_pattern_source_availability: null,
    base_blueprint: null,
    subject_sha256: sha('f'),
  },
  current_dependency_fingerprint_sha256: sha('e'),
  reasons: [],
  affected_blueprint_fields: [],
  locked_blueprint_fields: [],
  targets: [],
  approved_chapter_count: 0,
  can_rebase: false,
}

const chapter: Chapter = {
  id: '19c7daae-21f2-42f6-9520-daec63e4a726',
  project_id: project.id,
  volume_number: 1,
  chapter_number: 1,
  title: '第一章 未命名',
  content: '',
  reader_promise: '',
  opening_hook: '',
  state_change: '',
  emotional_payoff: '',
  ending_cliffhanger: '',
  status: 'planned',
  revision: 0,
  updated_at: '2026-08-11T00:00:00Z',
}

const content: BookBlueprintContent = {
  title: '闽北春潮',
  genre: 'urban_rebirth',
  rebirth_year: 1998,
  rebirth_location: '福建南平',
  target_audience: '喜欢年代创业与家族成长的男频读者',
  core_selling_points: ['闽北产业变迁', '小人物改命', '现实资源滚雪球'],
  core_desire: '改变父亲下岗后的家庭命运',
  divergence_point: '提前一天拿到停产名单',
  long_term_promise: '从木竹厂自救到改变一座城市的产业路线',
  ending_direction: '主角保住亲情也建成可持续的产业联盟',
  protagonist_arc: '从只想救家人到承担公共责任',
  resource_growth: '记忆信息差→小额现金→供应链→组织信用',
  relationship_design: '父子信任、师徒利益与竞争者合作交错',
}

function blueprint(overrides: Partial<BookBlueprint> = {}): BookBlueprint {
  const fields = Object.keys(content) as Array<keyof BookBlueprintContent>
  return {
    id: '04e0402a-c96c-4936-87bb-a53099136499',
    project_id: project.id,
    idea: '回到 1998 年救下家乡木竹厂',
    content,
    locks: Object.fromEntries(fields.map((field) => [field, false])) as BookBlueprint['locks'],
    field_versions: Object.fromEntries(fields.map((field) => [field, 1])) as BookBlueprint['field_versions'],
    stale_fields: [],
    plan_stale: true,
    source_candidate_id: '05b4e647-7baa-4c65-b311-a0697a553cd7',
    revision: 0,
    created_at: '2026-08-11T00:00:00Z',
    updated_at: '2026-08-11T00:00:00Z',
    ...overrides,
  }
}

function workspace(bookBlueprint: BookBlueprint | null = null): WorkspaceSummary {
  return {
    project,
    chapters: [{ ...chapter, has_content: false, content_characters: 0 }],
    topic_decision: null,
    next_action: 'continue_writing',
    book_blueprint: bookBlueprint,
    volume_plans: [],
    rolling_chapter_plans: [],
    timeline_events: [],
    story_facts: [],
    fact_change_sets: [],
    future_knowledge: [],
    story_entities: [],
    story_threads: [],
    source_cards: [],
    reference_works: [],
    reference_pattern_cards: [],
    reference_pattern_applications: [],
    continuity_issues: [],
    resume_card: null,
  }
}

function preview(workflow: DirectorOutboundPreview['workflow']): DirectorOutboundPreview {
  return {
    workflow,
    profile_id: null,
    profile_name: '测试线路',
    provider: 'openai',
    model: 'gpt-test',
    data_types: ['创意', '确认资料卡'],
    content_scope: '只外发结构化创意与已确认资料，不包含拆书原文',
    character_count: 800,
    estimated_input_tokens: 500,
    estimated_output_tokens: 1200,
    estimated_calls: workflow === 'director_chapter_pipeline' ? 2 : 1,
    estimated_cost_microusd: 20_000,
  }
}

function job(workflow: Job['workflow']): Job {
  return {
    id: 'b91870dd-a29f-4b8c-b5c2-c87be4c9240e',
    project_id: project.id,
    chapter_id: workflow === 'director_chapter_pipeline' ? chapter.id : null,
    parent_job_id: null,
    kind: 'review',
    workflow,
    state: 'queued',
    idempotency_key: `test-${workflow}`,
    progress_current: 0,
    progress_total: workflow === 'director_chapter_pipeline' ? 4 : 1,
    current_step: '',
    estimated_calls: workflow === 'director_chapter_pipeline' ? 2 : 1,
    completed_calls: 0,
    provider: 'openai',
    provider_profile_id: null,
    model: 'gpt-test',
    lease_owner: null,
    lease_expires_at: null,
    heartbeat_at: null,
    error_code: null,
    error_message: null,
    created_at: '2026-08-11T00:00:00Z',
    updated_at: '2026-08-11T00:00:00Z',
    started_at: null,
    completed_at: null,
  }
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('BookDirectorPanel', () => {
  beforeEach(() => {
    vi.spyOn(api, 'getPatternOriginalityGate').mockResolvedValue(legacyOriginalityGate)
    vi.spyOn(api, 'getCreativeContextImpact').mockResolvedValue(currentCreativeImpact)
  })

  beforeEach(mockConnected)

  it('keeps a startup idea while opening model settings', async () => {
    mockDisconnected()
    const preview = vi.spyOn(api, 'previewDirectorStartup')
    render(<BookDirectorPanel project={project} workspace={workspace()} chapter={chapter} canUseChapter
      onWorkspaceChanged={vi.fn()} onAdoptBrief={vi.fn()} onDraftGenerated={vi.fn()} />)
    const idea = screen.getByLabelText('一句话创意')
    await userEvent.type(idea, '旧厂重生')
    await checkModelSetup()
    expect(idea).toHaveValue('旧厂重生')
    expect(preview).not.toHaveBeenCalled()
  })

  it('uses fantasy blueprint labels and exposes all four genres', () => {
    const fantasyProject: Project = {
      ...project,
      title: '灰塔之誓',
      genre: 'western_fantasy',
      rebirth_year: 1243,
      rebirth_location: '阿尔登大陆·北境',
    }
    const fantasyBlueprint = blueprint({
      content: {
        ...content,
        title: fantasyProject.title,
        genre: fantasyProject.genre,
        rebirth_year: fantasyProject.rebirth_year,
        rebirth_location: fantasyProject.rebirth_location,
        divergence_point: '灰塔重新点火，王室誓印显现',
      },
    })

    render(
      <BookDirectorPanel
        project={fantasyProject}
        workspace={workspace(fantasyBlueprint)}
        chapter={chapter}
        canUseChapter
        onWorkspaceChanged={vi.fn()}
        onAdoptBrief={vi.fn()}
        onDraftGenerated={vi.fn()}
      />,
    )

    expect(screen.getAllByText('故事纪年')).not.toHaveLength(0)
    expect(screen.getAllByText('起始地域')).not.toHaveLength(0)
    expect(screen.getAllByText('故事引爆点')).not.toHaveLength(0)
    expect(screen.getByRole('option', { name: '东方玄幻' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: '西方奇幻' })).toBeInTheDocument()
  })

  it.each([false, true])('persists only the selected direction with adopt_title=%s', async (adoptTitle) => {
    const selected = blueprint()
    const startupJob = job('director_startup')
    vi.spyOn(api, 'previewDirectorStartup').mockResolvedValue(preview('director_startup'))
    const start = vi.spyOn(api, 'startDirectorStartupJob').mockResolvedValue(startupJob)
    vi.spyOn(api, 'getJob').mockResolvedValue({
      ...startupJob,
      state: 'succeeded',
      progress_current: 1,
      completed_calls: 1,
      chunks: [],
      attempts: [],
      artifacts: [],
      events: [],
    })
    vi.spyOn(api, 'getDirectorStartupResult').mockResolvedValue({
      job_id: startupJob.id,
      project_id: project.id,
      idea: selected.idea,
      candidates: [1, 2, 3].map((ordinal) => ({
        id: `00000000-0000-4000-8000-00000000000${ordinal}`,
        ordinal,
        label: `方向 ${ordinal}`,
        blueprint: { ...content, title: ordinal === 3 ? project.title : `闽北春潮 ${ordinal}` },
        why_distinct: `第 ${ordinal} 种资源增长路线`,
        risks: [],
      })),
    })
    const select = vi.spyOn(api, 'selectDirectorStartupCandidate').mockResolvedValue(selected)
    vi.spyOn(api, 'getProjectSummary').mockResolvedValue(workspace(selected))
    const user = userEvent.setup()

    render(
      <BookDirectorPanel
        project={project}
        workspace={workspace()}
        chapter={chapter}
        canUseChapter
        onWorkspaceChanged={vi.fn()}
        onAdoptBrief={vi.fn()}
        onDraftGenerated={vi.fn()}
      />,
    )

    await user.type(screen.getByLabelText('一句话创意'), selected.idea)
    await user.click(screen.getByRole('button', { name: '生成 3 个差异化开书方案' }))
    expect(start).not.toHaveBeenCalled()
    await user.click(await screen.findByRole('button', { name: '确认发送并开始' }))
    expect(start).toHaveBeenCalledWith(project.id, expect.objectContaining({
      idea: selected.idea,
      confirm_external_processing: true,
      max_estimated_cost_microusd: 20_000,
    }))
    expect(await screen.findAllByRole('button', { name: '采用这个方向' })).toHaveLength(3)
    const rename = screen.getByRole('checkbox', { name: '同时把书名改为《闽北春潮 2》' })
    expect(rename).not.toBeChecked()
    expect(screen.queryByRole('checkbox', { name: `同时把书名改为《${project.title}》` })).not.toBeInTheDocument()
    await user.click(screen.getByRole('checkbox', { name: '同时把书名改为《闽北春潮 1》' }))
    expect(rename).not.toBeChecked()
    if (adoptTitle) await user.click(rename)
    await user.click(screen.getAllByRole('button', { name: '采用这个方向' })[1])
    expect(select).toHaveBeenCalledWith(project.id, expect.objectContaining({
      job_id: startupJob.id,
      candidate_id: '00000000-0000-4000-8000-000000000002',
      adopt_title: adoptTitle,
    }))
    expect(await screen.findByText('整书蓝图')).toBeVisible()
    expect(screen.getByText('可继续编辑 · 尚未展开计划')).toBeVisible()
    expect(screen.queryByText(/计划待更新|计划已同步|无需更新|后续计划/)).toBeNull()
    expect(api.getCreativeContextImpact).not.toHaveBeenCalled()
  })

  it.each([
    [true, '计划待更新'],
    [false, '计划已同步'],
  ] as const)('labels existing plans according to the blueprint (stale %s)', async (stale, status) => {
    const current = workspace(blueprint({ plan_stale: stale }))
    current.volume_plans.push({
      id: 'volume', project_id: project.id, revision: 1, locked: false, created_at: '', updated_at: '',
      volume_number: 1, title: '河上人家', direction: '守渡口', central_conflict: '渡口易主',
      state_goal: '收回渡口', resource_goal: '筹集船资', emotional_payoff: '团圆', climax: '渡河', verification: '核查年代',
    })
    render(<BookDirectorPanel project={project} workspace={current} chapter={chapter} canUseChapter
      onWorkspaceChanged={vi.fn()} onAdoptBrief={vi.fn()} onDraftGenerated={vi.fn()} />)
    expect(screen.getByText(`可继续编辑 · ${status}`)).toBeVisible()
    if (stale) await waitFor(() => expect(api.getCreativeContextImpact).toHaveBeenCalledWith(project.id))
    else expect(api.getCreativeContextImpact).not.toHaveBeenCalled()
    expect(screen.queryByText(/尚未展开计划|无需更新|当前计划已绑定/)).toBeNull()
  })

  it('previews the full expansion and the impact on existing chapters before adoption', async () => {
    const current = workspace(blueprint())
    current.chapters.push({ ...current.chapters[0], id: 'second', chapter_number: 2, title: '作者定稿', status: 'approved', has_content: true })
    const task = job('director_expansion')
    const plan = {
      volume_number: 1, chapter_number: 1, title: '渡口来信', reader_promise: '保住渡船',
      opening_hook: '雨夜来信', state_change: '失去航权', resource_change: '借得银钱',
      emotional_payoff: '父子和解', ending_cliffhanger: '河道被封', verification: '核查船期',
      scene_beats: [], foreshadowing: '信纸背面的水印',
    }
    vi.spyOn(api, 'previewDirectorExpansion').mockResolvedValue(preview('director_expansion'))
    vi.spyOn(api, 'startDirectorExpansionJob').mockResolvedValue(task)
    vi.spyOn(api, 'getJob').mockResolvedValue({
      ...task, state: 'succeeded', chunks: [], attempts: [], artifacts: [], events: [],
    })
    vi.spyOn(api, 'getDirectorExpansionResult').mockResolvedValue({
      job_id: task.id, project_id: project.id, blueprint_revision: 0, why_writeable: '从渡口起笔', risk_notes: [],
      volumes: [{ volume_number: 1, title: '河上人家', direction: '守渡口', central_conflict: '渡口易主',
        state_goal: '收回渡口', resource_goal: '筹集船资', emotional_payoff: '团圆', climax: '渡河', verification: '核查年代' }],
      chapters: [plan, { ...plan, chapter_number: 2, title: '第二章 破冰', foreshadowing: '' }],
      entities: [{ kind: 'character', name: '王伯', role: '渡工', goal: '救人', initial_state: '困在河心', relationship_notes: '主角旧识' }],
    })
    const apply = vi.spyOn(api, 'applyDirectorExpansion')
    const user = userEvent.setup()
    render(<BookDirectorPanel project={project} workspace={current} chapter={chapter} canUseChapter
      onWorkspaceChanged={vi.fn()} onAdoptBrief={vi.fn()} onDraftGenerated={vi.fn()} />)
    await user.click(screen.getByRole('button', { name: '展开卷纲与未来 5 章' }))
    await user.click(await screen.findByRole('button', { name: '确认发送并开始' }))
    const summary = await screen.findByText(/查看逐卷目标/)
    expect(summary.closest('details')).not.toHaveAttribute('open')
    const overview = screen.getByRole('region', { name: '采用后的变化' })
    expect(overview).toBeVisible()
    expect(overview).toHaveTextContent('第 2 章 · 破冰')
    for (const text of ['河上人家', '收回渡口', '第 1 章 · 渡口来信', '仅补入标题、读者承诺', '已定稿，保持原样', '王伯']) {
      expect(overview).toHaveTextContent(text)
    }
    await user.click(summary)
    const details = summary.closest('details')!
    for (const text of ['河上人家', '收回渡口', '第 1 章 · 渡口来信', '仅补入标题、读者承诺', '已定稿，保持原样',
      '保住渡船', '雨夜来信', '失去航权', '父子和解', '河道被封', '王伯（新增）', '信纸背面的水印']) {
      expect(details).toHaveTextContent(text)
    }
    expect(apply).not.toHaveBeenCalled()
  })

  it('locks blueprint fields and keeps the four-stage chapter output as explicit candidates', async () => {
    const currentBlueprint = blueprint({ plan_stale: false })
    const lockedBlueprint = blueprint({
      revision: 1,
      plan_stale: true,
      locks: { ...currentBlueprint.locks, ending_direction: true },
    })
    const pipelineJob = job('director_chapter_pipeline')
    const generated: DirectorChapterPipelineResult = {
      job_id: pipelineJob.id,
      project_id: project.id,
      chapter_id: chapter.id,
      chapter_revision: 0,
      completed_stages: ['context', 'brief', 'pre_review', 'draft'],
      brief: {
        title: '第一章 停产名单',
        reader_promise: '主角第一次改命',
        opening_hook: '名单提前贴出',
        state_change: '父亲暂时保住工作',
        emotional_payoff: '父子信任出现松动',
        ending_cliffhanger: '厂长叫出主角的小名',
        why_this_works: '信息差立即变成行动',
        risk_notes: [],
      },
      pre_review: { passed: true, findings: [] },
      draft: {
        id: 'cc2ca7be-2dce-4841-a89a-198cc79f0f4c',
        chapter_id: chapter.id,
        state: 'drafted',
        expected_chapter_revision: 0,
        candidate_content: '停产名单比记忆中早了一天。',
        error_message: null,
        provider: 'openai',
        model: 'gpt-test',
        created_at: '2026-08-11T00:00:00Z',
        updated_at: '2026-08-11T00:00:01Z',
      },
    }
    const updateBlueprint = vi.spyOn(api, 'updateBookBlueprint').mockResolvedValue(lockedBlueprint)
    vi.spyOn(api, 'getProjectSummary').mockResolvedValue(workspace(lockedBlueprint))
    vi.spyOn(api, 'previewDirectorPipeline').mockResolvedValue(preview('director_chapter_pipeline'))
    vi.spyOn(api, 'startDirectorPipelineJob').mockResolvedValue(pipelineJob)
    vi.spyOn(api, 'getJob').mockResolvedValue({
      ...pipelineJob,
      state: 'succeeded',
      progress_current: 4,
      completed_calls: 2,
      chunks: [],
      attempts: [],
      artifacts: [],
      events: [],
    })
    vi.spyOn(api, 'getDirectorPipelineResult').mockResolvedValue(generated)
    const adoptBrief = vi.fn()
    const adoptDraft = vi.fn()
    const user = userEvent.setup()

    render(
      <BookDirectorPanel
        project={project}
        workspace={workspace(currentBlueprint)}
        chapter={chapter}
        canUseChapter
        onWorkspaceChanged={vi.fn()}
        onAdoptBrief={adoptBrief}
        onDraftGenerated={adoptDraft}
      />,
    )

    await user.click(screen.getByRole('button', { name: '锁定结局方向' }))
    expect(updateBlueprint).toHaveBeenCalledWith(project.id, expect.objectContaining({
      changed_fields: [],
      lock_updates: { ending_direction: true },
      expected_revision: 0,
    }))

    // Re-render with the non-stale source blueprint to exercise the independent chapter pipeline.
    cleanup()
    render(
      <BookDirectorPanel
        project={project}
        workspace={workspace(currentBlueprint)}
        chapter={chapter}
        canUseChapter
        onWorkspaceChanged={vi.fn()}
        onAdoptBrief={adoptBrief}
        onDraftGenerated={adoptDraft}
      />,
    )
    await user.click(screen.getByRole('button', { name: /\u4e00键跑完/ }))
    await user.click(await screen.findByRole('button', { name: '确认发送并开始' }))
    expect(await screen.findByText('单章候选链已完成')).toBeVisible()
    expect(adoptBrief).not.toHaveBeenCalled()
    expect(adoptDraft).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: '送入章纲编辑区' }))
    await user.click(screen.getByRole('button', { name: '送入正文候选区' }))
    expect(adoptBrief).toHaveBeenCalledWith(generated.brief)
    expect(adoptDraft).toHaveBeenCalledWith(generated.draft)
    await waitFor(() => expect(screen.getByText('写前审查：通过，0 条提示')).toBeVisible())
  })

  it('reruns a stale originality gate against the current edited blueprint', async () => {
    const currentBlueprint = blueprint({ revision: 7 })
    const gate: PatternOriginalityGateState = {
      project_id: project.id,
      state: 'stale',
      reason: 'blueprint_changed_after_report',
      requires_check: true,
      adoption: {
        id: 'adoption-1', project_id: project.id, proposal_id: 'proposal-1', candidate_id: 'candidate-1',
        candidate_version_id: 'candidate-version-1', blueprint_id: currentBlueprint.id, blueprint_revision: 0,
        blueprint_content_sha256: sha('b'), profile_fingerprint_sha256: sha('f'), recipe_content_sha256: sha('r'),
        created_at: '2026-09-12T00:00:00Z',
      },
      blueprint_id: currentBlueprint.id,
      blueprint_revision: 7,
      blueprint_content_sha256: sha('z'),
      latest_report: null,
      report_is_current: false,
    }
    const report: PatternOriginalityReport = {
      id: 'report-1', project_id: project.id, adoption_id: 'adoption-1',
      profile_fingerprint_sha256: sha('f'), recipe_content_sha256: sha('r'),
      blueprint_id: currentBlueprint.id, blueprint_revision: 7, blueprint_content_sha256: sha('z'),
      candidate_version_id: 'candidate-version-1', candidate_content_sha256: sha('c'),
      risk_level: 'low', status: 'passed', score: 12,
      threshold_version: 'writing-pattern-originality-v1', input_sha256: sha('i'),
      source_availability: 'source_verified', findings: [], viewed_at: null, acknowledged_at: null,
      created_at: '2026-09-12T00:00:00Z',
    }
    vi.mocked(api.getPatternOriginalityGate).mockResolvedValue(gate)
    const runCheck = vi.spyOn(api, 'runPatternOriginalityCheck').mockResolvedValue(report)
    const user = userEvent.setup()

    render(
      <BookDirectorPanel
        project={project}
        workspace={workspace(currentBlueprint)}
        chapter={chapter}
        canUseChapter
        onWorkspaceChanged={vi.fn()}
        onAdoptBrief={vi.fn()}
        onDraftGenerated={vi.fn()}
      />,
    )

    await user.click(await screen.findByRole('button', { name: '按当前蓝图重新检查' }))
    expect(runCheck).toHaveBeenCalledWith(project.id, {
      expected_blueprint_revision: 7,
      expected_blueprint_content_sha256: sha('z'),
      expected_profile_fingerprint_sha256: sha('f'),
      expected_recipe_content_sha256: sha('r'),
    })
    expect(await screen.findByText('原创性门禁已通过')).toBeInTheDocument()
  })
})
