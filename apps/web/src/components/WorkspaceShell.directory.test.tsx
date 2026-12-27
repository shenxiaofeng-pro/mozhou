import type { Chapter, WorkspaceSummary } from '@mozhou/contracts'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { api } from '../api'
import { WorkspaceShell } from './WorkspaceShell'

vi.mock('./DirectorPanel', () => ({ DirectorPanel: () => null }))

const chapter: Chapter = {
  id: 'chapter-1', project_id: 'project-1', volume_id: 'volume-1', volume_number: 1,
  chapter_number: 1, title: '初遇', content: '', reader_promise: '', opening_hook: '',
  state_change: '', emotional_payoff: '', ending_cliffhanger: '', status: 'planned',
  revision: 0, updated_at: '2026-09-13T00:00:00Z',
}
const workspace: WorkspaceSummary = {
  project: {
    id: 'project-1', title: '山海异闻', genre: 'eastern_fantasy', rebirth_year: 1000,
    rebirth_location: '山海界', chapter_target_words: 3000, safety_buffer_chapters: 3,
    created_at: chapter.updated_at, updated_at: chapter.updated_at,
  },
  chapters: [
    { ...chapter, has_content: false, content_characters: 0 },
    { ...chapter, id: 'chapter-2', title: '风云', chapter_number: 2, has_content: false, content_characters: 0 },
  ],
  manuscript_volumes: [{ id: 'volume-1', project_id: 'project-1', volume_number: 1,
    title: '第一卷', sort_key: 1024, revision: 0, created_at: chapter.updated_at, updated_at: chapter.updated_at }],
  manuscript_scenes: [], topic_decision: null, next_action: 'continue_writing', book_blueprint: null,
  volume_plans: [], rolling_chapter_plans: [], timeline_events: [], story_facts: [], fact_change_sets: [],
  future_knowledge: [], story_entities: [], story_threads: [], source_cards: [], reference_works: [],
  reference_pattern_cards: [], reference_pattern_applications: [], continuity_issues: [], resume_card: null,
}

const props = {
  workspace, initialChapter: chapter, activeStage: 'candidate' as const,
  onChapterChanged: vi.fn(), onWorkspaceChanged: vi.fn(), onRefreshAuthorRoute: vi.fn(),
  onNavigationGuardChanged: vi.fn(), onStageChanged: vi.fn(), onActiveChapterChanged: vi.fn(),
  onRequestedChapterLoadFailed: vi.fn(), onOpenReferenceLibrary: vi.fn(), onOpenTaskCenter: vi.fn(), onClose: vi.fn(),
}

afterEach(() => { cleanup(); vi.restoreAllMocks() })

describe('workspace directory entry', () => {
  it('returns focus to the utility entry when its submenu opener has unmounted', async () => {
    vi.spyOn(api, 'getSerialDashboard').mockReturnValue(new Promise(() => undefined))
    const user = userEvent.setup()
    render(<WorkspaceShell {...props} />)
    const utility = screen.getByRole('button', { name: '打开辅助工具' })
    await user.click(utility)
    await user.click(screen.getByRole('button', { name: '打开连载工作台' }))
    await user.click(await screen.findByRole('button', { name: '关闭连载工作台' }))
    await waitFor(() => expect(utility).toHaveFocus())
  })

  it('keeps a failed new-volume draft for retry', async () => {
    vi.spyOn(api, 'createDirectoryNode').mockRejectedValue(new Error('目录暂时不可写'))
    const user = userEvent.setup()
    render(<WorkspaceShell {...props} />)
    await user.click(screen.getByRole('button', { name: '打开卷章目录' }))
    await user.click(await screen.findByRole('button', { name: '＋ 新建卷' }))
    await user.clear(screen.getByRole('textbox', { name: '新卷名称' }))
    await user.type(screen.getByRole('textbox', { name: '新卷名称' }), '待保存的新卷')
    await user.click(screen.getByRole('button', { name: '创建' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('目录暂时不可写')
    expect(screen.getByRole('textbox', { name: '新卷名称' })).toHaveValue('待保存的新卷')
  })

  it('opens directory management from the editor and can create a volume and a chapter', async () => {
    const create = vi.spyOn(api, 'createDirectoryNode').mockResolvedValue(workspace)
    const user = userEvent.setup()
    render(<WorkspaceShell {...props} />)
    const editor = screen.getByRole('region', { name: '初遇' })
    const trigger = within(editor).getByRole('button', { name: '打开卷章目录' })
    await user.click(trigger)
    const dialog = await screen.findByRole('dialog', { name: '管理卷、章与场景' })
    expect(editor).toHaveAttribute('inert')
    await user.click(within(dialog).getByRole('button', { name: '＋ 新建卷' }))
    await user.clear(screen.getByRole('textbox', { name: '新卷名称' }))
    await user.type(screen.getByRole('textbox', { name: '新卷名称' }), '新的旅程')
    await user.click(screen.getByRole('button', { name: '创建' }))
    expect(create).toHaveBeenCalledWith('project-1', { kind: 'volume', title: '新的旅程', parent_id: null })
    await user.click(screen.getByRole('button', { name: '＋章' }))
    await user.click(screen.getByRole('button', { name: '创建' }))
    expect(create).toHaveBeenLastCalledWith('project-1', { kind: 'chapter', title: '新章节', parent_id: 'volume-1' })
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
  })

  it('opens a selected chapter from the directory without relying on the hidden sidebar', async () => {
    vi.spyOn(api, 'getChapter').mockResolvedValue({ ...chapter, id: 'chapter-2', title: '风云', chapter_number: 2 })
    const user = userEvent.setup()
    render(<WorkspaceShell {...props} />)
    await user.click(screen.getByRole('button', { name: '打开卷章目录' }))
    const dialog = await screen.findByRole('dialog', { name: '管理卷、章与场景' })
    await user.click(within(dialog).getByRole('button', { name: '打开第 2 章：风云' }))
    expect(await screen.findByRole('heading', { name: '风云' })).toBeVisible()
  })
})
