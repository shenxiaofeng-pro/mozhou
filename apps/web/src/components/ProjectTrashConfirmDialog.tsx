import type { ProjectTrashImpact } from '@mozhou/contracts'
import { useEffect, useRef, useState } from 'react'

import { api } from '../api'
import { useDialogFocus } from '../hooks/useDialogFocus'
import './ProjectTrashDialog.css'

interface ProjectTrashConfirmDialogProps {
  projectId: string
  title: string
  trashToken?: string
  onClose: () => void
  onDone: (projectId: string, title: string) => void
}

export function ProjectTrashConfirmDialog({ projectId, title, trashToken, onClose, onDone }: ProjectTrashConfirmDialogProps) {
  const dialog = useRef<HTMLElement>(null)
  const cancel = useRef<HTMLButtonElement>(null)
  const submitting = useRef(false)
  const [impact, setImpact] = useState<ProjectTrashImpact | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [confirmedTitle, setConfirmedTitle] = useState('')
  const [isLegacyConfirmationOpen, setIsLegacyConfirmationOpen] = useState(false)
  const [needsFreshPreview, setNeedsFreshPreview] = useState(false)
  const [isBusy, setIsBusy] = useState(false)
  const [loadAttempt, setLoadAttempt] = useState(0)
  const permanent = trashToken !== undefined
  const close = () => {
    if (submitting.current) return
    if (isLegacyConfirmationOpen) {
      setIsLegacyConfirmationOpen(false)
      cancel.current?.focus()
    }
    else onClose()
  }
  useDialogFocus(dialog, close, cancel)

  useEffect(() => {
    let active = true
    api.getProjectTrashImpact(projectId).then((result) => {
      if (!active) return
      if (result.project_id !== projectId || result.in_trash !== permanent
        || (permanent && result.trash_token !== trashToken)) {
        setError('作品状态已变化，请返回书架或刷新回收站后重试。')
        return
      }
      setImpact(result)
      setNeedsFreshPreview(false)
    }).catch((failure: unknown) => {
      if (active) setError(failure instanceof Error ? failure.message : '无法读取作品影响范围')
    })
    return () => { active = false }
  }, [projectId, permanent, trashToken, loadAttempt])

  const reload = () => {
    setImpact(null)
    setError(null)
    setConfirmedTitle('')
    setNotice(null)
    setIsLegacyConfirmationOpen(false)
    setLoadAttempt((current) => current + 1)
  }
  const blocked = !impact || impact.active_job_count > 0 || impact.blocker_reasons.length > 0
  const canSubmit = !blocked && !isBusy && !needsFreshPreview && !isLegacyConfirmationOpen
    && (!permanent || confirmedTitle === impact?.title)
  const interruptLegacy = async () => {
    if (permanent || !impact || !(impact.legacy_active_job_count > 0) || !isLegacyConfirmationOpen || submitting.current) return
    submitting.current = true
    setIsBusy(true)
    setError(null)
    setNotice(null)
    try {
      const refreshed = await api.interruptLegacyProjectRuns(projectId, {
        expected_impact_sha256: impact.impact_sha256, confirm_title: impact.title,
      })
      if (refreshed.project_id !== projectId || refreshed.in_trash) throw new Error('作品状态已变化，请重新核对影响范围。')
      setImpact(refreshed)
      setNeedsFreshPreview(true)
      setNotice('遗留生成记录已结束。请重新核对影响范围，再单独确认是否移入回收站。')
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : '结束遗留记录失败，请重新核对后重试')
      setImpact(null)
    } finally {
      setIsLegacyConfirmationOpen(false)
      submitting.current = false
      setIsBusy(false)
      requestAnimationFrame(() => cancel.current?.focus())
    }
  }
  const submit = async () => {
    if (!canSubmit || !impact || submitting.current) return
    submitting.current = true
    setIsBusy(true)
    setError(null)
    try {
      const confirmation = { expected_impact_sha256: impact.impact_sha256, confirm_title: impact.title }
      if (permanent) await api.deleteTrashedProject(projectId, { ...confirmation, expected_trash_token: trashToken })
      else await api.moveProjectToTrash(projectId, confirmation)
      onDone(projectId, impact.title)
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : '操作未完成，请重新核对作品状态')
      setImpact(null)
      setConfirmedTitle('')
    } finally {
      submitting.current = false
      setIsBusy(false)
    }
  }

  return <div className="project-trash-backdrop">
    <section ref={dialog} className="project-trash-dialog project-trash-confirm" role="alertdialog" aria-modal="true"
      aria-labelledby="project-trash-confirm-title" aria-describedby="project-trash-confirm-description" tabIndex={-1}>
      <header>
        <div>
          <p className="project-trash-kicker">{permanent ? '永久删除 · 不可撤销' : '作品整理 · 可恢复'}</p>
          <h2 id="project-trash-confirm-title">{permanent ? '彻底删除这部作品？' : '将作品移入回收站？'}</h2>
        </div>
      </header>
      <div className="project-trash-content">
        <h3 className="project-trash-book-title">《{impact?.title ?? title}》</h3>
        <p id="project-trash-confirm-description">{permanent
          ? '正文、历史版本、设定、AI 记录和漫剧内容将从当前书库永久删除，不能通过回收站恢复。'
          : '作品将从书架收起，正文、历史版本、设定和漫剧内容完整保留。恢复后仍是原来的作品。'}</p>
        {error ? <p className="project-trash-error" role="alert">{error}</p> : null}
        {notice ? <p role="status">{notice}</p> : null}
        {!impact && !error ? <p role="status">正在核对作品及关联内容…</p> : null}
        {impact ? <>
          <dl className="project-trash-counts">
            <div><dt>章节（含已删）</dt><dd>{impact.chapter_count.toLocaleString('zh-CN')}</dd></div>
            <div><dt>历史版本</dt><dd>{impact.chapter_version_count.toLocaleString('zh-CN')}</dd></div>
            <div><dt>恢复点</dt><dd>{impact.recovery_point_count.toLocaleString('zh-CN')}</dd></div>
            <div><dt>漫剧项目</dt><dd>{impact.comic_project_count.toLocaleString('zh-CN')}</dd></div>
          </dl>
          {blocked ? <div className="project-trash-error" role="alert">
            <p>暂不能{permanent ? '彻底删除' : '移入回收站'}。{impact.active_job_count > 0 ? `还有 ${impact.active_job_count} 个活动任务，请先处理任务。` : ''}</p>
            {impact.blocker_reasons.length ? <ul>{impact.blocker_reasons.map((reason, index) => <li key={index}>{reason}</li>)}</ul> : null}
          </div> : null}
          {!permanent && impact.legacy_active_job_count > 0 ? <section className="project-trash-legacy" aria-label="遗留生成记录处理">
            <p>其中有 {impact.legacy_active_job_count} 条遗留生成记录尚未结束。</p>
            {isLegacyConfirmationOpen ? <>
              <p role="alert">此操作仅将本地遗留生成记录标记为结束，不改正文或已生成候选；不会中止远端请求，也不会撤销已发生费用。任务中心中的后台任务不会受影响。</p>
              <div className="project-trash-row-actions">
                <button type="button" className="secondary-control" disabled={isBusy} onClick={() => {
                  setIsLegacyConfirmationOpen(false)
                  cancel.current?.focus()
                }}>暂不结束</button>
                <button type="button" className="project-trash-danger" disabled={isBusy}
                  onClick={() => { void interruptLegacy() }}>{isBusy ? '正在结束旧记录…' : '确认结束旧记录'}</button>
              </div>
            </> : <button type="button" disabled={isBusy} onClick={() => {
              setIsLegacyConfirmationOpen(true)
              cancel.current?.focus()
            }}>结束遗留生成记录</button>}
          </section> : null}
          {permanent ? <label className="project-trash-title-input">
            <span>输入完整作品名以确认删除</span>
            <input value={confirmedTitle} autoComplete="off" spellCheck={false} disabled={isBusy}
              aria-label="输入完整作品名以确认删除" onChange={(event) => setConfirmedTitle(event.target.value)} />
            <small>请准确输入：{impact.title}（空格也需一致）</small>
          </label> : null}
        </> : null}
        <p className="project-trash-note">共享拆书、资料和写作配方不会删除。{permanent ? '外部导出文件与数据库备份不在清除范围内。' : '回收站不会自动清空。'}</p>
        {(error || needsFreshPreview || (impact && blocked)) && !isBusy && !isLegacyConfirmationOpen
          ? <button type="button" onClick={reload}>重新核对影响范围</button> : null}
      </div>
      <footer>
        <button className="secondary-control" ref={cancel} type="button" disabled={isBusy} onClick={close}>取消</button>
        <button type="button" className={permanent ? 'project-trash-danger' : 'project-trash-primary'} disabled={!canSubmit}
          onClick={() => { void submit() }}>{isBusy ? '正在处理…' : permanent ? '确认彻底删除' : '确认移入回收站'}</button>
      </footer>
    </section>
  </div>
}
