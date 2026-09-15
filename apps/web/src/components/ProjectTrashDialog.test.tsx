import type { Project, ProjectTrashEntry, ProjectTrashImpact } from '@mozhou/contracts'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { api } from '../api'
import { ProjectTrashConfirmDialog } from './ProjectTrashConfirmDialog'
import { ProjectTrashDialog } from './ProjectTrashDialog'

const project: Project = {
  id: 'project-a', title: '同名测试作品', genre: 'eastern_fantasy', rebirth_year: 1,
  rebirth_location: '东洲', chapter_target_words: 3000, safety_buffer_chapters: 3,
  created_at: '2026-09-15T00:00:00Z', updated_at: '2026-09-15T00:00:00Z',
}
const counts = { chapter_count: 30, chapter_version_count: 42, recovery_point_count: 2, comic_project_count: 1 }
const impact: ProjectTrashImpact = {
  ...counts, project_id: project.id, title: project.title, in_trash: false, trash_token: null,
  active_job_count: 0, legacy_active_job_count: 0, blocker_reasons: [], impact_sha256: 'preview-hash',
}
const entry: ProjectTrashEntry = { ...counts, project, trashed_at: '2026-09-15T01:00:00Z', trash_token: 'trash-token' }

beforeEach(() => {
  vi.spyOn(api, 'getProjectTrashImpact').mockResolvedValue(impact)
  vi.spyOn(api, 'moveProjectToTrash').mockResolvedValue(entry)
  vi.spyOn(api, 'deleteTrashedProject').mockResolvedValue({ project_id: project.id, deleted: true })
  vi.spyOn(api, 'listProjectTrash').mockResolvedValue([entry])
  vi.spyOn(api, 'restoreTrashedProject').mockResolvedValue(project)
  vi.spyOn(api, 'interruptLegacyProjectRuns').mockResolvedValue({ ...impact, impact_sha256: 'after-interrupt-hash' })
})

describe('ProjectTrashDialog', () => {
  it('restores only the selected ID even when titles are identical', async () => {
    const otherEntry = { ...entry, project: { ...project, id: 'project-b' }, trash_token: 'other-token' }
    vi.mocked(api.listProjectTrash).mockResolvedValue([entry, otherEntry])
    const restored = vi.fn()
    const user = userEvent.setup()
    render(<ProjectTrashDialog onClose={vi.fn()} onRestored={restored} />)
    const buttons = await screen.findAllByRole('button', { name: `恢复《${project.title}》` })
    await user.click(buttons[0])
    expect(api.restoreTrashedProject).toHaveBeenCalledExactlyOnceWith(project.id, entry.trash_token)
    expect(restored).toHaveBeenCalledExactlyOnceWith(project)
    expect(screen.getAllByRole('button', { name: `恢复《${project.title}》` })).toHaveLength(1)
    expect(screen.getByRole('status')).toHaveTextContent('正文与历史版本保持不变')
    await user.click(screen.getByRole('button', { name: `恢复《${project.title}》` }))
    expect(api.restoreTrashedProject).toHaveBeenLastCalledWith('project-b', 'other-token')
  })

  it('does not dismiss or duplicate requests while a restore is pending', async () => {
    let finish!: (value: Project) => void
    vi.mocked(api.restoreTrashedProject).mockReturnValue(new Promise((resolve) => { finish = resolve }))
    const close = vi.fn()
    render(<ProjectTrashDialog onClose={close} onRestored={vi.fn()} />)
    const restore = await screen.findByRole('button', { name: `恢复《${project.title}》` })
    fireEvent.click(restore)
    fireEvent.click(restore)
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(api.restoreTrashedProject).toHaveBeenCalledTimes(1)
    expect(close).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: '返回书架' })).toBeDisabled()
    await act(async () => { finish(project) })
    expect(screen.getByText(/回收站是空的/)).toBeInTheDocument()
  })

  it('keeps a failed restore visible for refresh and retry', async () => {
    vi.mocked(api.restoreTrashedProject).mockRejectedValueOnce(new Error('恢复记录已变化'))
    const user = userEvent.setup()
    render(<ProjectTrashDialog onClose={vi.fn()} onRestored={vi.fn()} />)
    await user.click(await screen.findByRole('button', { name: `恢复《${project.title}》` }))
    expect(await screen.findByRole('alert')).toHaveTextContent('恢复记录已变化')
    expect(screen.getByRole('button', { name: `恢复《${project.title}》` })).toBeEnabled()
    await user.click(screen.getByRole('button', { name: '刷新回收站' }))
    expect(api.listProjectTrash).toHaveBeenCalledTimes(2)
    await user.click(await screen.findByRole('button', { name: `恢复《${project.title}》` }))
    expect(await screen.findByText(/回收站是空的/)).toBeInTheDocument()
  })

  it('retries a failed list without showing a false empty state', async () => {
    vi.mocked(api.listProjectTrash).mockRejectedValueOnce(new Error('回收站暂不可用')).mockResolvedValueOnce([])
    const user = userEvent.setup()
    render(<ProjectTrashDialog onClose={vi.fn()} onRestored={vi.fn()} />)
    expect(await screen.findByRole('alert')).toHaveTextContent('回收站暂不可用')
    expect(screen.queryByText(/回收站是空的/)).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '刷新回收站' }))
    expect(await screen.findByText(/回收站是空的/)).toBeInTheDocument()
  })

  it('cancels nested permanent confirmation without closing the recycle list or deleting', async () => {
    vi.mocked(api.getProjectTrashImpact).mockResolvedValue({ ...impact, in_trash: true, trash_token: entry.trash_token })
    const close = vi.fn()
    const user = userEvent.setup()
    render(<ProjectTrashDialog onClose={close} onRestored={vi.fn()} />)
    const deleteButton = await screen.findByRole('button', { name: `彻底删除《${project.title}》` })
    await user.click(deleteButton)
    const confirmation = await screen.findByRole('alertdialog')
    expect(within(confirmation).getByRole('button', { name: '取消' })).toHaveFocus()
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(screen.getByRole('dialog', { name: '作品回收站' })).toBeInTheDocument()
    expect(deleteButton).toHaveFocus()
    expect(close).not.toHaveBeenCalled()
    expect(api.deleteTrashedProject).not.toHaveBeenCalled()
  })

  it('removes the deleted entry only after confirmation succeeds', async () => {
    vi.mocked(api.getProjectTrashImpact).mockResolvedValue({ ...impact, in_trash: true, trash_token: entry.trash_token })
    const user = userEvent.setup()
    render(<ProjectTrashDialog onClose={vi.fn()} onRestored={vi.fn()} />)
    await user.click(await screen.findByRole('button', { name: `彻底删除《${project.title}》` }))
    await user.type(await screen.findByRole('textbox', { name: '输入完整作品名以确认删除' }), project.title)
    await user.click(screen.getByRole('button', { name: '确认彻底删除' }))
    expect(await screen.findByText(/回收站是空的/)).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('不能通过回收站恢复')
    expect(api.deleteTrashedProject).toHaveBeenCalledTimes(1)
  })
})
afterEach(() => { cleanup(); vi.restoreAllMocks() })

describe('ProjectTrashConfirmDialog', () => {
  it('cancels the separate legacy warning without ending records or closing the outer confirmation', async () => {
    vi.mocked(api.getProjectTrashImpact).mockResolvedValue({ ...impact, active_job_count: 1, legacy_active_job_count: 1 })
    const close = vi.fn()
    const user = userEvent.setup()
    render(<ProjectTrashConfirmDialog projectId={project.id} title={project.title} onClose={close} onDone={vi.fn()} />)
    await user.click(await screen.findByRole('button', { name: '结束遗留生成记录' }))
    await user.click(screen.getByRole('button', { name: '暂不结束' }))
    expect(screen.queryByRole('button', { name: '确认结束旧记录' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '取消' })).toHaveFocus()
    await user.click(screen.getByRole('button', { name: '结束遗留生成记录' }))
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(screen.queryByRole('button', { name: '确认结束旧记录' })).not.toBeInTheDocument()
    expect(close).not.toHaveBeenCalled()
    expect(api.interruptLegacyProjectRuns).not.toHaveBeenCalled()
    expect(api.moveProjectToTrash).not.toHaveBeenCalled()
  })

  it('prevents duplicate legacy interruption and cancellation while the explicit request is in flight', async () => {
    vi.mocked(api.getProjectTrashImpact).mockResolvedValue({ ...impact, active_job_count: 1, legacy_active_job_count: 1 })
    let finish!: (value: ProjectTrashImpact) => void
    vi.mocked(api.interruptLegacyProjectRuns).mockReturnValue(new Promise((resolve) => { finish = resolve }))
    const close = vi.fn()
    const user = userEvent.setup()
    render(<ProjectTrashConfirmDialog projectId={project.id} title={project.title} onClose={close} onDone={vi.fn()} />)
    await user.click(await screen.findByRole('button', { name: '结束遗留生成记录' }))
    const confirm = screen.getByRole('button', { name: '确认结束旧记录' })
    fireEvent.click(confirm)
    fireEvent.click(confirm)
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(api.interruptLegacyProjectRuns).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('button', { name: '暂不结束' })).toBeDisabled()
    expect(screen.getByRole('button', { name: '取消' })).toBeDisabled()
    expect(close).not.toHaveBeenCalled()
    await act(async () => { finish(impact) })
    expect(screen.getByRole('button', { name: '确认移入回收站' })).toBeDisabled()
    expect(api.moveProjectToTrash).not.toHaveBeenCalled()
  })

  it('discards a failed legacy interruption preview and requires author confirmation again after reloading', async () => {
    const legacyImpact = { ...impact, active_job_count: 1, legacy_active_job_count: 1 }
    vi.mocked(api.getProjectTrashImpact).mockResolvedValueOnce(legacyImpact)
      .mockResolvedValueOnce({ ...legacyImpact, impact_sha256: 'changed-fingerprint' })
    vi.mocked(api.interruptLegacyProjectRuns).mockRejectedValueOnce(new Error('预览已过期，请重新核对'))
    const user = userEvent.setup()
    render(<ProjectTrashConfirmDialog projectId={project.id} title={project.title} onClose={vi.fn()} onDone={vi.fn()} />)
    await user.click(await screen.findByRole('button', { name: '结束遗留生成记录' }))
    await user.click(screen.getByRole('button', { name: '确认结束旧记录' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('预览已过期')
    expect(screen.queryByRole('button', { name: '确认结束旧记录' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '确认移入回收站' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: '重新核对影响范围' }))
    await user.click(await screen.findByRole('button', { name: '结束遗留生成记录' }))
    expect(api.interruptLegacyProjectRuns).toHaveBeenCalledTimes(1)
    await user.click(screen.getByRole('button', { name: '确认结束旧记录' }))
    expect(api.interruptLegacyProjectRuns).toHaveBeenLastCalledWith(project.id, {
      expected_impact_sha256: 'changed-fingerprint', confirm_title: project.title,
    })
    expect(api.moveProjectToTrash).not.toHaveBeenCalled()
  })

  it.each([false, true])('does not expose legacy interruption for durable-only jobs or permanent deletion: %s', async (permanent) => {
    vi.mocked(api.getProjectTrashImpact).mockResolvedValue({
      ...impact, active_job_count: 1, legacy_active_job_count: permanent ? 1 : 0,
      in_trash: permanent, trash_token: permanent ? entry.trash_token : null,
    })
    render(<ProjectTrashConfirmDialog projectId={project.id} title={project.title}
      trashToken={permanent ? entry.trash_token : undefined} onClose={vi.fn()} onDone={vi.fn()} />)
    expect(await screen.findByText(/还有 1 个活动任务/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '结束遗留生成记录' })).not.toBeInTheDocument()
    expect(api.interruptLegacyProjectRuns).not.toHaveBeenCalled()
  })

  it('keeps durable jobs blocking trash even after legacy records end', async () => {
    const durableOnly = { ...impact, active_job_count: 1, blocker_reasons: ['后台任务仍在运行'] }
    vi.mocked(api.getProjectTrashImpact)
      .mockResolvedValueOnce({ ...impact, active_job_count: 2, legacy_active_job_count: 1 })
      .mockResolvedValueOnce(durableOnly)
    vi.mocked(api.interruptLegacyProjectRuns).mockResolvedValue(durableOnly)
    const cancelJob = vi.spyOn(api, 'cancelJob')
    const user = userEvent.setup()
    render(<ProjectTrashConfirmDialog projectId={project.id} title={project.title} onClose={vi.fn()} onDone={vi.fn()} />)
    await user.click(await screen.findByRole('button', { name: '结束遗留生成记录' }))
    await user.click(screen.getByRole('button', { name: '确认结束旧记录' }))
    await user.click(screen.getByRole('button', { name: '重新核对影响范围' }))
    expect(await screen.findByText('后台任务仍在运行')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '确认移入回收站' })).toBeDisabled()
    expect(cancelJob).not.toHaveBeenCalled()
    expect(api.moveProjectToTrash).not.toHaveBeenCalled()
  })

  it('requires separate legacy confirmation and a fresh preview before the later trash confirmation', async () => {
    vi.mocked(api.getProjectTrashImpact)
      .mockResolvedValueOnce({ ...impact, active_job_count: 2, legacy_active_job_count: 2, blocker_reasons: ['遗留生成记录尚未结束'] })
      .mockResolvedValueOnce({ ...impact, impact_sha256: 'refreshed-hash' })
    const user = userEvent.setup()
    const done = vi.fn()
    render(<ProjectTrashConfirmDialog projectId={project.id} title={project.title} onClose={vi.fn()} onDone={done} />)
    await user.click(await screen.findByRole('button', { name: '结束遗留生成记录' }))
    expect(screen.getByText(/不会中止远端请求，也不会撤销已发生费用/)).toBeInTheDocument()
    expect(api.interruptLegacyProjectRuns).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: '确认结束旧记录' }))
    expect(api.interruptLegacyProjectRuns).toHaveBeenCalledExactlyOnceWith(project.id, {
      expected_impact_sha256: impact.impact_sha256, confirm_title: project.title,
    })
    expect(screen.getByRole('button', { name: '确认移入回收站' })).toBeDisabled()
    expect(api.moveProjectToTrash).not.toHaveBeenCalled()
    expect(done).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: '重新核对影响范围' }))
    await waitFor(() => expect(screen.getByRole('button', { name: '确认移入回收站' })).toBeEnabled())
    await user.click(screen.getByRole('button', { name: '确认移入回收站' }))
    expect(api.moveProjectToTrash).toHaveBeenCalledExactlyOnceWith(project.id, {
      expected_impact_sha256: 'refreshed-hash', confirm_title: project.title,
    })
  })

  it('previews the exact target, defaults to cancel and closes on Escape without mutation', async () => {
    const close = vi.fn()
    render(<ProjectTrashConfirmDialog projectId={project.id} title={project.title} onClose={close} onDone={vi.fn()} />)
    expect(screen.getByRole('button', { name: '取消' })).toHaveFocus()
    expect(await screen.findByText('42')).toBeInTheDocument()
    expect(api.getProjectTrashImpact).toHaveBeenCalledWith(project.id)
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(close).toHaveBeenCalledTimes(1)
    expect(api.moveProjectToTrash).not.toHaveBeenCalled()
    expect(api.deleteTrashedProject).not.toHaveBeenCalled()
  })

  it('moves a project only after explicit confirmation and prevents in-flight duplicate clicks or dismissal', async () => {
    let finish!: (value: ProjectTrashEntry) => void
    vi.mocked(api.moveProjectToTrash).mockReturnValue(new Promise((resolve) => { finish = resolve }))
    const done = vi.fn()
    const close = vi.fn()
    render(<ProjectTrashConfirmDialog projectId={project.id} title={project.title} onClose={close} onDone={done} />)
    const submit = screen.getByRole('button', { name: '确认移入回收站' })
    await waitFor(() => expect(submit).toBeEnabled())
    fireEvent.click(submit)
    fireEvent.click(submit)
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(api.moveProjectToTrash).toHaveBeenCalledExactlyOnceWith(project.id, { expected_impact_sha256: 'preview-hash', confirm_title: project.title })
    expect(close).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: '取消' })).toBeDisabled()
    await act(async () => { finish(entry) })
    expect(done).toHaveBeenCalledWith(project.id, project.title)
  })

  it('blocks active jobs and requires a fresh preview after a failed operation', async () => {
    vi.mocked(api.getProjectTrashImpact).mockResolvedValueOnce({ ...impact, active_job_count: 1, blocker_reasons: ['正在生成章节'] })
    vi.mocked(api.moveProjectToTrash).mockRejectedValueOnce(new Error('作品已变化，请重新预览'))
    const user = userEvent.setup()
    render(<ProjectTrashConfirmDialog projectId={project.id} title={project.title} onClose={vi.fn()} onDone={vi.fn()} />)
    expect(await screen.findByText('正在生成章节')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '确认移入回收站' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: '重新核对影响范围' }))
    await waitFor(() => expect(screen.getByRole('button', { name: '确认移入回收站' })).toBeEnabled())
    await user.click(screen.getByRole('button', { name: '确认移入回收站' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('作品已变化')
    expect(screen.getByRole('button', { name: '确认移入回收站' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: '重新核对影响范围' }))
    await waitFor(() => expect(screen.getByRole('button', { name: '确认移入回收站' })).toBeEnabled())
    expect(api.moveProjectToTrash).toHaveBeenCalledTimes(1)
  })

  it('requires the exact title and current trash token before permanent deletion', async () => {
    vi.mocked(api.getProjectTrashImpact).mockResolvedValue({ ...impact, in_trash: true, trash_token: entry.trash_token })
    const done = vi.fn()
    const user = userEvent.setup()
    render(<ProjectTrashConfirmDialog projectId={project.id} title={project.title} trashToken={entry.trash_token} onClose={vi.fn()} onDone={done} />)
    const input = await screen.findByRole('textbox', { name: '输入完整作品名以确认删除' })
    const submit = screen.getByRole('button', { name: '确认彻底删除' })
    await user.type(input, `${project.title} `)
    expect(submit).toBeDisabled()
    await user.clear(input)
    await user.type(input, project.title)
    expect(submit).toBeEnabled()
    await user.click(submit)
    expect(api.deleteTrashedProject).toHaveBeenCalledExactlyOnceWith(project.id, {
      expected_impact_sha256: impact.impact_sha256, expected_trash_token: entry.trash_token, confirm_title: project.title,
    })
    expect(done).toHaveBeenCalledWith(project.id, project.title)
  })

  it('rejects stale recycle entries and mismatched target previews', async () => {
    vi.mocked(api.getProjectTrashImpact).mockResolvedValue({ ...impact, in_trash: true, trash_token: 'new-token' })
    render(<ProjectTrashConfirmDialog projectId={project.id} title={project.title} trashToken={entry.trash_token} onClose={vi.fn()} onDone={vi.fn()} />)
    expect(await screen.findByRole('alert')).toHaveTextContent('作品状态已变化')
    expect(screen.getByRole('button', { name: '确认彻底删除' })).toBeDisabled()
    expect(api.deleteTrashedProject).not.toHaveBeenCalled()
  })
})
