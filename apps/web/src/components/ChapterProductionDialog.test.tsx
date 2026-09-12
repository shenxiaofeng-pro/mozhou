import type {
  Chapter,
  ChapterDraftCandidate,
  ChapterOutlineCandidate,
  ChapterProductionOutboundPreview,
  ChapterProductionPreflightCheck,
  ChapterProductionSnapshot,
  Job,
  Project,
} from '@mozhou/contracts'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { api } from '../api'
import { ChapterProductionDialog } from './ChapterProductionDialog'

async function digest(value: string): Promise<string> {
  const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(value))
  return Array.from(new Uint8Array(bytes), (byte) => byte.toString(16).padStart(2, '0')).join('')
}

const project: Project = {
  id: 'project-1',
  title: '南平旧事',
  genre: 'urban_rebirth',
  rebirth_year: 1998,
  rebirth_location: '福建南平',
  chapter_target_words: 3000,
  safety_buffer_chapters: 3,
  created_at: '2026-09-12T00:00:00Z',
  updated_at: '2026-09-12T00:00:00Z',
}

const chapter: Chapter = {
  id: 'chapter-1',
  project_id: project.id,
  volume_number: 1,
  chapter_number: 1,
  title: '第一章 提前的名单',
  content: '父亲把停产通知放在桌上。',
  reader_promise: '主角第一次改变家庭命运。',
  opening_hook: '停产名单比记忆中提前贴出。',
  state_change: '主角拿到仓库钥匙。',
  emotional_payoff: '父亲第一次选择相信主角。',
  ending_cliffhanger: '厂长拿出一张旧照片。',
  status: 'drafted',
  revision: 3,
  updated_at: '2026-09-12T00:00:00Z',
}

const outlineContent = {
  title: chapter.title,
  reader_promise: chapter.reader_promise,
  opening_hook: chapter.opening_hook,
  state_change: chapter.state_change,
  emotional_payoff: chapter.emotional_payoff,
  ending_cliffhanger: chapter.ending_cliffhanger,
  scene_beats: ['通知提前贴出', '主角夺回钥匙'],
}

function outline(): ChapterOutlineCandidate {
  return {
    id: 'outline-1',
    production_id: 'production-1',
    ordinal: 1,
    label: 'AI 章纲',
    state: 'available',
    current_version: {
      id: 'outline-version-1',
      candidate_id: 'outline-1',
      revision: 0,
      content: outlineContent,
      content_sha256: 'a'.repeat(64),
      operation: 'model_draft',
      parent_version_id: null,
      trace: null,
      source_job_id: 'outline-job',
      created_at: '2026-09-12T00:00:00Z',
    },
    created_at: '2026-09-12T00:00:00Z',
    updated_at: '2026-09-12T00:00:00Z',
  }
}

function candidate(content = '父亲没有接话。沈砚拿起钥匙，径直走向仓库。'): ChapterDraftCandidate {
  return {
    id: 'candidate-1',
    production_id: 'production-1',
    label: '正面交锋版',
    state: 'available',
    source_outline_candidate_id: 'outline-1',
    source_outline_version_id: 'outline-version-1',
    source_outline_revision: 0,
    source_outline_content_sha256: 'a'.repeat(64),
    current_version: {
      id: 'candidate-version-1',
      candidate_id: 'candidate-1',
      revision: 0,
      content,
      content_sha256: 'b'.repeat(64),
      operation: 'model_draft',
      parent_version_id: null,
      restored_from_version_id: null,
      trace: null,
      source_job_id: 'draft-job',
      instruction: '',
      created_at: '2026-09-12T00:00:00Z',
    },
    locks: [],
    created_at: '2026-09-12T00:00:00Z',
    updated_at: '2026-09-12T00:00:00Z',
  }
}

function snapshot(options: {
  outlines?: ChapterOutlineCandidate[]
  candidates?: ChapterDraftCandidate[]
  checks?: ChapterProductionPreflightCheck[]
  baseRevision?: number
} = {}): ChapterProductionSnapshot {
  const outlines = options.outlines ?? []
  return {
    production: {
      id: 'production-1',
      project_id: project.id,
      chapter_id: chapter.id,
      base_chapter_revision: options.baseRevision ?? chapter.revision,
      base_chapter_content_sha256: 'c'.repeat(64),
      state: (options.candidates?.length ?? 0) > 0 ? 'candidate_ready' : outlines.length > 0 ? 'outline_ready' : 'created',
      revision: 0,
      current_outline_candidate_id: outlines.at(-1)?.id ?? null,
      created_at: '2026-09-12T00:00:00Z',
      updated_at: '2026-09-12T00:00:00Z',
    },
    outlines,
    candidates: options.candidates ?? [],
    preflight_checks: options.checks ?? [],
    reviews: [],
    outcomes: [],
  }
}

const preview: ChapterProductionOutboundPreview = {
  purpose: 'brief',
  profile_id: null,
  profile_name: '当前会话线路',
  provider: 'openai',
  model: 'gpt-5.6',
  data_types: ['章节计划', '正式资料'],
  content_scope: '本章纲要与经编译的创作上下文',
  character_count: 1800,
  estimated_input_tokens: 1200,
  estimated_output_tokens: 800,
  estimated_cost_microusd: 12_000,
  context_packet_id: 'packet-1',
  context_packet_sha256: 'd'.repeat(64),
  context_dependency_fingerprint_sha256: 'e'.repeat(64),
  context_compiler_version: 'creative-context-v2',
}

function job(overrides: Partial<Job> = {}): Job {
  return {
    id: 'outline-job',
    project_id: project.id,
    chapter_id: chapter.id,
    parent_job_id: null,
    kind: 'chapter_brief',
    workflow: 'chapter_production_outline',
    state: 'queued',
    idempotency_key: 'outline-job-key',
    progress_current: 0,
    progress_total: 1,
    current_step: '等待生成章纲',
    estimated_calls: 1,
    completed_calls: 0,
    provider: 'openai',
    provider_profile_id: null,
    model: 'gpt-5.6',
    lease_owner: null,
    lease_expires_at: null,
    heartbeat_at: null,
    error_code: null,
    error_message: null,
    created_at: '2026-09-12T00:00:00Z',
    updated_at: '2026-09-12T00:00:00Z',
    started_at: null,
    completed_at: null,
    ...overrides,
  }
}

function mockRestore(restored: ChapterProductionSnapshot, jobs: Job[] = []) {
  vi.spyOn(api, 'getCurrentChapterProduction').mockResolvedValue(restored)
  vi.spyOn(api, 'listJobs').mockResolvedValue(jobs)
  vi.spyOn(api, 'getChapterProductionRecoverableJob').mockResolvedValue(jobs[0] ?? null)
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('ChapterProductionDialog', () => {
  it('keeps outline fields read-only until an AI candidate can save author changes', async () => {
    mockRestore(snapshot())
    const previewOutline = vi.spyOn(api, 'previewChapterProductionOutline').mockResolvedValue(preview)
    render(<ChapterProductionDialog project={project} chapter={chapter} onClose={vi.fn()}
      onChapterChanged={vi.fn()} onOpenTaskCenter={vi.fn()} />)
    const hook = await screen.findByRole('textbox', { name: '开篇钩子' })
    await userEvent.type(hook, '不能静默丢失的章纲修改')
    expect(hook).toHaveValue(chapter.opening_hook)
    expect(hook).toHaveAttribute('readonly')
    expect(screen.getByText('先生成 AI 章纲候选，再在这里调整并保存。补充要求请填写上方“本章创作意图”。')).toBeVisible()
    await userEvent.type(screen.getByRole('textbox', { name: '本章创作意图（可选）' }), '让开场更紧张')
    await userEvent.click(screen.getByRole('button', { name: '生成本章候选' }))
    expect(previewOutline).toHaveBeenCalledWith('production-1', expect.objectContaining({ author_intent: '让开场更紧张' }))
  })

  it('lets an old production close, reopen and enter the task center without treating conflict as a request', async () => {
    mockRestore(snapshot({ baseRevision: 2 }), [job({ state: 'failed' })])
    const onClose = vi.fn()
    const onOpenTaskCenter = vi.fn()
    const props = { project, chapter, onClose, onOpenTaskCenter, onChapterChanged: vi.fn() }
    const first = render(<ChapterProductionDialog {...props} />)
    expect(await screen.findByRole('button', { name: '刷新正文并重新检查' })).toBeVisible()
    expect(screen.getByRole('button', { name: '生成本章候选' })).toBeDisabled()
    expect(screen.queryByText('正在生成候选…')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: '关闭单章生产工作台' }))
    expect(onClose).toHaveBeenCalledOnce()
    first.unmount()
    render(<ChapterProductionDialog {...props} />)
    await userEvent.click(await screen.findByRole('button', { name: '在任务中心查看' }))
    expect(onOpenTaskCenter).toHaveBeenCalledOnce()
  })

  it('keeps code-point selections exact across emoji editing, locking, rewrite and partial adoption', async () => {
    const original = candidate('甲😀乙丙丁')
    const edited = { ...original, current_version: {
      ...original.current_version, id: 'edited-version', revision: 1,
      content: '甲😀改丙丁', content_sha256: 'f'.repeat(64),
    } }
    let server = edited
    const official = { ...chapter, content: '首𠮷乙尾' }
    mockRestore(snapshot({ candidates: [original] }))
    const edit = vi.spyOn(api, 'editChapterProductionCandidate').mockResolvedValue(edited)
    vi.spyOn(api, 'getChapterProduction').mockImplementation(async () => snapshot({ candidates: [server] }))
    const lock = {
      id: 'lock-1', candidate_id: edited.id, start_char: 3, end_char: 4,
      locked_text: '丙', locked_text_sha256: await digest('丙'),
      created_from_version_id: edited.current_version.id, created_at: project.created_at,
    }
    const lockRequest = vi.spyOn(api, 'lockChapterProductionSelection').mockImplementation(async () => {
      server = { ...edited, locks: [lock] }
      return lock
    })
    vi.spyOn(api, 'unlockChapterProductionSelection').mockImplementation(async () => { server = edited })
    const rewrite = vi.spyOn(api, 'previewChapterProductionRewrite').mockResolvedValue({ ...preview, purpose: 'draft' })
    const adopt = vi.spyOn(api, 'adoptChapterProductionCandidate').mockResolvedValue({
      id: 'outcome', production_id: 'production-1', candidate_id: edited.id,
      candidate_version_id: edited.current_version.id, candidate_revision: 1,
      candidate_content_sha256: edited.current_version.content_sha256,
      decision: 'adopted', adoption_mode: 'partial', base_chapter_revision: 3,
      base_chapter_content_sha256: 'c'.repeat(64), final_chapter_revision: 4,
      final_chapter_content_sha256: '9'.repeat(64), final_chapter_status: 'drafted',
      chapter_version_id: 'chapter-version-4', source_outline_candidate_id: 'outline-1',
      source_outline_version_id: 'outline-version-1', source_outline_revision: 0,
      source_outline_content_sha256: 'a'.repeat(64), adoption_detail: { mode: 'partial' },
      idempotency_key: 'unicode-decision', reason: '', created_at: project.created_at,
    })
    const nextChapter = { ...official, content: '首𠮷改尾', revision: 4 }
    vi.spyOn(api, 'getChapter').mockResolvedValue(nextChapter)
    const onChapterChanged = vi.fn()
    render(<ChapterProductionDialog project={project} chapter={official} onClose={vi.fn()}
      onChapterChanged={onChapterChanged} onOpenTaskCenter={vi.fn()} />)
    const editor = await screen.findByRole('textbox', { name: '编辑正面交锋版候选副本' }) as HTMLTextAreaElement
    fireEvent.change(editor, { target: { value: edited.current_version.content } })
    await userEvent.click(screen.getByRole('button', { name: '保存候选修改' }))
    expect(edit).toHaveBeenCalledWith('production-1', original.id, expect.objectContaining({
      selection: { start_char: 2, end_char: 3, selected_text_sha256: await digest('乙') },
      replacement: '改',
    }))
    editor.focus(); editor.setSelectionRange(4, 5); fireEvent.select(editor)
    await userEvent.click(screen.getByRole('button', { name: '锁定当前选区' }))
    expect(lockRequest).toHaveBeenCalledWith('production-1', original.id, expect.objectContaining({
      selection: { start_char: 3, end_char: 4, selected_text_sha256: await digest('丙') },
    }))
    await userEvent.click(screen.getByRole('button', { name: '解除锁定' }))
    editor.focus(); editor.setSelectionRange(3, 4); fireEvent.select(editor)
    await userEvent.type(screen.getByRole('textbox', { name: '选区局部指令' }), '增强动作')
    await userEvent.click(screen.getByRole('button', { name: '生成选区替换候选' }))
    expect(rewrite).toHaveBeenCalledWith('production-1', original.id, expect.objectContaining({
      selection: { start_char: 2, end_char: 3, selected_text_sha256: await digest('改') },
    }))
    await userEvent.click(screen.getByRole('button', { name: '返回修改' }))
    const manuscript = screen.getByRole('textbox', { name: '当前正式正文' }) as HTMLTextAreaElement
    manuscript.focus(); manuscript.setSelectionRange(3, 4); fireEvent.select(manuscript)
    editor.focus(); editor.setSelectionRange(3, 4); fireEvent.select(editor)
    await userEvent.click(screen.getByRole('button', { name: '局部采用到正文选区' }))
    expect(adopt).toHaveBeenCalledWith('production-1', original.id, expect.objectContaining({
      mode: 'partial', adopt_bound_outline: false,
      candidate_selection: { start_char: 2, end_char: 3, selected_text_sha256: await digest('改') },
      chapter_selection: { start_char: 2, end_char: 3, selected_text_sha256: await digest('乙') },
    }))
    expect(onChapterChanged).toHaveBeenCalledWith(nextChapter)
  })

  it('sends only ordered Unicode fragments with version guards and exact selection hashes', async () => {
    const first = candidate('甲😀乙丙丁')
    const second = candidate('前𠮷后续')
    second.id = 'candidate-2'
    second.label = '第二候选'
    second.current_version = { ...second.current_version, id: 'second-version', candidate_id: second.id }
    mockRestore(snapshot({ candidates: [first, second] }))
    const merged = candidate('𠮷后\n\n乙丙')
    merged.id = 'merged'
    const merge = vi.spyOn(api, 'mergeChapterProductionCandidates').mockResolvedValue(merged)
    render(<ChapterProductionDialog project={project} chapter={chapter} onClose={vi.fn()}
      onChapterChanged={vi.fn()} onOpenTaskCenter={vi.fn()} />)
    const editor = await screen.findByRole('textbox', { name: '编辑正面交锋版候选副本' }) as HTMLTextAreaElement
    expect(screen.getByRole('button', { name: '把当前选区加入拼接' })).toBeDisabled()
    editor.focus(); editor.setSelectionRange(3, 5); fireEvent.select(editor)
    await userEvent.click(screen.getByRole('button', { name: '把当前选区加入拼接' }))
    await userEvent.click(within(screen.getByRole('article', { name: '第二候选候选' })).getByRole('button', { name: '对照这份候选' }))
    const secondEditor = screen.getByRole('textbox', { name: '编辑第二候选候选副本' }) as HTMLTextAreaElement
    secondEditor.focus(); secondEditor.setSelectionRange(1, 4); fireEvent.select(secondEditor)
    await userEvent.click(screen.getByRole('button', { name: '把当前选区加入拼接' }))
    await userEvent.click(screen.getByRole('button', { name: '上移第二候选片段' }))
    expect(screen.getByRole('textbox', { name: '片段拼接结果预览' })).toHaveValue('𠮷后\n\n乙丙')
    await userEvent.click(screen.getByRole('button', { name: '生成片段拼接候选' }))
    expect(merge).toHaveBeenCalledWith('production-1', {
      sources: [
        { candidate_id: second.id, candidate_version_id: 'second-version', candidate_revision: 0,
          candidate_content_sha256: second.current_version.content_sha256, start_char: 1, end_char: 3,
          selected_text_sha256: await digest('𠮷后') },
        { candidate_id: first.id, candidate_version_id: first.current_version.id, candidate_revision: 0,
          candidate_content_sha256: first.current_version.content_sha256, start_char: 2, end_char: 4,
          selected_text_sha256: await digest('乙丙') },
      ],
      label: '作者片段拼接候选', separator: '\n\n',
    })
    expect(screen.getByRole('textbox', { name: '当前正式正文' })).toHaveValue(chapter.content)
  })

  it('previews the immutable bound outline and only opts in after the author confirms', async () => {
    const sourceOutline = outline()
    sourceOutline.current_version.content = { ...outlineContent, opening_hook: '正文真正绑定的旧钩子' }
    const changedOutline = outline()
    changedOutline.current_version = {
      ...changedOutline.current_version, id: 'outline-version-2', revision: 1,
      content: { ...outlineContent, opening_hook: '后来改写的新钩子' },
    }
    mockRestore(snapshot({ outlines: [changedOutline], candidates: [candidate()] }))
    const fetchBound = vi.spyOn(api, 'getChapterCandidateBoundOutline').mockResolvedValue(sourceOutline.current_version)
    const adopt = vi.spyOn(api, 'adoptChapterProductionCandidate').mockRejectedValue(new Error('模拟写入失败，保留候选'))
    render(<ChapterProductionDialog project={project} chapter={{ ...chapter, opening_hook: '' }} onClose={vi.fn()}
      onChapterChanged={vi.fn()} onOpenTaskCenter={vi.fn()} />)
    await userEvent.click(await screen.findByRole('button', { name: '查看这份正文绑定的章纲' }))
    expect(fetchBound).toHaveBeenCalledWith('production-1', 'candidate-1')
    const confirmation = screen.getByRole('region', { name: '绑定章纲采用预览' })
    expect(within(confirmation).getByText('正文真正绑定的旧钩子', { selector: 'dd' })).toBeVisible()
    expect(within(confirmation).queryByText('后来改写的新钩子')).not.toBeInTheDocument()
    expect(within(confirmation).getByText(chapter.state_change)).toBeVisible()
    const checkbox = within(confirmation).getByRole('checkbox', { name: /同时用绑定章纲补全/ })
    expect(checkbox).not.toBeChecked()
    await userEvent.click(checkbox)
    await userEvent.click(screen.getByRole('button', { name: '确认采用这份候选' }))
    expect(adopt).toHaveBeenCalledWith('production-1', 'candidate-1', expect.objectContaining({
      mode: 'whole', adopt_bound_outline: true, expected_chapter_revision: chapter.revision,
    }))
    expect(await screen.findByText('模拟写入失败，保留候选')).toBeVisible()
  })

  it('allows explicit author shortening of a bound outline empty field without another generation', async () => {
    const sourceOutline = outline()
    sourceOutline.current_version.content = { ...outlineContent, opening_hook: '悬'.repeat(301) }
    mockRestore(snapshot({ outlines: [sourceOutline], candidates: [candidate()] }))
    vi.spyOn(api, 'getChapterCandidateBoundOutline').mockResolvedValue(sourceOutline.current_version)
    const adopt = vi.spyOn(api, 'adoptChapterProductionCandidate').mockRejectedValue(new Error('暂时无法采用'))
    const generate = vi.spyOn(api, 'startChapterProductionOutlineJob')
    render(<ChapterProductionDialog project={project} chapter={{ ...chapter, opening_hook: '' }}
      onClose={vi.fn()} onChapterChanged={vi.fn()} onOpenTaskCenter={vi.fn()} />)
    await userEvent.click(await screen.findByRole('button', { name: '查看这份正文绑定的章纲' }))
    const field = screen.getByRole('textbox', { name: '作者补全开篇钩子' })
    expect(field).toHaveValue('悬'.repeat(301))
    expect(screen.queryByRole('textbox', { name: '作者补全状态变化' })).not.toBeInTheDocument()
    const optIn = screen.getByRole('checkbox', { name: '整章采用时，同时用绑定章纲补全正式章纲空项' })
    expect(optIn).not.toBeChecked()
    expect(optIn).toBeDisabled()
    await userEvent.clear(field)
    await userEvent.type(field, '作者确认：名单提前公布。')
    expect(optIn).not.toBeChecked()
    await userEvent.click(screen.getByRole('button', { name: '查看这份正文绑定的章纲' }))
    expect(field).toHaveValue('作者确认：名单提前公布。')
    await userEvent.click(optIn)
    await userEvent.clear(field)
    expect(screen.getByRole('button', { name: '确认采用这份候选' })).toBeDisabled()
    await userEvent.type(field, '作者确认：名单提前公布。')
    await userEvent.click(screen.getByRole('button', { name: '确认采用这份候选' }))
    expect(adopt).toHaveBeenCalledWith('production-1', 'candidate-1', expect.objectContaining({
      mode: 'whole', adopt_bound_outline: true,
      author_bound_outline_fill: { opening_hook: '作者确认：名单提前公布。' },
      expected_chapter_revision: chapter.revision,
    }))
    expect(generate).not.toHaveBeenCalled()
    expect(field).toHaveValue('作者确认：名单提前公布。')
  })

  it.each(['empty', 'outline', 'candidate'])('restarts a stale %s production on the current manuscript', async (stage) => {
    const restored = snapshot({
      baseRevision: 2,
      outlines: stage === 'empty' ? [] : [outline()],
      candidates: stage === 'candidate' ? [candidate()] : [],
    })
    mockRestore(restored)
    vi.spyOn(api, 'getChapter').mockResolvedValue(chapter)
    const next = snapshot({ outlines: restored.outlines })
    next.production.id = 'production-2'
    const restart = vi.spyOn(api, 'restartChapterProduction').mockResolvedValue(next)
    const onChapterChanged = vi.fn()
    render(<ChapterProductionDialog project={project} chapter={chapter} onClose={vi.fn()}
      onChapterChanged={onChapterChanged} onOpenTaskCenter={vi.fn()} />)
    await userEvent.click(await screen.findByRole('button', { name: '刷新正文并重新检查' }))
    expect(restart).toHaveBeenCalledWith('production-1', expect.objectContaining({
      expected_production_revision: 0, expected_chapter_revision: 3,
    }))
    expect(onChapterChanged).toHaveBeenCalledWith(chapter)
    expect(await screen.findByText('已按最新正文开启新一轮；旧轮次和候选仍保留，作者编辑可从下方恢复。')).toBeVisible()
    expect(screen.getByRole('button', { name: '生成本章候选' })).toBeEnabled()
  })

  it.each(['failed', 'running'] as const)('does not restore the old %s job after restarting and reopening', async (state) => {
    const oldJob = job({ state, current_step: '旧轮次的任务记录' })
    mockRestore(snapshot({ baseRevision: 2 }), [oldJob])
    vi.spyOn(api, 'getJob').mockResolvedValue({ ...oldJob, chunks: [], attempts: [], artifacts: [], events: [] })
    const next = snapshot()
    next.production.id = 'production-2'
    vi.mocked(api.getChapterProductionRecoverableJob).mockImplementation(async (id) => id === 'production-1' ? oldJob : null)
    vi.spyOn(api, 'getChapter').mockResolvedValue(chapter)
    vi.spyOn(api, 'restartChapterProduction').mockResolvedValue(next)
    const props = { project, chapter, onClose: vi.fn(), onChapterChanged: vi.fn(), onOpenTaskCenter: vi.fn() }
    const view = render(<ChapterProductionDialog {...props} />)
    expect(await screen.findByText('旧轮次的任务记录')).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: '刷新正文并重新检查' }))
    await screen.findByText('已按最新正文开启新一轮；旧轮次和候选仍保留，作者编辑可从下方恢复。')
    vi.mocked(api.getCurrentChapterProduction).mockResolvedValue(next)
    view.rerender(<ChapterProductionDialog {...props} chapter={{ ...chapter }} />)
    await waitFor(() => expect(api.getChapterProductionRecoverableJob).toHaveBeenCalledWith('production-2'))
    expect(screen.queryByText('旧轮次的任务记录')).not.toBeInTheDocument()
    view.unmount()
    render(<ChapterProductionDialog {...props} />)
    expect(await screen.findByRole('button', { name: '生成本章候选' })).toBeEnabled()
    expect(screen.queryByText('旧轮次的任务记录')).not.toBeInTheDocument()
    expect(api.listJobs).not.toHaveBeenCalled()
  })

  it('protects unsaved candidate edits on close, Escape, history navigation and unload', async () => {
    mockRestore(snapshot({ candidates: [candidate()] }))
    const onClose = vi.fn()
    let guard: (() => Promise<boolean>) | null = null
    render(<ChapterProductionDialog project={project} chapter={chapter} onClose={onClose}
      onChapterChanged={vi.fn()} onOpenTaskCenter={vi.fn()}
      onNavigationGuardChanged={(next) => { guard = next }} />)
    const editor = await screen.findByRole('textbox', { name: '编辑正面交锋版候选副本' })
    fireEvent.change(editor, { target: { value: '作者必须保留的改稿' } })
    await userEvent.click(screen.getByRole('button', { name: '关闭单章生产工作台' }))
    expect(onClose).not.toHaveBeenCalled()
    expect(await screen.findByRole('button', { name: '继续编辑' })).toHaveFocus()
    await userEvent.tab()
    expect(screen.getByRole('button', { name: '丢弃并离开' })).toHaveFocus()
    await userEvent.tab()
    expect(screen.getByRole('button', { name: '继续编辑' })).toHaveFocus()
    await userEvent.keyboard('{Escape}')
    expect(onClose).not.toHaveBeenCalled()
    expect(editor).toHaveValue('作者必须保留的改稿')
    let historyDecision!: Promise<boolean>
    await act(async () => { historyDecision = guard!() })
    await userEvent.click(await screen.findByRole('button', { name: '继续编辑' }))
    expect(await historyDecision).toBe(false)
    const unload = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(unload)
    expect(unload.defaultPrevented).toBe(true)
    await userEvent.click(screen.getByRole('button', { name: '关闭单章生产工作台' }))
    await userEvent.click(await screen.findByRole('button', { name: '丢弃并离开' }))
    expect(onClose).toHaveBeenCalledOnce()
  })

  it('restores server state, traps keyboard focus, makes the background inert and returns on Escape', async () => {
    mockRestore(snapshot())
    const onClose = vi.fn()
    const user = userEvent.setup()
    render(
      <>
        <button type="button">background action</button>
        <ChapterProductionDialog project={project} chapter={chapter} onClose={onClose} onChapterChanged={vi.fn()} onOpenTaskCenter={vi.fn()} />
      </>,
    )

    const dialog = await screen.findByRole('dialog', { name: '本章候选生产台' })
    const background = screen.getByText('background action', { selector: 'button' })
    expect(background).toHaveAttribute('aria-hidden', 'true')
    expect((background as HTMLElement).inert).toBe(true)
    const close = within(dialog).getByRole('button', { name: '关闭单章生产工作台' })
    await waitFor(() => expect(close).toHaveFocus())

    await user.keyboard('{Shift>}{Tab}{/Shift}')
    expect(dialog).toContainElement(document.activeElement as HTMLElement)
    expect(document.activeElement).not.toBe(background)
    await user.keyboard('{Escape}')
    expect(onClose).toHaveBeenCalledOnce()
  })

  it('shows an immutable outbound preview and does not queue work before explicit confirmation', async () => {
    const restored = snapshot()
    mockRestore(restored)
    const previewOutline = vi.spyOn(api, 'previewChapterProductionOutline').mockResolvedValue(preview)
    const start = vi.spyOn(api, 'startChapterProductionOutlineJob').mockResolvedValue(job({ state: 'failed' }))
    vi.spyOn(api, 'getAiStatus').mockResolvedValue({
      configured: true,
      provider: 'openai',
      model: 'gpt-5.6',
      key_source: 'session',
      profile_id: null,
      profile_name: null,
    })
    const user = userEvent.setup()
    render(<ChapterProductionDialog project={project} chapter={chapter} onClose={vi.fn()} onChapterChanged={vi.fn()} onOpenTaskCenter={vi.fn()} />)

    await user.click(await screen.findByRole('button', { name: '生成本章候选' }))
    expect(previewOutline).toHaveBeenCalledWith('production-1', {
      author_intent: '',
      token_budget: 8000,
      label: 'AI 章纲',
    })
    expect(start).not.toHaveBeenCalled()
    expect(await screen.findByRole('heading', { name: '发送前确认' })).toHaveFocus()
    expect(screen.getByText('章节计划')).toBeVisible()

    await user.click(screen.getByRole('button', { name: '确认外发与费用，开始任务' }))
    expect(start).toHaveBeenCalledWith('production-1', expect.objectContaining({
      context_packet_id: preview.context_packet_id,
      context_packet_sha256: preview.context_packet_sha256,
      confirm_external_processing: true,
      confirm_unknown_cost: false,
      max_estimated_cost_microusd: preview.estimated_cost_microusd,
    }))
  })

  it('repeats server preflight and never previews the draft when the current outline is blocked', async () => {
    const currentOutline = outline()
    mockRestore(snapshot({ outlines: [currentOutline] }))
    const blocked: ChapterProductionPreflightCheck = {
      id: 'check-1',
      production_id: 'production-1',
      outline_candidate_id: currentOutline.id,
      outline_version_id: currentOutline.current_version.id,
      outline_revision: currentOutline.current_version.revision,
      outline_content_sha256: currentOutline.current_version.content_sha256,
      reader_promise: true,
      opening_hook: true,
      state_change: true,
      emotional_payoff: false,
      ending_cliffhanger: true,
      missing_fields: ['emotional_payoff'],
      passed: false,
      created_at: '2026-09-12T00:00:00Z',
    }
    vi.spyOn(api, 'checkChapterProductionPreflight').mockResolvedValue(blocked)
    const draftPreview = vi.spyOn(api, 'previewChapterProductionDraft')
    const user = userEvent.setup()
    render(<ChapterProductionDialog project={project} chapter={chapter} onClose={vi.fn()} onChapterChanged={vi.fn()} onOpenTaskCenter={vi.fn()} />)

    await user.click(await screen.findByRole('button', { name: '生成本章候选' }))
    expect(api.checkChapterProductionPreflight).toHaveBeenCalledOnce()
    expect(draftPreview).not.toHaveBeenCalled()
    expect(await screen.findByText(/写前检查未通过/)).toBeVisible()
  })

  it('materializes a recovered completed job through its result route before refreshing candidates', async () => {
    const running = job({
      id: 'draft-job',
      kind: 'chapter_draft',
      workflow: 'chapter_production_draft',
      state: 'running',
      current_step: '生成正文候选',
    })
    const resultCandidate = candidate()
    const finished = job({ ...running, state: 'succeeded', progress_current: 1, completed_calls: 1 })
    mockRestore(snapshot({ outlines: [outline()] }), [running])
    vi.spyOn(api, 'getJob').mockResolvedValue({
      ...finished,
      chunks: [],
      attempts: [],
      artifacts: [],
      events: [],
    })
    const getResult = vi.spyOn(api, 'getChapterProductionDraftJobResult').mockResolvedValue(resultCandidate)
    vi.spyOn(api, 'getChapterProduction').mockResolvedValue(snapshot({ outlines: [outline()], candidates: [resultCandidate] }))
    render(<ChapterProductionDialog project={project} chapter={chapter} onClose={vi.fn()} onChapterChanged={vi.fn()} onOpenTaskCenter={vi.fn()} />)

    expect(await screen.findByText('任务已完成，结果已进入候选区。')).toBeVisible()
    expect(getResult).toHaveBeenCalledWith('production-1', 'draft-job')
    expect(await screen.findByRole('heading', { name: '1 份正文候选待审校' })).toBeVisible()
  })

  it('persists a minimal author edit and adopts only through guarded candidate APIs', async () => {
    const original = candidate()
    const editedText = `${original.current_version.content}门外传来脚步声。`
    const edited: ChapterDraftCandidate = {
      ...original,
      current_version: {
        ...original.current_version,
        id: 'candidate-version-2',
        revision: 1,
        content: editedText,
        content_sha256: 'f'.repeat(64),
        operation: 'author_edit',
        parent_version_id: original.current_version.id,
        source_job_id: null,
      },
    }
    const restored = snapshot({ outlines: [outline()], candidates: [original] })
    mockRestore(restored)
    const edit = vi.spyOn(api, 'editChapterProductionCandidate').mockResolvedValue(edited)
    vi.spyOn(api, 'adoptChapterProductionCandidate').mockResolvedValue({
      id: 'outcome-1',
      production_id: 'production-1',
      candidate_id: edited.id,
      candidate_version_id: edited.current_version.id,
      candidate_revision: 1,
      candidate_content_sha256: edited.current_version.content_sha256,
      decision: 'adopted',
      adoption_mode: 'whole',
      base_chapter_revision: chapter.revision,
      base_chapter_content_sha256: 'c'.repeat(64),
      final_chapter_revision: 4,
      final_chapter_content_sha256: '9'.repeat(64),
      final_chapter_status: 'drafted',
      chapter_version_id: 'chapter-version-4',
      source_outline_candidate_id: 'outline-1',
      source_outline_version_id: 'outline-version-1',
      source_outline_revision: 0,
      source_outline_content_sha256: 'a'.repeat(64),
      adoption_detail: { mode: 'whole' },
      idempotency_key: 'decision-key',
      reason: '',
      created_at: '2026-09-12T00:00:00Z',
    })
    const updatedChapter = { ...chapter, content: editedText, revision: 4 }
    vi.spyOn(api, 'getChapter').mockResolvedValue(updatedChapter)
    vi.spyOn(api, 'getChapterProduction').mockResolvedValue(snapshot({ outlines: [outline()], candidates: [edited] }))
    const onChapterChanged = vi.fn()
    const user = userEvent.setup()
    render(<ChapterProductionDialog project={project} chapter={chapter} onClose={vi.fn()} onChapterChanged={onChapterChanged} onOpenTaskCenter={vi.fn()} />)

    const editor = await screen.findByRole('textbox', { name: '编辑正面交锋版候选副本' })
    fireEvent.change(editor, { target: { value: editedText } })
    await user.click(screen.getByRole('button', { name: '保存候选修改' }))
    expect(edit).toHaveBeenCalledWith('production-1', 'candidate-1', expect.objectContaining({
      expected_candidate_revision: 0,
      selection: expect.objectContaining({
        start_char: original.current_version.content.length,
        end_char: original.current_version.content.length,
      }),
      replacement: '门外传来脚步声。',
    }))

    await user.click(screen.getByRole('button', { name: '确认采用这份候选' }))
    expect(api.adoptChapterProductionCandidate).toHaveBeenCalledWith(
      'production-1',
      'candidate-1',
      expect.objectContaining({ expected_candidate_revision: 1, expected_chapter_revision: chapter.revision, mode: 'whole' }),
    )
    expect(onChapterChanged).toHaveBeenCalledWith(updatedChapter)
  })
})
