import type { Job, JobDetail, Project, ResearchPreview, ResearchSession, ResearchWorkspace } from '@mozhou/contracts'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { checkModelSetup, mockDisconnected } from '../modelTestHelpers'
import { api } from '../api'
import { ResearchWorkbenchPage } from './ResearchWorkbenchPage'

const project: Project = {
  id: 'project-1', title: '南平新局', genre: 'urban_rebirth', rebirth_year: 1992,
  rebirth_location: '南平', chapter_target_words: 3000, safety_buffer_chapters: 3,
  created_at: '2026-08-11T00:00:00Z', updated_at: '2026-08-11T00:00:00Z',
}

const preview: ResearchPreview = {
  source_set_sha256: 'a'.repeat(64),
  sources: [{ source_document_id: null, label: '临时粘贴资料', source_format: 'paste', character_count: 18, content_sha256: 'b'.repeat(64) }],
  character_count: 18, estimated_calls: 1, estimated_input_tokens: 20, estimated_output_tokens: 100,
  estimated_cost_microusd: null, profile_id: null, profile_name: '本地规则', provider: 'local', model: 'research-rules-v1',
  requires_external_confirmation: false, data_types: ['研究问题', '来源原文'], content_scope: '1 份来源，共 18 字符',
}

const session: ResearchSession = {
  id: 'session-1', project_id: project.id, title: '纸价研究', question: '1992 年纸价如何？',
  era_start: 1992, era_end: 1992, region: '南平', material_type: '行业资料', mode: 'local',
  state: 'ready', source_set_sha256: preview.source_set_sha256, job_id: null, invalid_ai_findings: 0,
  finding_count: 0, candidate_count: 0, created_at: '2026-08-11T00:00:00Z', updated_at: '2026-08-11T00:00:00Z',
}

describe('ResearchWorkbenchPage', () => {
  afterEach(() => { cleanup(); vi.useRealTimers(); vi.restoreAllMocks() })

  it('keeps local research available and preserves the question in AI setup', async () => {
    mockDisconnected()
    vi.spyOn(api, 'listSourceDocuments').mockResolvedValue([])
    vi.spyOn(api, 'listResearchSessions').mockResolvedValue([])
    render(<ResearchWorkbenchPage project={project} onBack={vi.fn()} onSourceCardsChanged={vi.fn()} />)
    await screen.findByText('尚无研究任务')
    expect(screen.getByText(/暂无资料。可在书架的「全局资料码头」/)).toBeVisible()
    const question = screen.getByLabelText('研究问题')
    fireEvent.change(question, { target: { value: '纸价如何？' } })
    expect(screen.getByRole('button', { name: '预览范围与费用' })).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('提取模式'), { target: { value: 'ai' } })
    await checkModelSetup()
    expect(question).toHaveValue('纸价如何？')
    expect(screen.getByLabelText('提取模式')).toHaveValue('ai')
  })

  it('previews a frozen local source set before creating an isolated research task', async () => {
    vi.spyOn(api, 'listSourceDocuments').mockResolvedValue([])
    vi.spyOn(api, 'listResearchSessions').mockResolvedValue([])
    const inspect = vi.spyOn(api, 'previewResearch').mockResolvedValue(preview)
    const submit = vi.spyOn(api, 'submitResearch').mockResolvedValue({ session, job: {} as Job })

    render(<ResearchWorkbenchPage project={project} onBack={vi.fn()} onSourceCardsChanged={vi.fn()} />)
    await screen.findByText('尚无研究任务')
    expect(screen.getByText(/暂无资料。可在书架的「全局资料码头」/)).toBeVisible()
    fireEvent.change(screen.getByLabelText('研究问题'), { target: { value: '1992 年纸价如何？' } })
    fireEvent.change(screen.getByLabelText('或粘贴本地资料（最多 20 万字）'), { target: { value: '1992 年纸张每令约 18 元。' } })
    fireEvent.click(screen.getByRole('button', { name: '预览范围与费用' }))

    await screen.findByText('1 份来源，共 18 字')
    expect(inspect).toHaveBeenCalledWith(project.id, expect.objectContaining({
      question: '1992 年纸价如何？', mode: 'local', pasted_text: '1992 年纸张每令约 18 元。',
    }))
    fireEvent.click(screen.getByRole('button', { name: '创建可恢复研究任务' }))

    await waitFor(() => expect(submit).toHaveBeenCalledWith(project.id, expect.objectContaining({
      expected_source_set_sha256: preview.source_set_sha256,
      confirm_external_processing: true,
    })))
    expect((await screen.findAllByText('纸价研究')).length).toBe(2)
    expect(screen.getByText(/只有逐条批准的证据卡才进入 AI 上下文/)).toBeInTheDocument()
  })

  it('uses worldbuilding research defaults for a fantasy project', async () => {
    vi.spyOn(api, 'listSourceDocuments').mockResolvedValue([])
    vi.spyOn(api, 'listResearchSessions').mockResolvedValue([])
    const fantasyProject: Project = {
      ...project,
      genre: 'eastern_fantasy',
      rebirth_year: 728,
      rebirth_location: '九州·云泽',
    }

    render(<ResearchWorkbenchPage project={fantasyProject} onBack={vi.fn()} onSourceCardsChanged={vi.fn()} />)

    await screen.findByText('尚无研究任务')
    expect(screen.getByText(/暂无资料。可在书架的「全局资料码头」/)).toBeVisible()
    expect(screen.getByLabelText('资料类型')).toHaveValue('世界设定 / 神话资料')
    expect(screen.getByLabelText('研究问题')).toHaveAttribute(
      'placeholder',
      '例：云泽灵脉枯竭会怎样改变宗门资源与修炼代价？',
    )
    expect(screen.getByText('全局参考资料')).toBeInTheDocument()
  })

  it.each(['succeeded', 'failed', 'cancelled', 'interrupted'] as const)('refreshes %s terminal status and stops polling', async (state) => {
    const running = { ...session, state: 'running' as const, job_id: 'research-job' }
    const terminal = { ...running, state: state === 'succeeded' ? 'ready' as const : state === 'cancelled' ? 'cancelled' as const : 'failed' as const }
    vi.spyOn(api, 'listSourceDocuments').mockResolvedValue([])
    const history = vi.spyOn(api, 'listResearchSessions').mockResolvedValueOnce([running]).mockResolvedValue([terminal])
    const getSession = vi.spyOn(api, 'getResearchSession').mockResolvedValueOnce({ session: running, sources: [], findings: [] }).mockResolvedValue({ session: terminal, sources: [], findings: [] })
    const getJob = vi.spyOn(api, 'getJob').mockResolvedValue({ id: 'research-job', state, error_message: state === 'succeeded' ? null : '任务未完成' } as JobDetail)
    const onOpenTaskCenter = vi.fn()
    render(<ResearchWorkbenchPage project={project} onBack={vi.fn()} onSourceCardsChanged={vi.fn()} onOpenTaskCenter={onOpenTaskCenter} />)
    await screen.findByRole('button', { name: /纸价研究/ })
    vi.useFakeTimers()
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /纸价研究/ }))
    })
    await act(async () => { await vi.advanceTimersByTimeAsync(1000) })
    expect(getSession).toHaveBeenCalledTimes(2)
    expect(history).toHaveBeenCalledTimes(2)
    const calls = getJob.mock.calls.length
    await act(async () => { await vi.advanceTimersByTimeAsync(5000) })
    expect(getJob).toHaveBeenCalledTimes(calls)
    expect(within(screen.getByRole('button', { name: /纸价研究/ })).getByText(state === 'succeeded' ? /已完成/ : state === 'cancelled' ? /已取消/ : /未完成/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '任务中心' }))
    expect(onOpenTaskCenter).toHaveBeenCalledTimes(1)
  })

  it('pauses polling on network failure and resumes only after an explicit refresh', async () => {
    const running = { ...session, state: 'running' as const, job_id: 'research-job' }
    vi.spyOn(api, 'listSourceDocuments').mockResolvedValue([])
    vi.spyOn(api, 'listResearchSessions').mockResolvedValue([running])
    vi.spyOn(api, 'getResearchSession').mockResolvedValue({ session: running, sources: [], findings: [] })
    const getJob = vi.spyOn(api, 'getJob').mockRejectedValue(new Error('网络中断'))
    render(<ResearchWorkbenchPage project={project} onBack={vi.fn()} onSourceCardsChanged={vi.fn()} />)
    await screen.findByRole('button', { name: /纸价研究/ })
    vi.useFakeTimers()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /纸价研究/ })) })
    expect(screen.getByRole('alert')).toHaveTextContent('状态读取已暂停')
    expect(within(screen.getByRole('region', { name: '当前研究结果' })).getByText(/状态待刷新/)).toBeInTheDocument()
    await act(async () => { await vi.advanceTimersByTimeAsync(5000) })
    expect(getJob).toHaveBeenCalledTimes(1)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: '刷新研究状态' })) })
    expect(getJob).toHaveBeenCalledTimes(2)
  })

  it.each(['switch', 'unmount'] as const)('ignores a late terminal poll after %s', async (action) => {
    const running = { ...session, state: 'running' as const, job_id: 'research-job' }
    const other = { ...session, id: 'other-session', title: '另一份研究' }
    vi.spyOn(api, 'listSourceDocuments').mockResolvedValue([])
    vi.spyOn(api, 'listResearchSessions').mockResolvedValue([running, other])
    const getSession = vi.spyOn(api, 'getResearchSession').mockImplementation(async (id) => ({ session: id === running.id ? running : other, sources: [], findings: [] }))
    let finish!: (job: JobDetail) => void
    vi.spyOn(api, 'getJob').mockReturnValue(new Promise((resolve) => { finish = resolve }))
    const view = render(<ResearchWorkbenchPage project={project} onBack={vi.fn()} onSourceCardsChanged={vi.fn()} />)
    await screen.findByRole('button', { name: /纸价研究/ })
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /纸价研究/ })) })
    if (action === 'switch') {
      await act(async () => { fireEvent.click(screen.getByRole('button', { name: /另一份研究/ })) })
    } else view.unmount()
    await act(async () => { finish({ id: 'research-job', state: 'failed', error_message: '过期错误' } as JobDetail) })
    expect(getSession).toHaveBeenCalledTimes(action === 'switch' ? 2 : 1)
    expect(screen.queryByText('过期错误')).not.toBeInTheDocument()
    if (action === 'switch') expect(within(screen.getByRole('region', { name: '当前研究结果' })).getByRole('heading', { name: '另一份研究' })).toBeInTheDocument()
  })

  it('ignores an older session response after another session is opened', async () => {
    const other = { ...session, id: 'other-session', title: '另一份研究' }
    vi.spyOn(api, 'listSourceDocuments').mockResolvedValue([])
    vi.spyOn(api, 'listResearchSessions').mockResolvedValue([session, other])
    let finish!: (result: ResearchWorkspace) => void
    vi.spyOn(api, 'getResearchSession').mockReturnValueOnce(new Promise((resolve) => { finish = resolve })).mockResolvedValue({ session: other, sources: [], findings: [] })
    render(<ResearchWorkbenchPage project={project} onBack={vi.fn()} onSourceCardsChanged={vi.fn()} />)
    await screen.findByRole('button', { name: /纸价研究/ })
    fireEvent.click(screen.getByRole('button', { name: /纸价研究/ }))
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /另一份研究/ })) })
    await act(async () => { finish({ session, sources: [], findings: [] }) })
    expect(within(screen.getByRole('region', { name: '当前研究结果' })).getByRole('heading', { name: '另一份研究' })).toBeInTheDocument()
  })

  it('retains a known terminal state even if detail and history refresh fail', async () => {
    const running = { ...session, state: 'running' as const, job_id: 'research-job' }
    vi.spyOn(api, 'listSourceDocuments').mockResolvedValue([])
    vi.spyOn(api, 'listResearchSessions').mockResolvedValueOnce([running]).mockRejectedValue(new Error('档案暂不可读'))
    vi.spyOn(api, 'getResearchSession').mockResolvedValueOnce({ session: running, sources: [], findings: [] }).mockRejectedValue(new Error('详情暂不可读'))
    const getJob = vi.spyOn(api, 'getJob').mockResolvedValue({ id: 'research-job', state: 'cancelled' } as JobDetail)
    render(<ResearchWorkbenchPage project={project} onBack={vi.fn()} onSourceCardsChanged={vi.fn()} />)
    await screen.findByRole('button', { name: /纸价研究/ })
    vi.useFakeTimers()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /纸价研究/ })) })
    expect(within(screen.getByRole('region', { name: '当前研究结果' })).getByText(/已取消/)).toBeInTheDocument()
    await act(async () => { await vi.advanceTimersByTimeAsync(5000) })
    expect(getJob).toHaveBeenCalledTimes(1)
  })
})
