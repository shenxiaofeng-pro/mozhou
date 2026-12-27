import type { ChapterSummary, ComicEpisodeOutlineDraft, ComicWorkspace, Project } from '@mozhou/contracts'
import { act, cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { checkModelSetup, mockConnected, mockDisconnected } from '../modelTestHelpers'
import { api } from '../api'
import { ComicDramaWorkbenchPage } from './ComicDramaWorkbenchPage'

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

const chapter: ChapterSummary = {
  id: '19c7daae-21f2-42f6-9520-daec63e4a726',
  project_id: project.id,
  volume_id: null,
  volume_number: 1,
  chapter_number: 1,
  sort_key: 1024,
  title: '第一章 停产通知',
  reader_promise: '',
  opening_hook: '',
  state_change: '',
  emotional_payoff: '',
  ending_cliffhanger: '',
  status: 'drafted',
  revision: 1,
  updated_at: '2026-08-11T00:00:00Z',
  has_content: true,
  content_characters: 1200,
}

const comicWorkspace: ComicWorkspace = {
  project: {
    id: '3b49d2c4-17b1-4774-8457-31674e9d9de1',
    project_id: project.id,
    title: '旧厂新生·第一季',
    source_chapter_ids: [chapter.id],
    source_snapshot_sha256: 'a'.repeat(64),
    episode_target_count: 8,
    episode_duration_seconds: 90,
    aspect_ratio: '9:16',
    art_style: '写实国漫',
    adaptation_mode: 'balanced',
    narration_preference: '少量旁白',
    author_requirements: '',
    state: 'draft',
    season_revision: 0,
    created_at: '2026-08-11T00:00:00Z',
    updated_at: '2026-08-11T00:00:00Z',
  },
  episodes: [],
  versions: [],
  scenes: [],
}

function rejectedWorkspace(): ComicWorkspace {
  const outline: ComicEpisodeOutlineDraft = {
    episode_number: 1, title: '停产通知', source_chapter_ids: [chapter.id],
    opening_hook: '停产通知贴出', episode_goal: '救下工厂', core_conflict: '管理层阻挠',
    reversal: '客户来访', emotional_payoff: '父亲相信主角', ending_cliffhanger: '合同被偷',
    cast: ['沈砚'], locations: ['旧厂'], key_props: ['通知'], next_episode_promise: '寻找合同',
  }
  return {
    ...comicWorkspace,
    episodes: [{
      id: 'episode-1', comic_project_id: comicWorkspace.project.id, episode_number: 1,
      title: outline.title, source_chapter_ids: [chapter.id], outline_state: 'rejected',
      script_state: 'empty', outline_revision: 1, script_revision: 0,
      created_at: project.created_at, updated_at: project.updated_at,
    }],
    versions: [{
      id: 'outline-1', comic_project_id: comicWorkspace.project.id, episode_id: 'episode-1',
      target_id: 'episode-1', target_kind: 'episode_outline', version_number: 1,
      state: 'rejected', content: outline, content_sha256: 'b'.repeat(64),
      source_snapshot_sha256: 'a'.repeat(64), job_id: null,
      created_at: project.created_at, reviewed_at: project.updated_at,
    }, {
      id: 'season-1', comic_project_id: comicWorkspace.project.id, episode_id: null,
      target_id: comicWorkspace.project.id, target_kind: 'season', version_number: 1,
      state: 'approved', content: {
        logline: '救下旧厂', theme: '重启', core_desire: '救厂', main_conflict: '阻挠',
        adaptation_strategy: '压缩支线', character_recomposition: [], episode_outlines: [outline],
      }, content_sha256: 'c'.repeat(64), source_snapshot_sha256: 'a'.repeat(64), job_id: null,
      created_at: project.created_at, reviewed_at: project.updated_at,
    }],
  }
}

afterEach(() => {
  cleanup()
  window.sessionStorage.clear()
  vi.restoreAllMocks()
})

describe('ComicDramaWorkbenchPage', () => {
  beforeEach(mockConnected)

  it('keeps the current comic season when connecting a model', async () => {
    mockDisconnected()
    vi.spyOn(api, 'listComicProjects').mockResolvedValue([comicWorkspace.project])
    vi.spyOn(api, 'getComicProject').mockResolvedValue(comicWorkspace)
    vi.spyOn(api, 'getComicAudit').mockResolvedValue([])
    vi.spyOn(api, 'getComicAssets').mockResolvedValue([])
    const inspect = vi.spyOn(api, 'previewComicSeason')
    render(<ComicDramaWorkbenchPage project={project} chapters={[chapter]} onBack={vi.fn()} onOpenTaskCenter={vi.fn()} />)
    await checkModelSetup()
    expect(screen.getByRole('heading', { name: comicWorkspace.project.title })).toBeVisible()
    expect(inspect).not.toHaveBeenCalled()
  })

  it('preserves edits after a failed revision and protects a new season form', async () => {
    const rejected = rejectedWorkspace()
    vi.spyOn(api, 'listComicProjects').mockResolvedValue([rejected.project])
    vi.spyOn(api, 'getComicProject').mockResolvedValue(rejected)
    vi.spyOn(api, 'getComicAudit').mockResolvedValue([])
    vi.spyOn(api, 'getComicAssets').mockResolvedValue([])
    vi.spyOn(api, 'reviseComicOutline').mockRejectedValue(new Error('版本已变化，修改仍保留'))
    const user = userEvent.setup()
    render(<ComicDramaWorkbenchPage project={project} chapters={[chapter]} onBack={vi.fn()} onOpenTaskCenter={vi.fn()} />)
    await user.click(await screen.findByRole('button', { name: '调整并重提大纲' }))
    await user.type(screen.getByRole('textbox', { name: '开场钩子' }), '修改保留')
    await user.click(screen.getByRole('button', { name: '保存为新候选' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('修改仍保留')
    expect(screen.getByRole('textbox', { name: '开场钩子' })).toHaveValue('停产通知贴出修改保留')
    await user.click(screen.getByRole('button', { name: '重新读取当前季' }))
    await user.click(await screen.findByRole('button', { name: '继续编辑' }))
    await user.click(screen.getByRole('button', { name: '新建下一季' }))
    await user.click(await screen.findByRole('button', { name: '丢弃并离开' }))
    await user.type(screen.getByRole('textbox', { name: '作者要求' }), '保留新季人物线')
    await user.selectOptions(screen.getByRole('combobox', { name: '当前改编季' }), rejected.project.id)
    await user.click(await screen.findByRole('button', { name: '继续编辑' }))
    expect(screen.getByRole('textbox', { name: '作者要求' })).toHaveValue('保留新季人物线')
    expect(screen.getByRole('combobox', { name: '当前改编季' })).toHaveValue('')
  })

  it('restores the selected season and episode without accepting stale inspector responses', async () => {
    const first = rejectedWorkspace()
    first.episodes.push({ ...first.episodes[0]!, id: 'episode-2', title: '后续订单', episode_number: 2 })
    const second = { ...comicWorkspace, project: { ...comicWorkspace.project, id: 'season-2', title: '第二季' } }
    let finishOld: ((value: Awaited<ReturnType<typeof api.getComicAudit>>) => void) | undefined
    vi.spyOn(api, 'listComicProjects').mockResolvedValue([first.project, second.project])
    vi.spyOn(api, 'getComicProject').mockImplementation(async (id) => id === second.project.id ? second : first)
    vi.spyOn(api, 'getComicAudit').mockReturnValueOnce(new Promise((resolve) => { finishOld = resolve })).mockResolvedValue([])
    vi.spyOn(api, 'getComicAssets').mockResolvedValue([])
    const user = userEvent.setup()
    const props = { project, chapters: [chapter], onBack: vi.fn(), onOpenTaskCenter: vi.fn() }
    const view = render(<ComicDramaWorkbenchPage {...props} />)
    await user.click(await screen.findByRole('button', { name: /后续订单/ }))
    await user.selectOptions(screen.getByRole('combobox', { name: '当前改编季' }), second.project.id)
    expect(await screen.findByRole('heading', { name: second.project.title })).toBeVisible()
    await act(async () => { finishOld?.([{ severity: 'warning', code: 'old', message: '旧季迟到提示', episode_id: 'episode-2', episode_number: 2, scene_number: null }]) })
    expect(screen.queryByText('旧季迟到提示')).not.toBeInTheDocument()
    await user.selectOptions(screen.getByRole('combobox', { name: '当前改编季' }), first.project.id)
    expect(await screen.findByRole('heading', { name: '第 2 集 · 后续订单' })).toBeVisible()
    view.unmount()
    render(<ComicDramaWorkbenchPage {...props} />)
    expect(await screen.findByRole('heading', { name: '第 2 集 · 后续订单' })).toBeVisible()
  })

  it('creates a second season and switches back to the first one', async () => {
    const nextChapter = { ...chapter, id: 'chapter-2', chapter_number: 2, title: '新订单' }
    const second = {
      ...comicWorkspace,
      project: { ...comicWorkspace.project, id: 'season-2', title: '旧厂第二季', source_chapter_ids: ['chapter-2'] },
    }
    vi.spyOn(api, 'listComicProjects').mockResolvedValue([comicWorkspace.project])
    vi.spyOn(api, 'getComicProject').mockResolvedValue(comicWorkspace)
    vi.spyOn(api, 'getComicAudit').mockResolvedValue([])
    vi.spyOn(api, 'getComicAssets').mockResolvedValue([])
    const create = vi.spyOn(api, 'createComicProject').mockResolvedValue(second)
    const user = userEvent.setup()
    render(<ComicDramaWorkbenchPage project={project} chapters={[chapter, nextChapter]} onBack={vi.fn()} onOpenTaskCenter={vi.fn()} />)
    await user.click(await screen.findByRole('button', { name: '新建下一季' }))
    await user.clear(screen.getByRole('textbox', { name: '季名' }))
    await user.type(screen.getByRole('textbox', { name: '季名' }), '旧厂第二季')
    await user.selectOptions(screen.getByRole('combobox', { name: '起始章' }), '1')
    await user.click(screen.getByRole('button', { name: '建立漫剧改编季' }))
    await waitFor(() => expect(create).toHaveBeenCalledWith(project.id, expect.objectContaining({
      title: '旧厂第二季', source_chapter_ids: ['chapter-2'],
    })))
    expect(await screen.findByRole('heading', { name: '旧厂第二季' })).toBeVisible()
    await user.selectOptions(screen.getByRole('combobox', { name: '当前改编季' }), comicWorkspace.project.id)
    expect(await screen.findByRole('heading', { name: comicWorkspace.project.title })).toBeVisible()
  })

  it('protects outline edits from season switching, leaving, and unload', async () => {
    const rejected = rejectedWorkspace()
    vi.spyOn(api, 'listComicProjects').mockResolvedValue([rejected.project])
    vi.spyOn(api, 'getComicProject').mockResolvedValue(rejected)
    vi.spyOn(api, 'getComicAudit').mockResolvedValue([])
    vi.spyOn(api, 'getComicAssets').mockResolvedValue([])
    const onBack = vi.fn()
    const onOpenTaskCenter = vi.fn()
    const registerGuard = vi.fn<(guard: (() => Promise<boolean>) | null) => void>()
    const user = userEvent.setup()
    render(<ComicDramaWorkbenchPage project={project} chapters={[chapter]} onBack={onBack} onOpenTaskCenter={onOpenTaskCenter} onNavigationGuardChanged={registerGuard} />)
    await user.click(await screen.findByRole('button', { name: '调整并重提大纲' }))
    await user.type(screen.getByRole('textbox', { name: '开场钩子' }), '作者新输入')
    await user.click(screen.getByRole('button', { name: '新建下一季' }))
    await user.click(await screen.findByRole('button', { name: '继续编辑' }))
    await user.click(screen.getByRole('button', { name: '返回写作' }))
    await user.click(await screen.findByRole('button', { name: '继续编辑' }))
    await user.click(screen.getByRole('button', { name: '任务中心' }))
    await user.click(await screen.findByRole('button', { name: '继续编辑' }))
    let historyDecision: Promise<boolean> | undefined
    await act(async () => { historyDecision = registerGuard.mock.lastCall?.[0]?.() })
    await user.click(await screen.findByRole('button', { name: '继续编辑' }))
    expect(await historyDecision).toBe(false)
    expect(onBack).not.toHaveBeenCalled()
    expect(onOpenTaskCenter).not.toHaveBeenCalled()
    expect(screen.getByRole('textbox', { name: '开场钩子' })).toHaveValue('停产通知贴出作者新输入')
    const unload = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(unload)
    expect(unload.defaultPrevented).toBe(true)
  })

  it('revises a rejected outline into a new candidate before showing approval', async () => {
    const rejected = rejectedWorkspace()
    const revised: ComicWorkspace = {
      ...rejected,
      episodes: [{ ...rejected.episodes[0]!, outline_state: 'candidate', outline_revision: 2 }],
      versions: [...rejected.versions, {
        ...rejected.versions[0]!, id: 'outline-2', version_number: 2, state: 'candidate',
      }],
    }
    vi.spyOn(api, 'listComicProjects').mockResolvedValue([rejected.project])
    vi.spyOn(api, 'getComicProject').mockResolvedValue(rejected)
    vi.spyOn(api, 'getComicAudit').mockResolvedValue([])
    vi.spyOn(api, 'getComicAssets').mockResolvedValue([])
    const revise = vi.spyOn(api, 'reviseComicOutline').mockResolvedValue(revised)
    const user = userEvent.setup()
    render(<ComicDramaWorkbenchPage project={project} chapters={[chapter]} onBack={vi.fn()} onOpenTaskCenter={vi.fn()} />)
    await user.click(await screen.findByRole('button', { name: '调整并重提大纲' }))
    await user.clear(screen.getByRole('textbox', { name: '开场钩子' }))
    await user.type(screen.getByRole('textbox', { name: '开场钩子' }), '父亲按住通知')
    expect(screen.queryByRole('button', { name: '批准大纲' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '保存为新候选' }))
    await waitFor(() => expect(revise).toHaveBeenCalledWith('episode-1', expect.objectContaining({
      expected_revision: 1, version_id: 'outline-1',
      content: expect.objectContaining({ opening_hook: '父亲按住通知' }),
    })))
    expect(await screen.findByRole('button', { name: '批准大纲' })).toBeVisible()
  })
  it('defaults to the first continuous written range and prevents crossing a gap', async () => {
    vi.spyOn(api, 'listComicProjects').mockResolvedValue([])
    const chapters = [false, true, true, false, true].map((has_content, index) => ({
      ...chapter, id: String(index), chapter_number: index + 1, has_content,
    }))
    render(<ComicDramaWorkbenchPage project={project} chapters={chapters} onBack={vi.fn()} onOpenTaskCenter={vi.fn()} />)
    const start = await screen.findByRole('combobox', { name: '起始章' })
    const end = screen.getByRole('combobox', { name: '结束章' })
    expect(start).toHaveValue('1')
    expect(end).toHaveValue('2')
    expect(start.querySelector('option[value="0"]')).toBeDisabled()
    expect(end.querySelector('option[value="4"]')).toBeDisabled()
  })

  it('creates an isolated comic project from a continuous chapter range', async () => {
    vi.spyOn(api, 'listComicProjects').mockResolvedValue([])
    const create = vi.spyOn(api, 'createComicProject').mockResolvedValue(comicWorkspace)
    vi.spyOn(api, 'getComicAudit').mockResolvedValue([])
    vi.spyOn(api, 'getComicAssets').mockResolvedValue([])
    const user = userEvent.setup()

    render(
      <ComicDramaWorkbenchPage
        project={project}
        chapters={[chapter]}
        onBack={vi.fn()}
        onOpenTaskCenter={vi.fn()}
      />,
    )

    expect(await screen.findByRole('heading', { name: '先圈定一段连续小说剧情' })).toBeVisible()
    await user.click(screen.getByRole('button', { name: '建立漫剧改编季' }))

    await waitFor(() => expect(create).toHaveBeenCalledWith(project.id, expect.objectContaining({
      source_chapter_ids: [chapter.id],
      episode_target_count: 8,
      aspect_ratio: '9:16',
      adaptation_mode: 'balanced',
    })))
    expect(await screen.findByRole('heading', { name: comicWorkspace.project.title })).toBeVisible()
    expect(screen.getByRole('button', { name: '预览季方案范围与费用' })).toBeVisible()
  })
})
