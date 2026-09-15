import type { Project, ProjectTrashEntry } from '@mozhou/contracts'
import { useEffect, useRef, useState } from 'react'

import { api } from '../api'
import { useDialogFocus } from '../hooks/useDialogFocus'
import { ProjectTrashConfirmDialog } from './ProjectTrashConfirmDialog'
import './ProjectTrashDialog.css'

const dateFormatter = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium', timeStyle: 'short' })

export function ProjectTrashDialog({ onClose, onRestored, closeLabel = '返回书架' }: {
  onClose: () => void
  onRestored: (project: Project) => void
  closeLabel?: string
}) {
  const dialog = useRef<HTMLElement>(null)
  const closeButton = useRef<HTMLButtonElement>(null)
  const inFlight = useRef(false)
  const [entries, setEntries] = useState<ProjectTrashEntry[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [busyId, setBusyId] = useState<string | null>(null)
  const [loadAttempt, setLoadAttempt] = useState(0)
  const [deleteTarget, setDeleteTarget] = useState<ProjectTrashEntry | null>(null)
  useDialogFocus(dialog, () => { if (!inFlight.current) onClose() }, closeButton)

  useEffect(() => {
    let active = true
    api.listProjectTrash().then((result) => {
      if (active) setEntries(result)
    }).catch((failure: unknown) => {
      if (active) setError(failure instanceof Error ? failure.message : '无法读取回收站')
    }).finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [loadAttempt])

  const reload = () => {
    setLoading(true)
    setError(null)
    setNotice(null)
    setLoadAttempt((current) => current + 1)
  }
  const restore = async (entry: ProjectTrashEntry) => {
    if (inFlight.current) return
    inFlight.current = true
    setBusyId(entry.project.id)
    setError(null)
    setNotice(null)
    try {
      const restored = await api.restoreTrashedProject(entry.project.id, entry.trash_token)
      setEntries((current) => current.filter((item) => item.project.id !== restored.id))
      setNotice(`《${restored.title}》已恢复到书架，正文与历史版本保持不变。`)
      onRestored(restored)
      requestAnimationFrame(() => closeButton.current?.focus())
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : '恢复失败，请刷新回收站后重试')
    } finally {
      inFlight.current = false
      setBusyId(null)
    }
  }

  return <div className="project-trash-backdrop">
    <section ref={dialog} className="project-trash-dialog" role="dialog" aria-modal="true"
      aria-labelledby="project-trash-title" aria-describedby="project-trash-description" tabIndex={-1}>
      <header>
        <div><p className="project-trash-kicker">RECYCLE SHELF / 暂时收起</p><h2 id="project-trash-title">作品回收站</h2></div>
        <button ref={closeButton} type="button" disabled={busyId !== null} onClick={onClose}>{closeLabel}</button>
      </header>
      <div className="project-trash-content">
        <p id="project-trash-description">这里的作品不会自动清空。恢复会放回原作品；彻底删除需要再次确认。</p>
        {error ? <p className="project-trash-error" role="alert">{error}</p> : null}
        {notice ? <p role="status">{notice}</p> : null}
        <button type="button" disabled={loading || busyId !== null} onClick={reload}>刷新回收站</button>
        {loading ? <p role="status">正在读取回收站…</p> : entries.length === 0 && !error ? (
          <p className="project-trash-empty">回收站是空的，所有故事都各在其位。</p>
        ) : <ul className="project-trash-list" aria-label="已回收作品">
          {entries.map((entry) => <li key={entry.project.id}>
            <h3>{entry.project.title}</h3>
            <time dateTime={entry.trashed_at}>{dateFormatter.format(new Date(entry.trashed_at))} 移入</time>
            <p>{entry.chapter_count} 章 · {entry.chapter_version_count} 个历史版本 · {entry.recovery_point_count} 个恢复点 · {entry.comic_project_count} 个漫剧项目</p>
            <div className="project-trash-row-actions">
              <button type="button" aria-label={`恢复《${entry.project.title}》`} className="project-trash-primary"
                disabled={busyId !== null || loading} onClick={() => { void restore(entry) }}>{busyId === entry.project.id ? '正在恢复…' : '恢复到书架'}</button>
              <button type="button" aria-label={`彻底删除《${entry.project.title}》`} className="project-trash-danger"
                disabled={busyId !== null || loading} onClick={() => { setError(null); setDeleteTarget(entry) }}>彻底删除…</button>
            </div>
          </li>)}
        </ul>}
      </div>
    </section>
    {deleteTarget ? <ProjectTrashConfirmDialog key={deleteTarget.project.id}
      projectId={deleteTarget.project.id} title={deleteTarget.project.title} trashToken={deleteTarget.trash_token}
      onClose={() => setDeleteTarget(null)} onDone={(projectId, title) => {
        setDeleteTarget(null)
        setEntries((current) => current.filter((entry) => entry.project.id !== projectId))
        setNotice(`《${title}》已从当前书库彻底删除，不能通过回收站恢复。`)
        requestAnimationFrame(() => closeButton.current?.focus())
      }} /> : null}
  </div>
}
