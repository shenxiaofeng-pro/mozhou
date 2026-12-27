import type { CanonDeltaCandidate, CanonReconciliationSnapshot, Chapter, Job, WorkspaceSummary } from '@mozhou/contracts'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { api } from '../api'
import { ChapterFeedbackPanel } from './ChapterFeedbackPanel'

const chapter: Chapter = {
  id: 'chapter', project_id: 'project', volume_number: 1, chapter_number: 1,
  title: '青崖', content: '白兰下山。城门已封。', status: 'approved', revision: 4,
  reader_promise: '', opening_hook: '', state_change: '', emotional_payoff: '',
  ending_cliffhanger: '', updated_at: '',
}
const project = { id: 'project', genre: 'eastern_fantasy' as const }
const ids = { project_id: project.id, chapter_id: chapter.id }
const hashes = { chapter_revision: 4, chapter_content_sha256: 'a'.repeat(64) }
const preview = {
  profile_name: '审校专线', model: '测试模型', character_count: 10,
  entity_count: 2, thread_count: 1, estimated_cost_microusd: null,
  preview_sha256: 'f'.repeat(64), has_result: false,
}
const reading = {
  id: 'reading-task', state: 'running' as const, base_revision: 1,
  error_message: null, current_step: '正在通读本章定稿',
}
const job: Job = {
  ...ids, ...reading, parent_job_id: 'local-job', kind: 'review', workflow: 'canon_reading_v1',
  idempotency_key: 'key', progress_current: 0, progress_total: 2, estimated_calls: 1,
  completed_calls: 0, provider: 'openai', provider_profile_id: null, model: '测试模型',
  lease_owner: null, lease_expires_at: null, heartbeat_at: null, error_code: null,
  created_at: '', updated_at: '', started_at: null, completed_at: null,
}
const action = '让 AI 通读本章，补充事实'
const status = {
  configured: true, provider: 'openai' as const, model: '测试模型',
  key_source: null, profile_id: null, profile_name: null,
}

function candidate(ordinal: number, source: 'ai' | 'local' = 'local', uncertain = false): CanonDeltaCandidate {
  const title = `变化第${ordinal}条`
  return {
    id: `fact-${ordinal}`, ordinal, project_id: project.id, reconciliation_id: 'approval-review',
    summary: title, subject_key: title, kind: 'timeline_event', state: 'candidate', revision: 0,
    payload: { title, summary: title, layer: 'novel', event_year: null }, payload_sha256: 'a',
    evidence: {
      ...hashes, chapter_id: chapter.id, approval_version_id: 'version', source, uncertain,
      start_char: 0, end_char: 5, excerpt: '白兰下山。', excerpt_sha256: 'a',
    },
    conflicts: [], evidence_sha256: 'a', accepted_record_id: null, rejection_reason: null,
    created_at: '', updated_at: '', decided_at: null,
  }
}

function snapshot(candidates: CanonDeltaCandidate[] = []): CanonReconciliationSnapshot {
  return {
    approval: {
      ...ids, ...hashes, id: 'approval', chapter_version_id: 'version',
      source_writing_outcome_id: null, created_at: '',
    },
    reconciliation: {
      ...ids, id: 'approval-review', approval_id: 'approval', job_id: 'local-job',
      revision: 1, state: candidates.length ? 'ready' : 'decided', context_packet_id: null,
      context_packet_sha256: null, context_dependency_fingerprint_sha256: null,
      preference_skip_reason: null, error_message: null, created_at: '', completed_at: '', updated_at: '',
    },
    canon_candidates: candidates, preference_candidates: [], rolling_plan_replenishment: null,
  }
}

function open() {
  return render(<ChapterFeedbackPanel project={project} chapter={chapter} onWorkspaceChanged={vi.fn()} />)
}

function decisions() {
  vi.spyOn(api, 'getProjectSummary').mockResolvedValue({ project } as WorkspaceSummary)
  return vi.spyOn(api, 'decideCanonReconciliation').mockResolvedValue({
    reconciliation_id: 'approval-review', batch_id: 'batch', reconciliation_revision: 2, replayed: false,
    accepted_canon_record_ids: ['accepted'], confirmed_preference_ids: [],
    rejected_candidate_ids: ['fact-2'], rolling_plan_replenishment_id: null,
  })
}

beforeEach(() => {
  vi.spyOn(api, 'getAiStatus').mockResolvedValue(status)
})

afterEach(() => {
  cleanup()
  localStorage.clear()
  vi.restoreAllMocks()
})

describe('补充定稿事实', () => {
  it('接受一条再忽略其余，提交后写入一条', async () => {
    vi.spyOn(api, 'getLatestCanonReconciliation')
      .mockResolvedValueOnce(snapshot([candidate(1), candidate(2)])).mockResolvedValue(snapshot())
    const submit = decisions()
    open()
    fireEvent.click((await screen.findAllByRole('button', { name: '接受' }))[0])
    fireEvent.click(screen.getByRole('button', { name: '忽略其余' }))
    expect(screen.getByText('将写入 1 条，忽略 1 条。')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: '提交 2 条事实决定' }))
    expect(await screen.findByText('已写入 1 条，忽略 1 条。')).toBeVisible()
    expect(submit.mock.calls[0][2].canon_decisions).toEqual([
      { candidate_id: 'fact-1', action: 'accept', expected_revision: 0 },
      { candidate_id: 'fact-2', action: 'reject', expected_revision: 0 },
    ])
  })

  it('不确定的原句不占十二条，全部接受不选它，忽略其余计入它', async () => {
    const facts = [candidate(13, 'local', true), ...Array.from({ length: 12 }, (_, i) => candidate(i + 1))]
    vi.spyOn(api, 'getLatestCanonReconciliation').mockResolvedValue({ ...snapshot(facts), reorganized: true })
    open()
    expect(await screen.findByText('已按新规则重新整理。')).toBeVisible()
    expect(screen.getByText(/不太确定的 1 条需逐条接受。/)).toBeVisible()
    expect(screen.queryByText(/本次将写入|与 0 条偏好候选/)).toBeNull()
    expect(screen.getAllByRole('article')).toHaveLength(12)
    expect(screen.queryByText('变化第13条')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '全部接受' }))
    expect(screen.getByText(/将写入 12 条，忽略 0 条/)).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: '另有 1 条不太确定的线索' }))
    const clue = within(screen.getByRole('article', { name: '变化第13条' }))
    expect(clue.getByRole('button', { name: '接受' })).toHaveAttribute('aria-pressed', 'false')
    fireEvent.click(screen.getByRole('button', { name: '忽略其余' }))
    expect(screen.getByText(/本次将写入 0 条，忽略 1 条/)).toBeVisible()
    expect(clue.getByRole('button', { name: '拒绝' })).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(screen.getByRole('button', { name: '清空选择' }))
    fireEvent.click(clue.getByRole('button', { name: '接受' }))
    expect(screen.getByText(/本次将写入 1 条，忽略 0 条/)).toBeVisible()
  })

  it('新规则下超过十二条的普通候选仍可批量接受，不标为不确定', async () => {
    const facts = Array.from({ length: 13 }, (_, i) => candidate(i + 1))
    vi.spyOn(api, 'getLatestCanonReconciliation').mockResolvedValue({ ...snapshot(facts), local_rules_version: 2 })
    open()
    expect(await screen.findByRole('button', { name: '另有 1 条候选' })).toBeVisible()
    expect(screen.queryByText(/不太确定/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '全部接受' }))
    expect(screen.getByText(/将写入 13 条，忽略 0 条/)).toBeVisible()
  })

  it('无可用审校线路时由公共连接入口接管，空列表说明本地规则局限', async () => {
    vi.mocked(api.getAiStatus).mockResolvedValue({ ...status, task_routes: { review: { ...status, configured: false } } })
    vi.spyOn(api, 'getLatestCanonReconciliation').mockResolvedValue(snapshot())
    const prepare = vi.spyOn(api, 'previewCanonReading')
    open()
    expect(await screen.findByRole('button', { name: '先连接 AI 模型' })).toHaveClass('state-primary')
    expect(screen.getByText(/本地规则没有找到明确的变化，不代表这一章没有变化/)).toBeVisible()
    expect(prepare).not.toHaveBeenCalled()
  })

  it('预览不外发，确认后刷新面板仍显示结果与原来的编辑', async () => {
    const initial = snapshot([candidate(1)])
    const read = vi.spyOn(api, 'getLatestCanonReconciliation').mockResolvedValue(initial)
    vi.spyOn(api, 'previewCanonReading').mockResolvedValue({ ...preview, character_count: 1377 })
    const submit = vi.spyOn(api, 'submitCanonReading').mockResolvedValue(job)
    const decide = decisions()
    const view = open()
    fireEvent.click(await screen.findByRole('button', { name: '编辑后接受' }))
    fireEvent.change(screen.getByLabelText('事实摘要'), { target: { value: '正在修订的事实' } })
    fireEvent.click(screen.getByRole('button', { name: action }))
    expect(await screen.findByText('未配置价格，无法估算')).toBeVisible()
    expect(screen.getByText(/审校专线.*测试模型/)).toBeVisible()
    expect(screen.getByText(/本章定稿正文（1,377 字）.*人物和资源.*伏笔/)).toBeVisible()
    expect(screen.getByRole('button', { name: '确认发送并通读' })).toHaveClass('state-primary')
    expect(submit).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: '确认发送并通读' }))
    expect(await screen.findByText(/正在通读本章定稿/)).toBeVisible()
    expect(submit).toHaveBeenCalledWith(project.id, 'approval-review', {
      expected_revision: 1, preview_sha256: preview.preview_sha256,
      confirm_external_processing: true, protected_ids: ['fact-1'], reread: false,
    })
    view.unmount()
    read.mockResolvedValueOnce({ ...initial, reading }).mockResolvedValue({
      ...snapshot([candidate(1), candidate(2, 'ai')]),
      reconciliation: { ...initial.reconciliation, revision: 2 },
      reading: { ...reading, state: 'succeeded', missing_evidence: 2, current_step: '通读完成，补充了 1 条。' },
    })
    open()
    expect(await screen.findByText(/正在通读本章定稿/)).toBeVisible()
    expect(await screen.findByText('通读完成，补充了 1 条。另有 2 条没有采用：2 条找不到原文依据。', {}, { timeout: 3000 })).toBeVisible()
    expect(screen.getByLabelText('事实摘要')).toHaveValue('正在修订的事实')
    expect(screen.getByText('AI 通读')).toBeVisible()
    expect(screen.getByText('本地规则')).toBeVisible()
    expect(decide).not.toHaveBeenCalled()
    expect(submit).toHaveBeenCalledOnce()
  })

  it('离开时完成通读也能恢复未提交的选择，只有明确重新通读才再次发出请求', async () => {
    const initial = snapshot([candidate(1)])
    vi.spyOn(api, 'getLatestCanonReconciliation').mockResolvedValueOnce(initial).mockResolvedValue({
      ...snapshot([candidate(1), candidate(2, 'ai')]),
      reconciliation: { ...initial.reconciliation, revision: 2 },
      reading: { ...reading, state: 'succeeded', current_step: '通读完成。' },
    })
    vi.spyOn(api, 'previewCanonReading').mockResolvedValue({
      ...preview, has_result: true, estimated_cost_microusd: 5678,
    })
    const submit = vi.spyOn(api, 'submitCanonReading').mockResolvedValue(job)
    const view = open()
    fireEvent.click(await screen.findByRole('button', { name: '接受' }))
    view.unmount()
    open()
    expect(await screen.findByText('提交 1 条事实决定')).toBeVisible()
    expect(screen.queryByText(/可能再次收费|相同内容已有结果/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '重新通读' }))
    expect(await screen.findByText(/预估费用约 0.005678 美元/)).toBeVisible()
    expect(screen.getByText(/相同内容已有结果，重新通读会再次调用模型，可能再次收费/)).toBeVisible()
    expect(submit).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: '重新通读' }))
    await waitFor(() => expect(submit).toHaveBeenCalledOnce())
    expect(submit.mock.calls[0][2].reread).toBe(true)
  })

  it('运行时可取消，重试前可以退出确认并继续处理本地候选', async () => {
    const initial = snapshot([candidate(1)])
    vi.spyOn(api, 'getLatestCanonReconciliation').mockResolvedValueOnce({ ...initial, reading })
      .mockResolvedValue({ ...initial, reading: { ...reading, state: 'cancelled' } })
    const cancel = vi.spyOn(api, 'cancelJob').mockResolvedValue({ ...job, state: 'cancelled' })
    vi.spyOn(api, 'previewCanonReading').mockResolvedValue(preview)
    const submit = vi.spyOn(api, 'submitCanonReading')
    open()
    fireEvent.click(await screen.findByRole('button', { name: '取消通读' }))
    expect(await screen.findByText('已取消通读。本地候选已保留。')).toBeVisible()
    expect(cancel).toHaveBeenCalledWith(job.id)
    fireEvent.click(screen.getByRole('button', { name: '重试通读' }))
    fireEvent.click(await screen.findByRole('button', { name: '暂不发送' }))
    expect(submit).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: '接受' })).toBeEnabled()
  })

  it('完成后只说明本次结果，AI 在前，类型和来源共用一行，冲突显示原有事实', async () => {
    const local = candidate(1)
    local.conflicts = [{
      kind: 'supersedes', summary: '目前记的是「白兰，青崖」。', existing_record_id: 'record',
    }]
    vi.spyOn(api, 'getLatestCanonReconciliation').mockResolvedValue({
      ...snapshot([local, candidate(2, 'local', true), ...[3, 4, 5, 6, 7].map((i) => candidate(i, 'ai'))]),
      reading: { ...reading, state: 'succeeded', current_step: '通读完成，补充了 5 条。',
        missing_evidence: 1, invalid_payloads: 1 },
    })
    open()
    expect(await screen.findByText('通读完成，补充了 5 条。另有 2 条没有采用：1 条找不到原文依据，1 条内容不完整。')).toBeVisible()
    expect(screen.queryByText(/再次调用模型|再次收费/)).toBeNull()
    expect(screen.queryByRole('button', { name: action })).toBeNull()
    expect(screen.getByRole('button', { name: '重新通读' })).toBeVisible()
    const cards = screen.getAllByRole('article')
    expect(cards).toHaveLength(6)
    expect(cards[0]).toHaveAccessibleName('变化第3条')
    expect(cards[5]).toHaveAccessibleName('变化第1条')
    const origin = within(cards[5]).getByText('本地规则')
    expect(origin).toHaveClass('chapter-feedback-origin')
    expect(origin.parentElement).toHaveClass('chapter-feedback-labels')
    expect(origin.parentElement).toBe(within(cards[5]).getByText('时间线事件').parentElement)
    expect(within(cards[5]).getByText('目前记的是「白兰，青崖」。')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: '另有 1 条不太确定的线索' }))
    expect(screen.getAllByRole('article').at(-1)).toHaveAccessibleName('变化第2条')
  })

  it.each(['模型请求超时，可安全重试', '模型请求超时，可安全重试。'])('失败原因和保留提示之间只有一个句号 %s', async (message) => {
    vi.spyOn(api, 'getLatestCanonReconciliation').mockResolvedValue({
      ...snapshot([candidate(1)]),
      reading: { ...reading, state: 'failed', error_message: message },
    })
    open()
    expect(await screen.findByText('模型请求超时，可安全重试。本地候选已保留。')).toBeVisible()
  })

  it('补充确认只选择新候选，已跳过的需要主动展开', async () => {
    vi.spyOn(api, 'getLatestCanonReconciliation').mockResolvedValueOnce(snapshot([
      { ...candidate(1), state: 'skipped' }, candidate(2, 'ai'),
    ])).mockResolvedValue(snapshot())
    const submit = decisions()
    open()
    expect(await screen.findByText('查看已跳过的 1 条线索')).toBeVisible()
    expect(screen.queryByText('变化第1条')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '全部接受' }))
    fireEvent.click(screen.getByRole('button', { name: '提交 1 条事实决定' }))
    await screen.findByText('已写入 1 条，忽略 0 条。')
    expect(submit.mock.calls[0][2].canon_decisions).toEqual([
      { candidate_id: 'fact-2', action: 'accept', expected_revision: 0 },
    ])
  })
})
