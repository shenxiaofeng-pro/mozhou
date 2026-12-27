import type {
  AuthorPreferenceCandidate,
  CanonDeltaCandidate,
  CanonReconciliationSnapshot,
  Chapter,
  RollingPlanReplenishment,
  WorkspaceSummary,
} from '@mozhou/contracts'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError, api } from '../api'
import { ChapterFeedbackNavigation } from './chapterFeedbackNavigation'
import { ChapterFeedbackPanel } from './ChapterFeedbackPanel'

const chapter: Chapter = {
  id: 'chapter-1',
  project_id: 'project-1',
  volume_number: 1,
  chapter_number: 1,
  title: '第一章 归来',
  content: '沈砚回到南平，攥紧父亲留下的工牌。',
  reader_promise: '主角开始改写命运',
  opening_hook: '旧日工牌重新出现',
  state_change: '沈砚决定救下父亲',
  emotional_payoff: '父子重新并肩',
  ending_cliffhanger: '名单上还有另一个熟悉名字',
  status: 'approved',
  revision: 7,
  updated_at: '2026-09-12T00:00:00Z',
}

const project = { id: chapter.project_id, genre: 'urban_rebirth' as const }
const sha = 'a'.repeat(64)

function snapshot(
  state: 'pending' | 'ready' | 'decided' | 'stale' | 'failed' = 'ready',
  overrides: Partial<CanonReconciliationSnapshot> = {},
): CanonReconciliationSnapshot {
  const base: CanonReconciliationSnapshot = {
    approval: {
      id: 'approval-1',
      project_id: project.id,
      chapter_id: chapter.id,
      chapter_revision: chapter.revision,
      chapter_content_sha256: sha,
      chapter_version_id: 'version-1',
      source_writing_outcome_id: null,
      created_at: '2026-09-12T00:00:00Z',
    },
    reconciliation: {
      id: 'reconciliation-1',
      approval_id: 'approval-1',
      project_id: project.id,
      chapter_id: chapter.id,
      job_id: 'job-1',
      state,
      revision: state === 'pending' ? 0 : 1,
      context_packet_id: state === 'pending' ? null : 'packet-1',
      context_packet_sha256: state === 'pending' ? null : sha,
      context_dependency_fingerprint_sha256: state === 'pending' ? null : sha,
      preference_skip_reason: null,
      error_message: null,
      created_at: '2026-09-12T00:00:00Z',
      updated_at: '2026-09-12T00:00:00Z',
      completed_at: state === 'pending' ? null : '2026-09-12T00:00:01Z',
    },
    canon_candidates: [],
    preference_candidates: [],
    rolling_plan_replenishment: null,
  }
  return {
    ...base,
    ...overrides,
    reconciliation: {
      ...base.reconciliation,
      ...overrides.reconciliation,
    },
  }
}

function canonCandidate(overrides: Partial<CanonDeltaCandidate> = {}): CanonDeltaCandidate {
  const excerpt = '沈砚攥紧父亲留下的工牌。'
  return {
    id: 'canon-1',
    reconciliation_id: 'reconciliation-1',
    project_id: project.id,
    ordinal: 1,
    kind: 'character_state',
    subject_key: '沈砚',
    summary: '沈砚决定救下父亲',
    payload: {
      character_name: '沈砚',
      state: '回到一九九八年',
      change: '决定介入父亲的命运',
    },
    payload_sha256: sha,
    evidence: {
      approval_version_id: 'version-1',
      chapter_id: chapter.id,
      chapter_revision: chapter.revision,
      chapter_content_sha256: sha,
      start_char: 8,
      end_char: 8 + excerpt.length,
      excerpt,
      excerpt_sha256: sha,
    },
    evidence_sha256: sha,
    conflicts: [{ kind: 'supersedes', summary: '替代人物上一章的犹豫状态', existing_record_id: 'record-old' }],
    state: 'candidate',
    revision: 2,
    rejection_reason: null,
    accepted_record_id: null,
    created_at: '2026-09-12T00:00:01Z',
    updated_at: '2026-09-12T00:00:01Z',
    decided_at: null,
    ...overrides,
  }
}

function preferenceCandidate(overrides: Partial<AuthorPreferenceCandidate> = {}): AuthorPreferenceCandidate {
  return {
    id: 'preference-1',
    reconciliation_id: 'reconciliation-1',
    project_id: project.id,
    ordinal: 1,
    scope_kind: 'project',
    scope_value: project.id,
    dimension: 'pacing',
    compact_rule: '关键决定前保留一个短促停顿。',
    rule_sha256: sha,
    confidence: 0.8,
    comparison_metrics: { paragraph_delta: -2, dialogue_ratio: 0.35 },
    source_writing_outcome_id: 'outcome-1',
    source_candidate_version_id: 'candidate-version-1',
    candidate_content_sha256: sha,
    final_content_sha256: sha,
    state: 'candidate',
    revision: 1,
    rejection_reason: null,
    confirmed_preference_id: null,
    created_at: '2026-09-12T00:00:01Z',
    updated_at: '2026-09-12T00:00:01Z',
    decided_at: null,
    ...overrides,
  }
}

function rollingPlan(overrides: Partial<RollingPlanReplenishment> = {}): RollingPlanReplenishment {
  return {
    id: 'replenishment-1',
    project_id: project.id,
    reconciliation_id: 'reconciliation-1',
    source_decision_batch_id: 'batch-1',
    source_chapter_id: chapter.id,
    source_canon_record_ids: ['record-1'],
    state: 'candidate',
    revision: 0,
    volume_plan_id: 'volume-1',
    base_blueprint_id: 'blueprint-1',
    base_blueprint_revision: 3,
    base_blueprint_content_sha256: sha,
    protected_chapter_numbers: [2],
    plans: [3, 4, 5].map((chapterNumber) => ({
      chapter_number: chapterNumber,
      title: `第 ${chapterNumber} 章新计划`,
      reader_promise: '主角取得可见进展',
      opening_hook: '名单出现异常',
      state_change: '主角掌握新线索',
      resource_change: '获得一份旧档案',
      emotional_payoff: '父子信任加深',
      ending_cliffhanger: '对手提前出现',
      verification: '核对名单来源',
      scene_beats: [{
        ordinal: 1,
        summary: '查名单',
        state_change: '发现涂改痕迹',
        resource_change: '取得旧档案',
        emotional_turn: '怀疑转为笃定',
        verification: '档案页码可核验',
      }],
    })),
    plans_sha256: sha,
    blocked_reason: null,
    adoption_idempotency_key: null,
    created_at: '2026-09-12T00:00:02Z',
    updated_at: '2026-09-12T00:00:02Z',
    decided_at: null,
    ...overrides,
  }
}

const refreshedWorkspace = { project: { id: project.id } } as WorkspaceSummary

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.restoreAllMocks()
  localStorage.clear()
})

describe('ChapterFeedbackPanel', () => {
  it('does not request reconciliation before the chapter is approved', async () => {
    const request = vi.spyOn(api, 'getLatestCanonReconciliation')

    render(
      <ChapterFeedbackPanel
        project={project}
        chapter={{ ...chapter, status: 'reviewing' }}
        onWorkspaceChanged={vi.fn()}
      />,
    )
    await act(async () => undefined)

    expect(request).not.toHaveBeenCalled()
    expect(screen.queryByRole('heading', { name: '这一章留下了什么' })).not.toBeInTheDocument()
  })

  it('retries a failed reconciliation and polls until ready without retrying a stale archive', async () => {
    vi.useFakeTimers()
    const failed = snapshot('failed', {
      reconciliation: {
        ...snapshot('failed').reconciliation,
        error_message: '模型服务暂时不可用',
      },
    })
    const request = vi.spyOn(api, 'getLatestCanonReconciliation')
      .mockResolvedValueOnce(failed)
      .mockResolvedValueOnce(snapshot('pending'))
      .mockResolvedValueOnce(snapshot('ready'))
      .mockResolvedValueOnce(snapshot('stale'))
    const retry = vi.spyOn(api, 'retryJob').mockResolvedValue({
      id: failed.reconciliation.job_id,
      state: 'queued',
    } as Awaited<ReturnType<typeof api.retryJob>>)

    const view = render(
      <ChapterFeedbackPanel
        project={project}
        chapter={chapter}
        onWorkspaceChanged={vi.fn()}
      />,
    )
    await act(async () => undefined)

    expect(screen.getByText('模型服务暂时不可用')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: '重试定稿回流' }))
    expect(retry).toHaveBeenCalledWith(failed.reconciliation.job_id)
    await act(async () => undefined)
    expect(screen.getByText('正在从最终正文整理事实与作者偏好')).toBeVisible()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(700)
    })

    expect(request).toHaveBeenCalledTimes(3)
    expect(screen.getByText('已生成 0 条事实候选。')).toBeVisible()
    expect(screen.queryByText(/与 0 条偏好候选/)).toBeNull()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1_400)
    })
    expect(request).toHaveBeenCalledTimes(3)

    view.rerender(
      <ChapterFeedbackPanel
        project={project}
        chapter={{ ...chapter, revision: chapter.revision + 1 }}
        onWorkspaceChanged={vi.fn()}
      />,
    )
    await act(async () => undefined)

    expect(screen.getByText('正文版本已变化，这批候选只能查看，不能再写入正式设定。')).toBeVisible()
    expect(screen.queryByRole('button', { name: '重试定稿回流' })).not.toBeInTheDocument()
    expect(request).toHaveBeenCalledTimes(4)
    expect(retry).toHaveBeenCalledTimes(1)
  })

  it('caps pending polling and cancels its timer when the panel unmounts', async () => {
    vi.useFakeTimers()
    const request = vi.spyOn(api, 'getLatestCanonReconciliation').mockResolvedValue(snapshot('pending'))
    const view = render(<ChapterFeedbackPanel project={project} chapter={chapter} onWorkspaceChanged={vi.fn()} />)
    await act(async () => undefined)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(8_400)
    })

    expect(request).toHaveBeenCalledTimes(13)
    expect(screen.getByText('任务仍在后台运行，你可以稍后刷新结果。')).toBeVisible()
    view.unmount()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2_100)
    })
    expect(request).toHaveBeenCalledTimes(13)
  })

  it('offers field editors for every typed Canon payload without exposing raw JSON', async () => {
    const cases: Array<{ candidate: CanonDeltaCandidate; labels: string[] }> = [
      {
        candidate: canonCandidate(),
        labels: ['人物', '当前状态', '本章变化'],
      },
      {
        candidate: canonCandidate({ id: 'canon-2', ordinal: 2, kind: 'relationship', summary: '沈砚与父亲重新结盟', payload: { source_name: '沈砚', target_name: '沈父', relation_type: '盟友', summary: '共同保住工厂' } }),
        labels: ['关系发起方', '关系对象', '关系类型', '关系说明'],
      },
      {
        candidate: canonCandidate({ id: 'canon-3', ordinal: 3, kind: 'resource_state', summary: '沈砚取得旧档案', payload: { owner_name: '沈砚', resource_name: '旧档案', delta: '+1', state: '随身保管' } }),
        labels: ['资源', '归属者', '增减变化', '变化后状态'],
      },
      {
        candidate: canonCandidate({ id: 'canon-4', ordinal: 4, kind: 'location_state', summary: '沈砚抵达南平站', payload: { subject_name: '沈砚', location: '南平站', movement: '从列车进入站台' } }),
        labels: ['人物或物件', '所在地点', '移动说明'],
      },
      {
        candidate: canonCandidate({ id: 'canon-5', ordinal: 5, kind: 'character_knowledge', summary: '沈父知道名单被改过', payload: { character_name: '沈父', knowledge: '停产名单被人涂改' } }),
        labels: ['知情角色', '新获认知'],
      },
      {
        candidate: canonCandidate({ id: 'canon-6', ordinal: 6, kind: 'future_knowledge', summary: '沈砚记得改制年份', payload: { holder_name: '沈砚', knowledge: '工厂将在两年后改制', confidence: 'likely', event_year: 2000 } }),
        labels: ['持有者', '未来知识', '可信程度', '发生年份'],
      },
      {
        candidate: canonCandidate({ id: 'canon-7', ordinal: 7, kind: 'story_thread', summary: '名单来源成为新伏笔', payload: { title: '谁改了名单', status: 'open', summary: '纸张来自厂长办公室' } }),
        labels: ['线索标题', '线索状态', '线索说明'],
      },
      {
        candidate: canonCandidate({ id: 'canon-8', ordinal: 8, kind: 'progression', summary: '沈砚掌握谈判能力', payload: { character_name: '沈砚', system: '商业能力', rank: '入门', change: '第一次说服工人代表' } }),
        labels: ['成长角色', '体系', '境界或能力', '成长变化'],
      },
      {
        candidate: canonCandidate({ id: 'canon-9', ordinal: 9, kind: 'timeline_event', summary: '停产名单提前张贴', payload: { layer: 'novel', event_year: 1998, title: '停产名单张贴', summary: '较原时间线提前三天' } }),
        labels: ['时间线', '事件年份', '事件标题', '事件摘要'],
      },
    ]
    vi.spyOn(api, 'getLatestCanonReconciliation').mockResolvedValue(snapshot('ready', {
      canon_candidates: cases.map(({ candidate }) => candidate),
    }))
    const user = userEvent.setup()

    render(<ChapterFeedbackPanel project={project} chapter={chapter} onWorkspaceChanged={vi.fn()} />)

    for (const { candidate, labels } of cases) {
      const card = await screen.findByRole('article', { name: candidate.summary })
      await user.click(within(card).getByRole('button', { name: '编辑后接受' }))
      expect(within(card).getByLabelText('归档对象')).toBeEnabled()
      expect(within(card).getByLabelText('事实摘要')).toBeEnabled()
      labels.forEach((label) => expect(within(card).getByLabelText(label)).toBeEnabled())
    }
    expect(screen.queryByLabelText(/JSON/i)).not.toBeInTheDocument()
  })

  it('submits a fully edited typed Canon decision and refreshes the workspace', async () => {
    const candidate = canonCandidate()
    const initial = snapshot('ready', { canon_candidates: [candidate] })
    const accepted = canonCandidate({
      state: 'accepted',
      revision: 3,
      accepted_record_id: 'record-1',
      decided_at: '2026-09-12T00:00:03Z',
    })
    const after = snapshot('ready', {
      reconciliation: { ...initial.reconciliation, revision: 2 },
      canon_candidates: [accepted],
    })
    vi.spyOn(api, 'getLatestCanonReconciliation')
      .mockResolvedValueOnce(initial)
      .mockResolvedValueOnce(after)
    const decide = vi.spyOn(api, 'decideCanonReconciliation').mockResolvedValue({
      batch_id: 'batch-1',
      reconciliation_id: initial.reconciliation.id,
      reconciliation_revision: 2,
      replayed: false,
      accepted_canon_record_ids: ['record-1'],
      confirmed_preference_ids: [],
      rejected_candidate_ids: [],
      rolling_plan_replenishment_id: null,
    })
    vi.spyOn(api, 'getProjectSummary').mockResolvedValue(refreshedWorkspace)
    const onWorkspaceChanged = vi.fn()
    const user = userEvent.setup()

    render(<ChapterFeedbackPanel project={project} chapter={chapter} onWorkspaceChanged={onWorkspaceChanged} />)
    const card = await screen.findByRole('article', { name: candidate.summary })
    await user.click(within(card).getByRole('button', { name: '编辑后接受' }))
    await user.clear(within(card).getByLabelText('归档对象'))
    await user.type(within(card).getByLabelText('归档对象'), '沈砚：抉择')
    await user.clear(within(card).getByLabelText('事实摘要'))
    await user.type(within(card).getByLabelText('事实摘要'), '沈砚正式决定改变父亲命运')
    await user.clear(within(card).getByLabelText('当前状态'))
    await user.type(within(card).getByLabelText('当前状态'), '目标明确')
    await user.clear(within(card).getByLabelText('本章变化'))
    await user.type(within(card).getByLabelText('本章变化'), '从旁观转为行动')
    await user.click(screen.getByRole('button', { name: '提交 1 条事实决定' }))

    await waitFor(() => expect(decide).toHaveBeenCalledTimes(1))
    expect(decide).toHaveBeenCalledWith(project.id, initial.reconciliation.id, {
      reconciliation_id: initial.reconciliation.id,
      expected_reconciliation_revision: 1,
      idempotency_key: expect.stringMatching(/^canon-feedback:/),
      canon_decisions: [{
        candidate_id: candidate.id,
        expected_revision: 2,
        action: 'edit',
        edited_subject_key: '沈砚：抉择',
        edited_summary: '沈砚正式决定改变父亲命运',
        edited_payload: {
          character_name: '沈砚',
          state: '目标明确',
          change: '从旁观转为行动',
        },
      }],
      preference_decisions: [],
    })
    expect(onWorkspaceChanged).toHaveBeenCalledWith(refreshedWorkspace)
    expect(await screen.findByText('已写入 1 条，忽略 0 条。')).toBeVisible()
  })

  it('submits preference edits as a separate atomic batch', async () => {
    const preference = preferenceCandidate()
    const initial = snapshot('ready', { preference_candidates: [preference] })
    const confirmed = preferenceCandidate({
      state: 'confirmed',
      revision: 2,
      confirmed_preference_id: 'memory-1',
      decided_at: '2026-09-12T00:00:03Z',
    })
    const after = snapshot('decided', {
      reconciliation: { ...initial.reconciliation, state: 'decided', revision: 2 },
      preference_candidates: [confirmed],
    })
    vi.spyOn(api, 'getLatestCanonReconciliation')
      .mockResolvedValueOnce(initial)
      .mockResolvedValueOnce(after)
    const decide = vi.spyOn(api, 'decideCanonReconciliation').mockResolvedValue({
      batch_id: 'batch-2',
      reconciliation_id: initial.reconciliation.id,
      reconciliation_revision: 2,
      replayed: false,
      accepted_canon_record_ids: [],
      confirmed_preference_ids: ['memory-1'],
      rejected_candidate_ids: [],
      rolling_plan_replenishment_id: null,
    })
    vi.spyOn(api, 'getProjectSummary').mockResolvedValue(refreshedWorkspace)
    const user = userEvent.setup()

    render(<ChapterFeedbackPanel project={project} chapter={chapter} onWorkspaceChanged={vi.fn()} />)
    const card = await screen.findByRole('article', { name: preference.compact_rule })
    await user.click(within(card).getByRole('button', { name: '编辑后接受' }))
    await user.selectOptions(within(card).getByLabelText('适用范围'), 'chapter')
    await user.selectOptions(within(card).getByLabelText('偏好维度'), 'tension')
    await user.clear(within(card).getByLabelText('抽象偏好规则'))
    await user.type(within(card).getByLabelText('抽象偏好规则'), '揭示答案前先制造一次错误判断。')
    await user.clear(within(card).getByLabelText('置信度'))
    await user.type(within(card).getByLabelText('置信度'), '0.9')
    await user.click(screen.getByRole('button', { name: '提交 1 条偏好决定' }))

    await waitFor(() => expect(decide).toHaveBeenCalledTimes(1))
    expect(decide.mock.calls[0]?.[2]).toMatchObject({
      expected_reconciliation_revision: 1,
      canon_decisions: [],
      preference_decisions: [{
        candidate_id: preference.id,
        expected_revision: 1,
        action: 'edit',
        edited_scope_kind: 'chapter',
        edited_scope_value: chapter.id,
        edited_dimension: 'tension',
        edited_compact_rule: '揭示答案前先制造一次错误判断。',
        edited_confidence: 0.9,
      }],
    })
  })

  it('keeps local edits and the same idempotency key after a revision conflict', async () => {
    const candidate = canonCandidate()
    vi.spyOn(api, 'getLatestCanonReconciliation').mockResolvedValue(snapshot('ready', { canon_candidates: [candidate] }))
    const decide = vi.spyOn(api, 'decideCanonReconciliation')
      .mockRejectedValue(new ApiError('stale revision', 409, 'stale_reconciliation'))
    const user = userEvent.setup()

    render(<ChapterFeedbackPanel project={project} chapter={chapter} onWorkspaceChanged={vi.fn()} />)
    const card = await screen.findByRole('article', { name: candidate.summary })
    await user.click(within(card).getByRole('button', { name: '编辑后接受' }))
    const summary = within(card).getByLabelText('事实摘要')
    await user.clear(summary)
    await user.type(summary, '保留下来的本地事实编辑')
    await user.click(screen.getByRole('button', { name: '提交 1 条事实决定' }))

    expect(await screen.findByText('候选已有新版本。请先核对本地编辑，刷新后失效的选择将清除。')).toBeVisible()
    expect(within(card).getByLabelText('事实摘要')).toHaveValue('保留下来的本地事实编辑')

    await user.click(screen.getByRole('button', { name: '提交 1 条事实决定' }))
    await waitFor(() => expect(decide).toHaveBeenCalledTimes(2))
    expect(decide.mock.calls[0]?.[2].idempotency_key).toBe(decide.mock.calls[1]?.[2].idempotency_key)
  })

  it('shows the preference skip reason and adopts rolling plans only after an explicit click', async () => {
    const plan = rollingPlan()
    vi.spyOn(api, 'getLatestCanonReconciliation').mockResolvedValue(snapshot('ready', {
      reconciliation: {
        ...snapshot('ready').reconciliation,
        preference_skip_reason: '本章没有可比较的 AI 候选与作者定稿。',
      },
      rolling_plan_replenishment: plan,
    }))
    const adopt = vi.spyOn(api, 'adoptRollingPlanReplenishment').mockResolvedValue({
      ...plan,
      state: 'adopted',
      revision: 1,
      adoption_idempotency_key: 'adopt-key',
      decided_at: '2026-09-12T00:00:04Z',
    })
    vi.spyOn(api, 'getProjectSummary').mockResolvedValue(refreshedWorkspace)
    const user = userEvent.setup()

    render(<ChapterFeedbackPanel project={project} chapter={chapter} onWorkspaceChanged={vi.fn()} />)
    expect(await screen.findByText('本章没有可比较的 AI 候选与作者定稿。')).toBeVisible()
    expect(adopt).not.toHaveBeenCalled()

    await user.click(screen.getByRole('button', { name: '采用未来 3 章计划' }))

    await waitFor(() => expect(adopt).toHaveBeenCalledTimes(1))
    expect(adopt).toHaveBeenCalledWith(
      project.id,
      plan.id,
      plan.revision,
      plan.plans_sha256,
      expect.stringMatching(/^canon-feedback:/),
    )
    expect(await screen.findByText('已采用未来 3 章滚动计划。')).toBeVisible()
  })
})

const saved = {
  batch_id: 'saved', reconciliation_id: 'reconciliation-1', reconciliation_revision: 2,
  replayed: false, accepted_canon_record_ids: [], confirmed_preference_ids: [],
  rejected_candidate_ids: [], rolling_plan_replenishment_id: null,
}

function renderFeedback(initial: CanonReconciliationSnapshot, after = snapshot('decided')) {
  const request = vi.spyOn(api, 'getLatestCanonReconciliation').mockResolvedValueOnce(initial).mockResolvedValue(after)
  const decide = vi.spyOn(api, 'decideCanonReconciliation').mockResolvedValue(saved)
  vi.spyOn(api, 'getProjectSummary').mockResolvedValue(refreshedWorkspace)
  const changed = vi.fn()
  const enter = vi.fn()
  const view = render(
    <ChapterFeedbackNavigation.Provider value={{ enter, disabled: false }}>
      <ChapterFeedbackPanel project={project} chapter={chapter} onWorkspaceChanged={changed} />
    </ChapterFeedbackNavigation.Provider>,
  )
  return { request, decide, changed, enter, view }
}

function layeredFeedback() {
  const facts = Array.from({ length: 5 }, (_, i) => canonCandidate({
    id: `fact-${i}`, conflicts: [], summary: `已核实的变化${i}`,
  }))
  const clues = [1, 2].map((i) => canonCandidate({
    id: `clue-${i}`, revision: i, summary: `待判断的原句${i}`, conflicts: [],
    evidence: { ...canonCandidate().evidence, uncertain: true },
  }))
  const initial = snapshot('ready', { canon_candidates: [...facts, ...clues] })
  const remaining = snapshot('ready', {
    reconciliation: { ...initial.reconciliation, revision: 2 },
    canon_candidates: [...facts.map((item) => ({ ...item, state: 'accepted' as const })), ...clues],
  })
  return { initial, remaining }
}

describe('chapter feedback choices', () => {
  it('covers the space above the sticky actions and wraps the controls within the panel', async () => {
    const { readFileSync } = await vi.importActual<{ readFileSync(path: string, encoding: 'utf8'): string }>('node:fs')
    const css = ['src/components/ChapterFeedbackPanel.css', 'src/styles.css']
      .map((path) => readFileSync(path, 'utf8')).join('\n')
    render(<style>{css}</style>)
    renderFeedback(layeredFeedback().initial)
    const accept = await screen.findByRole('button', { name: '全部接受' })
    const batch = getComputedStyle(accept.closest('.chapter-feedback-batch')!)
    expect(batch.position).toBe('sticky')
    expect(batch.top).toBe('0px')
    expect(batch.backgroundColor).toBe(getComputedStyle(accept.closest('.chapter-feedback-panel')!).backgroundColor)
    expect(batch.boxShadow).toBe('0 -1.4rem 0 #fffdf8')
    expect(getComputedStyle(accept.closest('.chapter-feedback-review')!).gridTemplateColumns).toBe('minmax(0, 1fr)')
    expect(getComputedStyle(accept.parentElement!).flexWrap).toBe('wrap')
    fireEvent.click(accept)
    const submit = screen.getByRole('button', { name: '提交 5 条事实决定' })
    expect(getComputedStyle(submit).maxWidth).toBe('100%')
    expect(getComputedStyle(submit).whiteSpace).toBe('normal')
  })

  it('reports the submitted facts once and rejects only the remaining clues before navigating', async () => {
    const { initial, remaining } = layeredFeedback()
    const { request, decide, enter } = renderFeedback(initial, remaining)
    fireEvent.click(await screen.findByRole('button', { name: '全部接受' }))
    expect(screen.getByText(/将写入 5 条，忽略 0 条。/)).toHaveTextContent('不太确定的 2 条需逐条接受')
    fireEvent.click(screen.getByRole('button', { name: '提交 5 条事实决定' }))
    expect(await screen.findByText(/已写入 5 条；还剩 2 条不太确定的线索未处理，已收起/)).toHaveTextContent('展开逐条判断')
    expect(screen.getAllByText(/已写入/)).toHaveLength(1)
    expect(screen.queryByRole('article')).toBeNull()
    expect(screen.queryByRole('button', { name: /全部接受|接受其余|全部忽略|提交/ })).toBeNull()
    expect(screen.getByRole('button', { name: '查看这 2 条' })).toHaveAttribute('aria-expanded', 'false')
    expect(decide).toHaveBeenCalledOnce()
    expect(decide.mock.calls[0][2].canon_decisions.map((item) => item.candidate_id)).toEqual(
      ['fact-0', 'fact-1', 'fact-2', 'fact-3', 'fact-4'],
    )
    expect(enter).not.toHaveBeenCalled()
    request.mockResolvedValue(snapshot('decided'))
    fireEvent.click(screen.getByRole('button', { name: '忽略其余 2 条并写下一章' }))
    await waitFor(() => expect(enter).toHaveBeenCalledOnce())
    expect(decide).toHaveBeenCalledTimes(2)
    expect(decide.mock.calls[1][2]).toEqual({
      reconciliation_id: 'reconciliation-1', expected_reconciliation_revision: 2,
      idempotency_key: expect.stringMatching(/^canon-feedback:/), preference_decisions: [],
      canon_decisions: [
        { candidate_id: 'clue-1', expected_revision: 1, action: 'reject' },
        { candidate_id: 'clue-2', expected_revision: 2, action: 'reject' },
      ],
    })
    expect(decide.mock.calls[1][2].idempotency_key).not.toEqual(decide.mock.calls[0][2].idempotency_key)
  })

  it('expands remaining clues for individual decisions and protects a collapsed choice', async () => {
    const { remaining } = layeredFeedback()
    const { decide, enter } = renderFeedback(remaining)
    fireEvent.click(await screen.findByRole('button', { name: '查看这 2 条' }))
    expect(screen.getAllByRole('article')).toHaveLength(2)
    expect(screen.queryByText(/已收起/)).toBeNull()
    fireEvent.click(screen.getAllByRole('button', { name: '接受' })[0])
    fireEvent.click(screen.getByRole('button', { name: '收起不太确定的线索' }))
    expect(screen.queryByRole('button', { name: /全部接受|接受其余|并写下一章/ })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '忽略其余' }))
    expect(screen.getByText(/将写入 1 条，忽略 1 条。/)).toHaveTextContent('本次将写入 1 条，忽略 1 条。')
    expect(decide).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: '提交 2 条事实决定' }))
    await screen.findByText('已写入 1 条，忽略 1 条。')
    expect(decide.mock.calls[0][2].canon_decisions).toEqual([
      { candidate_id: 'clue-1', expected_revision: 1, action: 'accept', reviewed_clue: true },
      { candidate_id: 'clue-2', expected_revision: 2, action: 'reject' },
    ])
    expect(enter).not.toHaveBeenCalled()
  })

  it('keeps a newly proposed rolling plan separate from ignoring the clues', async () => {
    const { remaining } = layeredFeedback()
    const { decide, enter } = renderFeedback(remaining, snapshot('decided', { rolling_plan_replenishment: rollingPlan() }))
    const adopt = vi.spyOn(api, 'adoptRollingPlanReplenishment')
    fireEvent.click(await screen.findByRole('button', { name: '忽略其余 2 条并写下一章' }))
    expect(await screen.findByText('已忽略剩余 2 条线索。')).toBeVisible()
    expect(screen.getByRole('button', { name: '采用未来 3 章计划' })).toBeEnabled()
    expect(decide).toHaveBeenCalledOnce()
    expect(adopt).not.toHaveBeenCalled()
    expect(enter).not.toHaveBeenCalled()
  })

  it('reuses the rejection key on retry and never navigates past a version conflict', async () => {
    const { remaining } = layeredFeedback()
    const { decide, enter } = renderFeedback(remaining, snapshot('decided', { rolling_plan_replenishment: rollingPlan() }))
    decide.mockRejectedValueOnce(new Error('网络中断')).mockRejectedValueOnce(new ApiError('冲突', 409))
    const ignore = await screen.findByRole('button', { name: '忽略其余 2 条并写下一章' })
    fireEvent.click(ignore)
    expect(await screen.findByRole('alert')).toHaveTextContent('网络中断')
    fireEvent.click(ignore)
    expect(await screen.findByRole('button', { name: '刷新候选' })).toBeVisible()
    expect(decide.mock.calls[1][2]).toEqual(decide.mock.calls[0][2])
    expect(enter).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: '刷新候选' }))
    expect(await screen.findByRole('button', { name: '采用未来 3 章计划' })).toBeVisible()
    expect(enter).not.toHaveBeenCalled()
  })

  it('shows twelve suggestions across kinds, keeps extra clues and discloses only human-readable sources', async () => {
    const uuid = '0e3247fa-05ca-45cd-b8b9-438e677d6064'
    const items = Array.from({ length: 13 }, (_, i) => canonCandidate({
      id: `c-${i}`, ordinal: i + 1, summary: `人物变化${i + 1}`, conflicts: [],
      evidence: { ...canonCandidate().evidence, approval_version_id: uuid },
    }))
    items[0].summary = '同一对象仅保留最后一次变化，请核对前序事件；沈砚离开工厂。'
    renderFeedback(snapshot('ready', {
      approval_number: 3, canon_candidates: items, preference_candidates: [preferenceCandidate()],
    }))
    expect(await screen.findAllByRole('article')).toHaveLength(12)
    const panel = screen.getByRole('region', { name: '这一章留下了什么' })
    expect(panel.textContent).not.toMatch(/CANON|PREFERENCE|ROLLING PLAN|字符位置|候选序号|归档对象|前序事件/)
    expect(panel.textContent).not.toContain(uuid)
    const card = screen.getByRole('article', { name: '沈砚离开工厂。' })
    expect(within(card).getByText(items[0].evidence.excerpt)).toBeVisible()
    fireEvent.click(within(card).getByRole('button', { name: '查看出处' }))
    expect(within(card).getByText('第 3 次定稿')).toBeVisible()
    expect(within(card).getByText('字符位置')).toBeVisible()
    expect(panel.textContent).not.toContain(uuid)
    const more = screen.getByRole('button', { name: '另有 2 条不太确定的线索' })
    fireEvent.click(more)
    expect(screen.getAllByRole('article')).toHaveLength(14)
    expect(screen.getByText(preferenceCandidate().compact_rule)).toBeVisible()
    fireEvent.click(more)
    expect(screen.getAllByRole('article')).toHaveLength(12)
  })

  it('previews a single combined batch and never bulk accepts a conflict', async () => {
    const items = [canonCandidate(), canonCandidate({ id: 'safe', summary: '林川抵达南平', conflicts: [] })]
    const { decide, changed } = renderFeedback(snapshot('ready', {
      canon_candidates: items, preference_candidates: [preferenceCandidate()],
    }))
    fireEvent.click(await screen.findByRole('button', { name: '全部接受' }))
    expect(decide).not.toHaveBeenCalled()
    const conflict = screen.getByRole('article', { name: items[0].summary })
    expect(within(conflict).getByRole('button', { name: '接受' })).toHaveAttribute('aria-pressed', 'false')
    expect(screen.getByText(/将写入 2 条，忽略 0 条。/)).toHaveTextContent('需单独核对')
    expect(document.querySelectorAll('.chapter-feedback-panel .state-primary')).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: '提交 2 条决定' }))
    await waitFor(() => expect(changed).toHaveBeenCalledWith(refreshedWorkspace))
    expect(decide).toHaveBeenCalledOnce()
    expect(decide.mock.calls[0][2]).toMatchObject({
      canon_decisions: [{ candidate_id: 'safe', action: 'accept', expected_revision: 2 }],
      preference_decisions: [{ candidate_id: 'preference-1', action: 'accept', expected_revision: 1 }],
    })
    expect(localStorage.length).toBe(0)
  })

  it('allows a blank rejection and preserves a shortcut when accepting the rest', async () => {
    const items = [canonCandidate(), canonCandidate({ id: 'c2', summary: '林川签约。', conflicts: [] }),
      canonCandidate({ id: 'c3', summary: '林川辞职。', conflicts: [] })]
    const { decide } = renderFeedback(snapshot('ready', { canon_candidates: items }))
    const reject = await screen.findAllByRole('button', { name: '拒绝' })
    fireEvent.click(reject[0])
    expect(screen.getByRole('button', { name: '提交 1 条事实决定' })).toBeEnabled()
    for (const reason of ['不是事实', '重复', '说法不准', '只是角色说法']) {
      expect(screen.getByRole('button', { name: reason })).toBeEnabled()
    }
    fireEvent.click(screen.getByRole('button', { name: '只是角色说法' }))
    fireEvent.click(reject[1])
    fireEvent.click(screen.getByRole('button', { name: '接受其余' }))
    expect(screen.getByText('将写入 1 条，忽略 2 条。')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: '提交 3 条事实决定' }))
    await screen.findByText('已写入 1 条，忽略 2 条。')
    expect(decide.mock.calls[0][2].canon_decisions).toEqual([
      { candidate_id: 'canon-1', action: 'reject', expected_revision: 2, rejection_reason: '只是角色说法' },
      { candidate_id: 'c2', action: 'reject', expected_revision: 2 },
      { candidate_id: 'c3', action: 'accept', expected_revision: 2 },
    ])
  })

  it('ignores every candidate including conflicts and collapsed clues with one confirmation', async () => {
    const items = Array.from({ length: 13 }, (_, i) => canonCandidate({ id: `c-${i}` }))
    const { decide } = renderFeedback(snapshot('ready', { canon_candidates: items }))
    fireEvent.click(await screen.findByRole('button', { name: '全部忽略' }))
    expect(screen.getByText(/将写入 0 条，忽略 13 条/)).toBeVisible()
    expect(decide).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: '提交 13 条事实决定' }))
    await screen.findByText('已写入 0 条，忽略 13 条。')
    expect(decide.mock.calls[0][2].canon_decisions).toEqual(items.map((candidate) => ({
      candidate_id: candidate.id, action: 'reject', expected_revision: candidate.revision,
    })))
  })

  it('skips even selected items without writing them and allows a later individual acceptance', async () => {
    const initial = snapshot('ready', { canon_candidates: [canonCandidate()] })
    const after = snapshot('decided', {
      reconciliation: { ...snapshot('decided').reconciliation, revision: 2 },
      canon_candidates: [canonCandidate({ state: 'skipped', revision: 3 })],
    })
    const { decide, enter, request } = renderFeedback(initial, after)
    fireEvent.click(await screen.findByRole('button', { name: '接受' }))
    fireEvent.click(screen.getByRole('button', { name: '这一章先不处理，继续写下一章' }))
    fireEvent.click(await screen.findByRole('button', { name: '进入下一章' }))
    expect(enter).toHaveBeenCalledOnce()
    expect(localStorage.length).toBe(0)
    expect(decide.mock.calls[0][2]).toMatchObject({
      skip_remaining: true, expected_reconciliation_revision: 1, canon_decisions: [], preference_decisions: [],
    })
    request.mockResolvedValue(snapshot('decided'))
    fireEvent.click(screen.getByRole('button', { name: '查看已跳过的 1 条线索' }))
    const button = screen.getByRole('button', { name: '接受' })
    expect(button).toHaveAttribute('aria-pressed', 'false')
    fireEvent.click(button)
    fireEvent.click(screen.getByRole('button', { name: '提交 1 条事实决定' }))
    await screen.findByText('已写入 1 条，忽略 0 条。')
    expect(decide.mock.calls[1][2]).toMatchObject({
      expected_reconciliation_revision: 2,
      canon_decisions: [{ candidate_id: 'canon-1', action: 'accept', expected_revision: 3 }],
    })
  })

  it('retains drafts after remount and chapter switches, discarding a superseded version', async () => {
    const initial = snapshot('ready', { canon_candidates: [canonCandidate()], preference_candidates: [preferenceCandidate()] })
    const read = vi.spyOn(api, 'getLatestCanonReconciliation').mockResolvedValue(initial)
    const panel = (id: string) => <ChapterFeedbackPanel project={project} chapter={{ ...chapter, id }} onWorkspaceChanged={vi.fn()} />
    const view = render(panel(chapter.id))
    fireEvent.click((await screen.findAllByRole('button', { name: '编辑后接受' }))[0])
    fireEvent.change(screen.getByLabelText('事实摘要'), { target: { value: '保留这个改动' } })
    fireEvent.click(screen.getAllByRole('button', { name: '拒绝' })[1])
    view.rerender(panel('another-chapter'))
    await screen.findByText(preferenceCandidate().compact_rule)
    expect(screen.queryByLabelText('事实摘要')).not.toBeInTheDocument()
    view.unmount()
    const reopened = render(panel(chapter.id))
    expect(await screen.findByLabelText('事实摘要')).toHaveValue('保留这个改动')
    expect(screen.getAllByRole('button', { name: '拒绝' })[1]).toHaveAttribute('aria-pressed', 'true')
    reopened.unmount()
    read.mockResolvedValue({ ...initial, reconciliation: { ...initial.reconciliation, revision: 10 } })
    render(panel(chapter.id))
    await screen.findByText(preferenceCandidate().compact_rule)
    expect(screen.queryByLabelText('事实摘要')).not.toBeInTheDocument()
    expect(localStorage.length).toBe(0)
  })

  it('still lets the author submit when local storage is unavailable', async () => {
    const fail = () => { throw new Error('unavailable') }
    for (const action of ['getItem', 'setItem', 'removeItem'] as const) {
      vi.spyOn(Object.getPrototypeOf(localStorage), action).mockImplementation(fail)
    }
    const { decide } = renderFeedback(snapshot('ready', { canon_candidates: [canonCandidate()] }))
    fireEvent.click(await screen.findByRole('button', { name: '接受' }))
    fireEvent.click(screen.getByRole('button', { name: '提交 1 条事实决定' }))
    await screen.findByText('已写入 1 条，忽略 0 条。')
    expect(decide).toHaveBeenCalledOnce()
  })
})

describe('feedback version and confirmation safeguards', () => {
  it('marks a conflict as reviewed only after the author accepts that card individually', async () => {
    const { decide } = renderFeedback(snapshot('ready', {
      canon_candidates: [canonCandidate(), canonCandidate({ id: 'safe', conflicts: [], summary: '林川抵达南平。' })],
    }))
    fireEvent.click((await screen.findAllByRole('button', { name: '接受' }))[0])
    fireEvent.click(screen.getByRole('button', { name: '接受其余' }))
    expect(decide).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: '提交 2 条事实决定' }))
    await screen.findByText('已写入 2 条，忽略 0 条。')
    expect(decide.mock.calls[0][2].canon_decisions).toEqual([
      { candidate_id: 'canon-1', action: 'accept', expected_revision: 2, reviewed_conflict: true },
      { candidate_id: 'safe', action: 'accept', expected_revision: 2 },
    ])
  })

  it('clears stale drafts and never offers a write or plan for an older approval', async () => {
    const initial = snapshot('ready', { canon_candidates: [canonCandidate()] })
    const { view, decide } = renderFeedback(initial, { ...initial, rolling_plan_replenishment: rollingPlan() })
    fireEvent.click(await screen.findByRole('button', { name: '接受' }))
    expect(localStorage.length).toBe(1)
    view.unmount()
    render(<ChapterFeedbackPanel project={project} chapter={{ ...chapter, revision: 8 }} onWorkspaceChanged={vi.fn()} />)
    expect(await screen.findByRole('alert')).toHaveTextContent('正文版本已变化')
    expect(localStorage.length).toBe(0)
    fireEvent.click(screen.getByRole('button', { name: '查看 1 条已失效记录' }))
    expect(screen.getByText(canonCandidate().summary)).toBeVisible()
    expect(screen.queryByRole('button', { name: /接受|提交|采用/ })).not.toBeInTheDocument()
    expect(decide).not.toHaveBeenCalled()
  })

  it('clears saved choices on success even when the subsequent refresh needs retrying', async () => {
    const { decide, request } = renderFeedback(snapshot('ready', { preference_candidates: [preferenceCandidate()] }))
    fireEvent.click(await screen.findByRole('button', { name: '拒绝' }))
    request.mockRejectedValueOnce(new Error('fetch_failed'))
    fireEvent.click(screen.getByRole('button', { name: '提交 1 条偏好决定' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('决定已保存')
    expect(localStorage.length).toBe(0)
    expect(screen.queryByRole('button', { name: /提交/ })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '刷新候选' }))
    expect(await screen.findByRole('button', { name: '进入下一章' })).toBeEnabled()
    expect(decide).toHaveBeenCalledOnce()
    expect(decide.mock.calls[0][2].preference_decisions).toEqual([
      { candidate_id: 'preference-1', action: 'reject', expected_revision: 1 },
    ])
  })

  it('shows the proposed plan after skipping and keeps adoption separate from the skip', async () => {
    const plan = rollingPlan({ source_canon_record_ids: [] })
    const { decide } = renderFeedback(snapshot('ready', { canon_candidates: [canonCandidate()] }), snapshot('decided', {
      canon_candidates: [canonCandidate({ state: 'skipped', revision: 3 })],
      rolling_plan_replenishment: plan,
    }))
    const adopt = vi.spyOn(api, 'adoptRollingPlanReplenishment').mockResolvedValue({ ...plan, state: 'adopted', revision: 1 })
    fireEvent.click(await screen.findByRole('button', { name: '这一章先不处理，继续写下一章' }))
    const primary = await screen.findByRole('button', { name: '采用未来 3 章计划' })
    expect(decide).toHaveBeenCalledOnce()
    expect(adopt).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: '进入下一章' })).not.toBeInTheDocument()
    expect(primary).toHaveClass('state-primary')
    fireEvent.click(primary)
    expect(await screen.findByRole('button', { name: '进入下一章' })).toBeEnabled()
    expect(adopt).toHaveBeenCalledOnce()
  })
})
