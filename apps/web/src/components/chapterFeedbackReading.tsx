import type { CanonReadingPreview, CanonReconciliationSnapshot } from '@mozhou/contracts'
import { useEffect, useState } from 'react'

import { api } from '../api'
import { authorMessage } from './chapterFeedbackDrafts'
import { ModelAction } from './ModelAction'

interface ReadingProps {
  snapshot: CanonReconciliationSnapshot
  protectedIds: string[]
  busy: boolean
  running: boolean
  onSending: (sending: boolean) => void
  onUpdate: (snapshot: CanonReconciliationSnapshot) => void
}

function omittedClaims(missing = 0, invalid = 0) {
  if (!missing && !invalid) return ''
  const reasons = [
    missing && `${missing} 条找不到原文依据`,
    invalid && `${invalid} 条内容不完整`,
  ].filter(Boolean)
  return `另有 ${missing + invalid} 条没有采用：${reasons.join('，')}。`
}

function sentence(message: string) {
  const text = message.trim()
  return /[。！？…!?]$/.test(text) ? text : `${text}。`
}

export function ChapterFeedbackReading({ snapshot, protectedIds, busy, running, onSending, onUpdate }: ReadingProps) {
  const { reading, reconciliation, approval } = snapshot
  const { project_id: projectId, chapter_id: chapterId } = approval
  const [preview, setPreview] = useState<CanonReadingPreview | null>(null)
  const [working, setWorking] = useState(false)
  const [error, setError] = useState('')
  const [pollError, setPollError] = useState(false)
  const empty = !snapshot.canon_candidates.some((item) => item.evidence.source !== 'ai' && !item.evidence.uncertain)
  const failed = reading && ['failed', 'interrupted', 'cancelled'].includes(reading.state)

  useEffect(() => {
    if (!running) return
    let active = true
    let timer: number
    async function poll() {
      try {
        const next = await api.getLatestCanonReconciliation(projectId, chapterId)
        if (!active) return
        if (!next) throw new Error()
        setPollError(false)
        onUpdate(next)
        if (!next.reading || !['running', 'queued', 'pause_requested'].includes(next.reading.state)) return
      } catch {
        if (!active) return
        setPollError(true)
      }
      timer = window.setTimeout(poll, document.hidden ? 5000 : 1000)
    }
    timer = window.setTimeout(poll, 700)
    return () => { active = false; window.clearTimeout(timer) }
  }, [running, projectId, chapterId, onUpdate])

  async function prepare() {
    setWorking(true)
    setError('')
    try {
      setPreview(await api.previewCanonReading(projectId, reconciliation.id, reconciliation.revision))
    } catch (caught) {
      setError(authorMessage(caught, '暂时无法预览发送内容，请稍后重试。'))
    } finally {
      setWorking(false)
    }
  }

  async function send() {
    if (!preview || working || busy) return
    setWorking(true)
    onSending(true)
    setError('')
    try {
      const job = await api.submitCanonReading(projectId, reconciliation.id, {
        expected_revision: reconciliation.revision,
        preview_sha256: preview.preview_sha256,
        confirm_external_processing: true,
        reread: preview.has_result,
        protected_ids: protectedIds,
      })
      if (job.state === 'succeeded') {
        const next = await api.getLatestCanonReconciliation(projectId, chapterId)
        if (next) onUpdate(next)
      } else {
        onUpdate({ ...snapshot, reading: job })
      }
    } catch (caught) {
      setError(authorMessage(caught, '通读请求未完成，请重新查看发送内容。'))
    } finally {
      onSending(false)
      setPreview(null)
      setWorking(false)
    }
  }

  async function cancel() {
    if (!reading || working) return
    setWorking(true)
    setError('')
    try {
      await api.cancelJob(reading.id)
      const next = await api.getLatestCanonReconciliation(projectId, chapterId)
      if (next) onUpdate(next)
    } catch (caught) {
      setError(authorMessage(caught, '暂时无法取消，请稍后再试。'))
    } finally {
      setWorking(false)
    }
  }

  return (
    <div className="chapter-feedback-reading">
      {empty && !reading ? <p>本地规则没有找到明确的变化，不代表这一章没有变化。</p> : null}
      {running && reading ? (
        <>
          <p role="status">{reading.state === 'pause_requested' ? '正在取消通读…'
            : reading.state === 'queued' ? '通读任务已排队。' : sentence(authorMessage(reading.current_step, 'AI 正在通读本章…'))}
            可以先离开，回来后继续查看进度和结果。</p>
          {pollError ? <p role="alert">暂时读不到进度，正在重试。</p> : null}
          <div className="chapter-feedback-tools">
            <button type="button" disabled={working || reading.state === 'pause_requested'} onClick={cancel}>取消通读</button>
          </div>
        </>
      ) : (
        <>
          {reading?.state === 'succeeded' ? (
            <p role="status">
              {sentence(authorMessage(reading.current_step, '通读完成。'))}
              {omittedClaims(reading.missing_evidence, reading.invalid_payloads)}
            </p>
          ) : null}
          {failed ? <p role="status">{reading.state === 'cancelled' ? '已取消通读。' : sentence(authorMessage(reading.error_message, '通读中断，请重试。'))}本地候选已保留。</p> : null}
          {preview ? (
            <section aria-label="确认通读发送内容" className="chapter-feedback-confirm">
              <strong>确认发送给 AI 的内容</strong>
              <p>将发送本章定稿正文（{preview.character_count.toLocaleString()} 字），以及已登记的人物和资源（{preview.entity_count} 项）、伏笔（{preview.thread_count} 条）的名称与当前状态。</p>
              <p>审校线路为 {preview.profile_name}，模型为 {preview.model}。</p>
              <p>{preview.estimated_cost_microusd === null
                ? '未配置价格，无法估算'
                : `预估费用约 ${(preview.estimated_cost_microusd / 1_000_000).toLocaleString('zh-CN', { maximumFractionDigits: 6 })} 美元`}</p>
              <p>{preview.has_result ? '相同内容已有结果，重新通读会再次调用模型，可能再次收费。' : null}只补充候选，接受并提交后才写入正式设定。</p>
              <div className="chapter-feedback-tools">
                <button type="button" className="state-primary" disabled={busy || working} onClick={send}>
                  {preview.has_result ? '重新通读' : '确认发送并通读'}
                </button>
                <button type="button" disabled={working} onClick={() => setPreview(null)}>暂不发送</button>
              </div>
            </section>
          ) : (
            <div className="chapter-feedback-tools">
              <ModelAction task="review" disabled={busy || working} onClick={prepare}
                className={!snapshot.canon_candidates.length ? 'state-primary' : undefined}>
                {failed ? '重试通读' : reading?.state === 'succeeded' ? '重新通读' : '让 AI 通读本章，补充事实'}
              </ModelAction>
            </div>
          )}
        </>
      )}
      {error ? <p role="alert">{error}</p> : null}
    </div>
  )
}
