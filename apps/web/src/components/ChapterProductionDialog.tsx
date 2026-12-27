import { formatCost, jobLabel, reviewDimensions } from './authorLabels'
import type {
  Chapter,
  ChapterDraftCandidate,
  ChapterOutlineCandidate,
  ChapterProductionOutboundPreview,
  ChapterProductionSnapshot,
  ContextPacket,
  GenerateChapterDraftInput,
  GenerateChapterOutlineInput,
  Job,
  Project,
  RegenerateChapterSelectionInput,
  ReviewChapterCandidateInput,
} from '@mozhou/contracts'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { ApiError, aiCredentialStore, api } from '../api'
import { publishAiStatus, useAiStatus } from '../hooks/useAiStatus'
import { useDialogFocus } from '../hooks/useDialogFocus'
import { useUnsavedChangesGuard, type NavigationGuard } from '../useUnsavedChangesGuard'
import { ModelAction } from './ModelAction'
import { changedTextRange, toApiTextRange, toUtf16Offset } from '../textCoordinates'
import {
  ChapterProductionWorkbench,
  type AdoptChapterCandidateRequest,
  type ChapterProductionCandidate,
  type ChapterProductionOutline,
  type ChapterProductionPreflight,
  type LockChangeRequest,
  type MergeCandidatesRequest,
  type SaveCandidateRequest,
  type SelectionInstructionRequest,
  type UndoRequest,
} from './ChapterProductionWorkbench'

interface ChapterProductionDialogProps {
  project: Project
  chapter: Chapter
  initialFocus?: 'outline' | 'candidate'
  onClose: () => void
  onReturnToEditor?: () => void
  onOpenReview?: () => void
  onChapterChanged: (chapter: Chapter) => void
  onOpenTaskCenter: () => void
  onNavigationGuardChanged?: (guard: NavigationGuard | null) => void
}

type PendingAction =
  | { kind: 'outline'; input: GenerateChapterOutlineInput }
  | { kind: 'draft'; input: GenerateChapterDraftInput }
  | { kind: 'rewrite'; candidateId: string; input: RegenerateChapterSelectionInput }
  | { kind: 'review'; candidateId: string; input: ReviewChapterCandidateInput }

const productionTasks = {
  outline: 'chapter_brief', draft: 'chapter_draft', rewrite: 'chapter_draft', review: 'review',
} as const

interface PendingPreview {
  action: PendingAction
  preview: ChapterProductionOutboundPreview
}

const contentLabels: Record<string, string> = {
  security_boundary: '安全规则', writing_pattern_profile: '写作配方', author_intent: '创作意图',
  project_anchor: '作品设定', current_chapter: '本章资料', canonical_fact: '正式事实',
  story_entity: '人物与资源', story_thread: '伏笔', recent_chapter_excerpt: '近期章节片段',
  distant_chapter_summary: '前文摘要', timeline_event: '时间线', future_knowledge: '未来知识',
  reality_source: '现实资料', approved_blueprint: '已确认蓝图', book_blueprint: '整书蓝图',
  rolling_chapter_plan: '后续章节计划', canon_record: '故事事实', author_preference: '作者偏好',
}

function contentLabel(kind: string) {
  return contentLabels[kind] ?? (/^[\u4e00-\u9fff].{0,30}$/.test(kind) ? kind : '其他创作资料')
}

function OutboundManifest({ preview }: { preview: ChapterProductionOutboundPreview }) {
  const [packet, setPacket] = useState<ContextPacket | null>(null)
  const [failed, setFailed] = useState(false)
  async function load() {
    setFailed(false)
    try {
      const result = await api.getContextPacket(preview.context_packet_id)
      if (result.id !== preview.context_packet_id || result.packet_sha256 !== preview.context_packet_sha256) {
        throw new Error('发送内容已更新')
      }
      setPacket(result)
    } catch {
      setFailed(true)
    }
  }
  return (
    <details className="chapter-outbound-manifest" onToggle={(event) => {
      if (event.currentTarget.open && !packet) void load()
    }}>
      <summary>查看完整发送内容</summary>
      <div>
        <p>{preview.content_scope.replace('revision', '版本')}</p>
        <p>包含：{preview.data_types.map(contentLabel).join('、')}</p>
        {failed ? (
          <p role="alert">无法读取本次发送内容，请重新预览或<button type="button" onClick={load}>重试读取</button></p>
        ) : packet ? <pre>{packet.rendered_context}</pre> : <p role="status">正在读取发送内容…</p>}
      </div>
    </details>
  )
}

const activeJobStates = new Set(['queued', 'running', 'pause_requested'])
const retryableJobStates = new Set(['failed', 'interrupted', 'cancelled'])

const outlineFieldMeta: Array<{
  key: keyof ChapterProductionOutline
  apiKey: 'reader_promise' | 'opening_hook' | 'state_change' | 'emotional_payoff' | 'ending_cliffhanger'
  label: string
}> = [
  { key: 'readerPromise', apiKey: 'reader_promise', label: '读者承诺' },
  { key: 'openingHook', apiKey: 'opening_hook', label: '开篇钩子' },
  { key: 'stateChange', apiKey: 'state_change', label: '状态变化' },
  { key: 'emotionalPayoff', apiKey: 'emotional_payoff', label: '情绪回报' },
  { key: 'endingCliffhanger', apiKey: 'ending_cliffhanger', label: '章尾悬念' },
]

function idempotencyKey(prefix: string): string {
  if (typeof crypto !== 'undefined' && 'randomUUID' in crypto) return `${prefix}:${crypto.randomUUID()}`
  return `${prefix}:${Date.now()}:${Math.random().toString(16).slice(2)}`
}

async function sha256Text(value: string): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(value))
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join('')
}

function viewOutline(chapter: Chapter, outline: ChapterOutlineCandidate | null): ChapterProductionOutline {
  const content = outline?.current_version.content
  return {
    readerPromise: content?.reader_promise ?? chapter.reader_promise ?? '',
    openingHook: content?.opening_hook ?? chapter.opening_hook ?? '',
    stateChange: content?.state_change ?? chapter.state_change ?? '',
    emotionalPayoff: content?.emotional_payoff ?? chapter.emotional_payoff ?? '',
    endingCliffhanger: content?.ending_cliffhanger ?? chapter.ending_cliffhanger ?? '',
  }
}

function apiOutline(
  chapter: Chapter,
  current: ChapterOutlineCandidate,
  outline: ChapterProductionOutline,
) {
  return {
    ...current.current_version.content,
    title: current.current_version.content.title || chapter.title,
    reader_promise: outline.readerPromise,
    opening_hook: outline.openingHook,
    state_change: outline.stateChange,
    emotional_payoff: outline.emotionalPayoff,
    ending_cliffhanger: outline.endingCliffhanger,
  }
}

function currentOutline(snapshot: ChapterProductionSnapshot | null): ChapterOutlineCandidate | null {
  if (!snapshot) return null
  return snapshot.outlines.find(
    (outline) => outline.id === snapshot.production.current_outline_candidate_id,
  ) ?? snapshot.outlines.at(-1) ?? null
}

function viewPreflight(
  outline: ChapterProductionOutline,
  outlineCandidate: ChapterOutlineCandidate | null,
  snapshot: ChapterProductionSnapshot | null,
): ChapterProductionPreflight {
  if (!outlineCandidate) {
    return {
      state: 'ready',
      checks: outlineFieldMeta.map(({ key, label }) => ({
        id: key,
        label,
        state: outline[key].trim() ? 'passed' : 'warning',
        detail: outline[key].trim() ? '已有正式章纲，AI 会将它作为起草参考。' : '由 AI 先提出章纲候选，再由作者调整。',
      })),
      blockingReasons: [],
    }
  }

  const content = outlineCandidate.current_version.content
  const latest = snapshot?.preflight_checks.find((check) => (
    check.outline_candidate_id === outlineCandidate.id
    && check.outline_revision === outlineCandidate.current_version.revision
    && check.outline_content_sha256 === outlineCandidate.current_version.content_sha256
  ))
  const missing = outlineFieldMeta
    .filter(({ apiKey }) => !content[apiKey].trim())
    .map(({ label }) => label)
  return {
    state: missing.length > 0 ? 'blocked' : 'ready',
    checks: outlineFieldMeta.map(({ key, apiKey, label }) => {
      const passed = Boolean(content[apiKey].trim())
      return {
        id: key,
        label,
        state: passed ? 'passed' : 'blocked',
        detail: passed
          ? latest?.passed ? '已通过当前章纲版本的写前检查。' : '生成前会再由本地服务校验。'
          : `请先补全${label}，正文模型不会被调用。`,
      }
    }),
    blockingReasons: missing.map((label) => `请先补全${label}`),
  }
}

function viewCandidates(snapshot: ChapterProductionSnapshot | null): ChapterProductionCandidate[] {
  if (!snapshot) return []
  return snapshot.candidates.map((candidate) => {
    const review = snapshot.reviews.find((item) => (
      item.candidate_id === candidate.id
      && item.candidate_version_id === candidate.current_version.id
      && item.candidate_revision === candidate.current_version.revision
      && item.candidate_content_sha256 === candidate.current_version.content_sha256
    ))
    return {
      id: candidate.id,
      label: candidate.label,
      revision: candidate.current_version.revision,
      versionId: candidate.current_version.id,
      contentSha256: candidate.current_version.content_sha256,
      basedOnChapterRevision: snapshot.production.base_chapter_revision,
      hasBoundOutline: Boolean(candidate.source_outline_version_id),
      text: candidate.current_version.content,
      state: candidate.state === 'available' ? 'candidate' : candidate.state,
      reviewed: Boolean(review),
      reviewId: review?.id,
      reviewItems: review?.findings.map((finding) => ({
        dimension: reviewDimensions[finding.dimension] ?? '未知状态',
        state: finding.severity === 'critical' ? 'blocked' : finding.severity === 'warning' ? 'warning' : 'passed',
        summary: finding.summary,
        suggestion: finding.suggestion,
      })) ?? [],
      lockedRanges: candidate.locks.map((lock) => ({
        id: lock.id,
        start: toUtf16Offset(candidate.current_version.content, lock.start_char),
        end: toUtf16Offset(candidate.current_version.content, lock.end_char),
      })),
    }
  })
}

function productionError(caught: unknown): string {
  if (!(caught instanceof ApiError)) {
    return caught instanceof Error ? caught.message : '单章生产操作失败。'
  }
  const labels: Record<string, string> = {
    bound_outline_incomplete: '绑定章纲还有空项，请查看绑定章纲并补齐，或取消同时补全。',
    bound_outline_field_too_long: '绑定章纲有内容超过 300 字，请查看绑定章纲并精简，或取消同时补全。',
    bound_outline_author_overwrite: '正式章纲已有内容，请重新核对，已有内容不会覆盖。',
    chapter_changed: '正式正文已变更；候选编辑已保留，请刷新后重新检查。',
    production_chapter_changed: '本轮生产基于旧正文，不能写入当前版本。',
    candidate_changed: '候选已在其他位置更新，当前编辑已保留，请刷新对照。',
    outline_changed: '章纲候选已更新，请刷新后继续。',
    preflight_not_passed: '写前检查未通过，正文模型没有被调用。',
    external_processing_not_confirmed: '请先确认把预览中的内容发送给当前模型线路。',
    unknown_cost_not_confirmed: '当前线路费用未知，需要作者额外确认。',
    estimated_cost_exceeds_limit: '最新估算超过你已确认的费用上限，请重新预览。',
    creative_context_changed: '创作上下文已变化，请重新预览外发内容。',
    writing_pattern_profile_required: '缺少已启用的写作模式，请先完成写作配方。',
    writing_pattern_profile_stale: '写作配方已更新，请重新检查本章上下文。',
    writing_pattern_profile_over_limit: '当前写作配方过长，请精简后再生成。',
    required_context_over_budget: '必需的创作上下文超出预算，请提高上下文预算。',
  }
  return caught.code ? labels[caught.code] ?? caught.message : caught.message
}

async function withProductionError<T>(action: () => Promise<T>): Promise<T> {
  try {
    return await action()
  } catch (caught) {
    throw new Error(productionError(caught), { cause: caught })
  }
}

export function ChapterProductionDialog({
  project,
  chapter,
  initialFocus,
  onClose,
  onReturnToEditor,
  onOpenReview,
  onChapterChanged,
  onOpenTaskCenter,
  onNavigationGuardChanged,
}: ChapterProductionDialogProps) {
  const [adopted, setAdopted] = useState<Chapter | null>(null)
  const successRef = useRef<HTMLHeadingElement>(null)
  const [snapshot, setSnapshot] = useState<ChapterProductionSnapshot | null>(null)
  const [outlineDraft, setOutlineDraft] = useState<ChapterProductionOutline>(() => viewOutline(chapter, null))
  const [authorIntent, setAuthorIntent] = useState('')
  const [tokenBudget, setTokenBudget] = useState(24_000)
  const [pending, setPending] = useState<PendingPreview | null>(null)
  const [unknownCostConfirmed, setUnknownCostConfirmed] = useState(false)
  const [activeJob, setActiveJob] = useState<Job | null>(null)
  const [loading, setLoading] = useState(true)
  const [busyAction, setBusyAction] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [recoveryText, setRecoveryText] = useState<string | null>(null)
  const [editing, setEditing] = useState({ dirty: false, busy: false })
  const handleEditingStateChanged = useCallback((dirty: boolean, busy: boolean) => {
    setEditing((current) => current.dirty === dirty && current.busy === busy ? current : { dirty, busy })
  }, [])
  const guardNavigation = useUnsavedChangesGuard({
    dirty: editing.dirty || Boolean(authorIntent.trim()) || Boolean(recoveryText),
    busy: editing.busy || Boolean(busyAction),
    label: '候选工作台',
    onNavigationGuardChanged,
  })
  const requestClose = useCallback(async () => {
    if (await guardNavigation()) onClose()
  }, [guardNavigation, onClose])
  const closeRef = useRef<HTMLButtonElement>(null)
  const dialogRef = useRef<HTMLElement>(null)
  const previewTitleRef = useRef<HTMLHeadingElement>(null)
  const decisionKeys = useRef(new Map<string, string>())
  const firstOutlineButton = useRef<HTMLButtonElement>(null)
  const modelStatusKnown = useAiStatus() !== undefined

  const productionId = snapshot?.production.id ?? null
  const outlineCandidate = useMemo(() => currentOutline(snapshot), [snapshot])
  const candidates = useMemo(() => viewCandidates(snapshot), [snapshot])
  const isGenerating = Boolean(activeJobStates.has(activeJob?.state ?? '') || pending || busyAction)
  const needsOutline = Boolean(snapshot && !outlineCandidate && !candidates.length)
  const preflight = useMemo(
    () => viewPreflight(outlineDraft, outlineCandidate, snapshot),
    [outlineCandidate, outlineDraft, snapshot],
  )
  const hasConflict = Boolean(
    !adopted && snapshot
    && !['adopted', 'rejected'].includes(snapshot.production.state)
    && snapshot.production.base_chapter_revision !== chapter.revision,
  )

  const refreshSnapshot = useCallback(async (id: string) => {
    const next = await api.getChapterProduction(id)
    setSnapshot(next)
    const nextOutline = currentOutline(next)
    if (nextOutline) setOutlineDraft(viewOutline(chapter, nextOutline))
    return next
  }, [chapter])

  useEffect(() => {
    if (adopted) {
      successRef.current?.focus()
      return
    }
    let stopped = false
    async function load() {
      setLoading(true)
      setError(null)
      const digestPromise = sha256Text(chapter.content)
      const productionPromise = api.getCurrentChapterProduction(project.id, chapter.id)
        .catch((caught: unknown) => {
          if (caught instanceof ApiError && caught.status === 404) return null
          throw caught
        })
      try {
        const [digest, restored] = await Promise.all([digestPromise, productionPromise])
        const canSeed = restored?.production.state === 'created'
          && !restored.outlines.length
          && restored.production.base_chapter_revision === chapter.revision
          && outlineFieldMeta.every(({ apiKey }) => chapter[apiKey]?.trim())
        const next = !restored || canSeed
          ? await api.createChapterProduction(project.id, chapter.id, {
            expected_chapter_revision: chapter.revision,
            expected_chapter_content_sha256: digest,
          })
          : restored
        const recoverable = await api.getChapterProductionRecoverableJob(next.production.id)
        if (stopped) return
        setSnapshot(next)
        setOutlineDraft(viewOutline(chapter, currentOutline(next)))
        setActiveJob(recoverable ?? null)
      } catch (caught) {
        if (!stopped) setError(productionError(caught))
      } finally {
        if (!stopped) setLoading(false)
      }
    }
    void load()
    return () => { stopped = true }
  }, [adopted, chapter, project.id])

  useEffect(() => {
    // The button stays disabled until the model status is known.
    if (!loading && modelStatusKnown && needsOutline && initialFocus) firstOutlineButton.current?.focus()
  }, [initialFocus, loading, modelStatusKnown, needsOutline])

  useDialogFocus(dialogRef, () => {
    if (busyAction || editing.busy) return
    if (pending) {
      setPending(null)
      closeRef.current?.focus()
    } else {
      void requestClose()
    }
  }, closeRef)

  useEffect(() => {
    const previousBodyOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => { document.body.style.overflow = previousBodyOverflow }
  }, [])

  useEffect(() => {
    if (!pending || previewTitleRef.current?.closest('[inert]')) return
    previewTitleRef.current?.focus({ preventScroll: true })
    previewTitleRef.current?.closest('section')?.scrollIntoView?.({ block: 'start' })
  }, [pending])

  const activeJobId = activeJob?.id ?? null
  const activeJobState = activeJob?.state ?? null

  useEffect(() => {
    if (!activeJobId || !activeJobState || !activeJobStates.has(activeJobState) || !productionId) return undefined
    const jobId = activeJobId
    const currentProductionId = productionId
    let stopped = false
    let timer: number | undefined
    async function poll() {
      let finished = false
      try {
        const job = await api.getJob(jobId)
        if (stopped) return
        if (job.state === 'succeeded') {
          finished = true
          if (job.workflow === 'chapter_production_outline') {
            await api.getChapterProductionOutlineJobResult(currentProductionId, job.id)
          } else if (job.workflow === 'chapter_production_draft') {
            await api.getChapterProductionDraftJobResult(currentProductionId, job.id)
          } else {
            const completed = await refreshSnapshot(currentProductionId)
            if (job.workflow === 'chapter_production_rewrite') {
              const candidate = completed.candidates.find((item) => item.current_version.source_job_id === job.id)
              if (!candidate) throw new Error('改写任务已完成，但尚未找到对应候选版本。')
              await api.getChapterProductionRewriteJobResult(currentProductionId, candidate.id, job.id)
            } else if (job.workflow === 'chapter_production_review') {
              const review = completed.reviews.find((item) => item.source_job_id === job.id)
              if (!review) throw new Error('审校任务已完成，但尚未找到对应审校结果。')
              await api.getChapterProductionCandidateReviewJobResult(currentProductionId, review.candidate_id, job.id)
            }
          }
          if (stopped) return
          await refreshSnapshot(currentProductionId)
          if (!stopped) {
            setActiveJob(null)
            setNotice('任务已完成，结果已进入候选区。')
          }
          return
        }
        setActiveJob(job)
        if (retryableJobStates.has(job.state)) {
          setNotice(null)
          setError(job.error_message ?? (job.state === 'cancelled' ? null : '生成任务已中断，可从断点继续。'))
          return
        }
        timer = window.setTimeout(poll, 700)
      } catch (caught) {
        if (!stopped) {
          if (finished) setActiveJob(null)
          setError(productionError(caught))
        }
      }
    }
    void poll()
    return () => {
      stopped = true
      if (timer !== undefined) window.clearTimeout(timer)
    }
  }, [activeJobId, activeJobState, productionId, refreshSnapshot])

  function replaceOutline(updated: ChapterOutlineCandidate) {
    setSnapshot((current) => current ? {
      ...current,
      outlines: current.outlines.some((item) => item.id === updated.id)
        ? current.outlines.map((item) => item.id === updated.id ? updated : item)
        : [...current.outlines, updated],
    } : current)
    setOutlineDraft(viewOutline(chapter, updated))
  }

  function replaceCandidate(updated: ChapterDraftCandidate) {
    setSnapshot((current) => current ? {
      ...current,
      candidates: current.candidates.some((item) => item.id === updated.id)
        ? current.candidates.map((item) => item.id === updated.id ? updated : item)
        : [...current.candidates, updated],
    } : current)
  }

  async function saveOutline(nextOutline: ChapterProductionOutline) {
    if (!productionId || !outlineCandidate) throw new Error('先生成一份章纲候选，再保存作者调整。')
    const updated = await api.updateChapterProductionOutline(productionId, outlineCandidate.id, {
      expected_outline_revision: outlineCandidate.current_version.revision,
      expected_outline_content_sha256: outlineCandidate.current_version.content_sha256,
      content: apiOutline(chapter, outlineCandidate, nextOutline),
    })
    replaceOutline(updated)
    return updated
  }

  async function prepareOutline() {
    if (!snapshot || !productionId || hasConflict || isGenerating || editing.busy || editing.dirty) return
    setBusyAction('preview-outline')
    setError(null)
    setNotice(null)
    try {
      const input: GenerateChapterOutlineInput = {
        author_intent: authorIntent.trim(),
        token_budget: Math.min(tokenBudget, 8_000),
        // The job key includes the label. Retries reuse it until a new outline arrives.
        label: outlineCandidate ? `AI 章纲 ${snapshot.outlines.length + 1}` : 'AI 章纲',
      }
      setPending({ action: { kind: 'outline', input }, preview: await api.previewChapterProductionOutline(productionId, input) })
      setUnknownCostConfirmed(false)
    } catch (caught) {
      setError(productionError(caught))
    } finally {
      setBusyAction(null)
    }
  }

  async function prepareGeneration() {
    if (!productionId || !outlineCandidate) throw new Error('请先拟定本章章纲。')
    setError(null)
    setNotice(null)
    const desired = apiOutline(chapter, outlineCandidate, outlineDraft)
    const savedContent = outlineCandidate.current_version.content
    let usableOutline = outlineCandidate
    if (JSON.stringify(desired) !== JSON.stringify(savedContent)) {
      usableOutline = await saveOutline(outlineDraft)
    }
    const guard = {
      outline_candidate_id: usableOutline.id,
      expected_outline_revision: usableOutline.current_version.revision,
      expected_outline_content_sha256: usableOutline.current_version.content_sha256,
    }
    const check = await api.checkChapterProductionPreflight(productionId, usableOutline.id, guard)
    setSnapshot((current) => current ? {
      ...current,
      preflight_checks: [check, ...current.preflight_checks.filter((item) => item.id !== check.id)],
    } : current)
    if (!check.passed) throw new Error('写前检查未通过，正文模型没有被调用。')
    const input: GenerateChapterDraftInput = {
      ...guard,
      author_intent: authorIntent.trim(),
      token_budget: tokenBudget,
      label: `AI 正文候选 ${(snapshot?.candidates.length ?? 0) + 1}`,
    }
    setPending({ action: { kind: 'draft', input }, preview: await api.previewChapterProductionDraft(productionId, input) })
    setUnknownCostConfirmed(false)
  }

  async function confirmPreview() {
    if (!pending || !productionId || busyAction) return
    if (pending.preview.estimated_cost_microusd === null && !unknownCostConfirmed) return
    setBusyAction('confirm-preview')
    setError(null)
    try {
      const status = await api.getAiStatus()
      const route = status.task_routes?.[productionTasks[pending.action.kind]] ?? status
      if (pending.preview.profile_id && (!route.configured || pending.preview.profile_id !== route.profile_id)) {
        await aiCredentialStore.activateSaved(pending.preview.profile_id)
        publishAiStatus(await api.getAiStatus())
      }
      const confirmation = {
        context_packet_id: pending.preview.context_packet_id,
        context_packet_sha256: pending.preview.context_packet_sha256,
        confirm_external_processing: true,
        confirm_unknown_cost: pending.preview.estimated_cost_microusd === null,
        max_estimated_cost_microusd: pending.preview.estimated_cost_microusd,
      }
      let job: Job
      if (pending.action.kind === 'outline') {
        job = await api.startChapterProductionOutlineJob(productionId, {
          ...pending.action.input, ...confirmation,
        })
      } else if (pending.action.kind === 'draft') {
        job = await api.startChapterProductionDraftJob(productionId, {
          ...pending.action.input, ...confirmation,
        })
      } else if (pending.action.kind === 'rewrite') {
        job = await api.startChapterProductionRewriteJob(
          productionId,
          pending.action.candidateId,
          { ...pending.action.input, ...confirmation },
        )
      } else {
        job = await api.startChapterProductionCandidateReviewJob(
          productionId,
          pending.action.candidateId,
          { ...pending.action.input, ...confirmation },
        )
      }
      setActiveJob(job)
      setPending(null)
      setNotice(null)
    } catch (caught) {
      setError(productionError(caught))
    } finally {
      setBusyAction(null)
    }
  }

  async function persistCandidateText(request: SaveCandidateRequest): Promise<ChapterDraftCandidate> {
    if (!productionId || !snapshot) throw new Error('候选状态尚未准备完成。')
    const candidate = snapshot.candidates.find((item) => item.id === request.candidateId)
    if (!candidate) throw new Error('候选已不在当前生产轮次。')
    const edit = changedTextRange(candidate.current_version.content, request.authorText)
    if (!edit) return candidate
    const selected = candidate.current_version.content.slice(edit.start, edit.end)
    const updated = await api.editChapterProductionCandidate(productionId, candidate.id, {
      expected_candidate_revision: candidate.current_version.revision,
      expected_candidate_content_sha256: candidate.current_version.content_sha256,
      selection: {
        ...toApiTextRange(candidate.current_version.content, edit),
        selected_text_sha256: await sha256Text(selected),
      },
      replacement: edit.replacement,
    })
    replaceCandidate(updated)
    return updated
  }

  async function prepareRewrite(request: SelectionInstructionRequest) {
    if (!productionId) throw new Error('候选状态尚未准备完成。')
    const saved = await persistCandidateText({
      candidateId: request.candidateId,
      candidateRevision: request.candidateRevision,
      baseText: '',
      authorText: request.currentText,
      lockedRanges: request.lockedRanges,
    })
    const selectedText = saved.current_version.content.slice(request.selection.start, request.selection.end)
    const input: RegenerateChapterSelectionInput = {
      expected_candidate_revision: saved.current_version.revision,
      expected_candidate_content_sha256: saved.current_version.content_sha256,
      selection: {
        ...toApiTextRange(saved.current_version.content, request.selection),
        selected_text_sha256: await sha256Text(selectedText),
      },
      intent: 'custom',
      custom_instruction: request.instruction,
      token_budget: Math.min(tokenBudget, 8_000),
    }
    const preview = await api.previewChapterProductionRewrite(productionId, saved.id, input)
    setPending({ action: { kind: 'rewrite', candidateId: saved.id, input }, preview })
    setUnknownCostConfirmed(false)
  }

  async function lockSelection(request: LockChangeRequest) {
    if (!productionId || !snapshot) throw new Error('候选状态尚未准备完成。')
    const candidate = snapshot.candidates.find((item) => item.id === request.candidateId)
    if (!candidate) throw new Error('候选已不在当前生产轮次。')
    const selected = candidate.current_version.content.slice(request.range.start, request.range.end)
    await api.lockChapterProductionSelection(productionId, candidate.id, {
      expected_candidate_revision: candidate.current_version.revision,
      expected_candidate_content_sha256: candidate.current_version.content_sha256,
      selection: {
        ...toApiTextRange(candidate.current_version.content, request.range),
        selected_text_sha256: await sha256Text(selected),
      },
    })
    await refreshSnapshot(productionId)
  }

  async function unlockSelection(request: LockChangeRequest & { lockId?: string }) {
    if (!productionId || !snapshot || !request.lockId) throw new Error('该锁定尚未同步，请刷新后重试。')
    const candidate = snapshot.candidates.find((item) => item.id === request.candidateId)
    if (!candidate) throw new Error('候选已不在当前生产轮次。')
    await api.unlockChapterProductionSelection(productionId, candidate.id, request.lockId, {
      expected_candidate_revision: candidate.current_version.revision,
      expected_candidate_content_sha256: candidate.current_version.content_sha256,
    })
    await refreshSnapshot(productionId)
  }

  async function undoCandidate(request: UndoRequest) {
    if (!productionId || !snapshot) throw new Error('候选状态尚未准备完成。')
    const candidate = snapshot.candidates.find((item) => item.id === request.candidateId)
    if (!candidate) throw new Error('候选已不在当前生产轮次。')
    replaceCandidate(await api.undoChapterProductionCandidate(productionId, candidate.id, {
      expected_candidate_revision: candidate.current_version.revision,
      expected_candidate_content_sha256: candidate.current_version.content_sha256,
      target_version_id: null,
    }))
  }

  async function mergeCandidates(request: MergeCandidatesRequest) {
    if (!productionId || !snapshot) throw new Error('候选状态尚未准备完成。')
    if (request.fragments.length < 2 || new Set(request.fragments.map((item) => item.candidateId)).size !== request.fragments.length) {
      throw new Error('至少选择两份不同候选中的片段才能拼接。')
    }
    const sources = await Promise.all(request.fragments.map(async (fragment) => {
      const candidate = snapshot.candidates.find((item) => item.id === fragment.candidateId)
      if (!candidate || candidate.state !== 'available'
        || candidate.current_version.revision !== fragment.candidateRevision
        || candidate.current_version.id !== fragment.versionId
        || candidate.current_version.content_sha256 !== fragment.contentSha256) {
        throw new Error('拼接来源版本已变化，请重新选取片段。')
      }
      const selected = candidate.current_version.content.slice(fragment.selection.start, fragment.selection.end)
      if (!selected.trim() || selected !== fragment.selection.selectedText) {
        throw new Error('拼接片段与当前候选不一致，请重新选择。')
      }
      return {
        candidate_id: candidate.id, candidate_version_id: candidate.current_version.id,
        candidate_revision: candidate.current_version.revision,
        candidate_content_sha256: candidate.current_version.content_sha256,
        ...toApiTextRange(candidate.current_version.content, fragment.selection),
        selected_text_sha256: await sha256Text(selected),
      }
    }))
    const merged = await api.mergeChapterProductionCandidates(productionId, {
      sources,
      label: '作者片段拼接候选',
      separator: '\n\n',
    })
    replaceCandidate(merged)
  }

  async function prepareReview(request: UndoRequest) {
    if (!productionId || !snapshot) throw new Error('候选状态尚未准备完成。')
    const candidate = snapshot.candidates.find((item) => item.id === request.candidateId)
    if (!candidate) throw new Error('候选已不在当前生产轮次。')
    const input: ReviewChapterCandidateInput = {
      expected_candidate_revision: candidate.current_version.revision,
      expected_candidate_content_sha256: candidate.current_version.content_sha256,
      token_budget: 16_000,
    }
    setPending({
      action: { kind: 'review', candidateId: candidate.id, input },
      preview: await api.previewChapterProductionCandidateReview(productionId, candidate.id, input),
    })
    setUnknownCostConfirmed(false)
  }

  function stableDecisionKey(identity: string): string {
    const existing = decisionKeys.current.get(identity)
    if (existing) return existing
    const next = idempotencyKey('chapter-production')
    decisionKeys.current.set(identity, next)
    return next
  }

  async function adoptCandidate(request: AdoptChapterCandidateRequest) {
    if (!productionId || !snapshot) throw new Error('候选状态尚未准备完成。')
    const candidate = await persistCandidateText({
      candidateId: request.candidateId,
      candidateRevision: request.candidateRevision,
      baseText: '',
      authorText: request.authorText,
      lockedRanges: request.lockedRanges,
    })
    const chapterDigest = await sha256Text(chapter.content)
    const candidateSelection = request.candidateSelection ? {
      ...toApiTextRange(candidate.current_version.content, request.candidateSelection),
      selected_text_sha256: await sha256Text(request.candidateSelection.selectedText),
    } : null
    const chapterSelection = request.chapterSelection ? {
      ...toApiTextRange(chapter.content, request.chapterSelection),
      selected_text_sha256: await sha256Text(request.chapterSelection.selectedText),
    } : null
    const identity = `${candidate.id}:${candidate.current_version.revision}:${chapter.revision}:${request.mode}:${Boolean(request.adoptBoundOutline)}:${JSON.stringify(request.authorBoundOutlineFill ?? null)}`
    await api.adoptChapterProductionCandidate(productionId, candidate.id, {
      expected_candidate_revision: candidate.current_version.revision,
      expected_candidate_content_sha256: candidate.current_version.content_sha256,
      expected_chapter_revision: chapter.revision,
      expected_chapter_content_sha256: chapterDigest,
      mode: request.mode,
      adopt_bound_outline: Boolean(request.adoptBoundOutline),
      ...(request.authorBoundOutlineFill ? { author_bound_outline_fill: request.authorBoundOutlineFill } : {}),
      candidate_selection: candidateSelection,
      chapter_selection: chapterSelection,
      idempotency_key: stableDecisionKey(identity),
    })
    const updatedChapter = await api.getChapter(chapter.id)
    setAdopted(updatedChapter)
    setPending(null)
    setAuthorIntent('')
    setNotice(null)
    setError(null)
    onChapterChanged(updatedChapter)
  }

  async function afterAdoption(action: () => void) {
    if (await guardNavigation()) action()
  }

  function nextRound() {
    setSnapshot(null)
    setLoading(true)
    setAdopted(null)
    setEditing({ dirty: false, busy: false })
    setRecoveryText(null)
  }

  async function previewBoundOutline(candidateId: string) {
    if (!snapshot || !productionId) throw new Error('候选状态尚未准备完成。')
    const candidate = snapshot.candidates.find((item) => item.id === candidateId)
    if (!candidate) throw new Error('候选已不在当前生产轮次。')
    const version = await api.getChapterCandidateBoundOutline(productionId, candidateId)
    if (version.id !== candidate.source_outline_version_id
      || version.candidate_id !== candidate.source_outline_candidate_id
      || version.revision !== candidate.source_outline_revision
      || version.content_sha256 !== candidate.source_outline_content_sha256) {
      throw new Error('绑定章纲版本不一致，请刷新后再确认。')
    }
    return {
      versionId: version.id,
      revision: version.revision,
      fields: outlineFieldMeta.map(({ apiKey, label }) => ({
        key: apiKey, label, currentText: chapter[apiKey] ?? '', sourceText: version.content[apiKey],
      })),
    }
  }

  async function rejectCandidate(request: { candidateId: string; reason: string }) {
    if (!productionId || !snapshot) throw new Error('候选状态尚未准备完成。')
    const candidate = snapshot.candidates.find((item) => item.id === request.candidateId)
    if (!candidate) throw new Error('候选已不在当前生产轮次。')
    await api.rejectChapterProductionCandidate(productionId, candidate.id, {
      expected_candidate_revision: candidate.current_version.revision,
      expected_candidate_content_sha256: candidate.current_version.content_sha256,
      reason: request.reason,
      idempotency_key: stableDecisionKey(`${candidate.id}:${candidate.current_version.revision}:reject`),
    })
    await refreshSnapshot(productionId)
    setNotice('拒绝决定已记录，正式正文没有改变。')
  }

  async function recoverConflict(request: {
    authorText: string; recoveryCopies?: Array<{ label: string; text: string }>
  }) {
    if (!snapshot || busyAction) return
    setBusyAction('restart')
    setError(null)
    try {
      const latest = await api.getChapter(chapter.id)
      const next = await api.restartChapterProduction(snapshot.production.id, {
        expected_production_revision: snapshot.production.revision,
        expected_chapter_revision: latest.revision,
        expected_chapter_content_sha256: await sha256Text(latest.content),
      })
      const recovery = (request.recoveryCopies?.length ?? 0) > 1
        ? request.recoveryCopies!.map((copy) => `【${copy.label}】\n${copy.text}`).join('\n\n')
        : request.authorText
      const saved = viewOutline(chapter, outlineCandidate)
      const changedOutline = outlineFieldMeta.some(({ key }) => saved[key] !== outlineDraft[key])
        ? ['【未保存的章纲】', ...outlineFieldMeta.map(({ key, label }) => `${label}：${outlineDraft[key]}`)].join('\n')
        : ''
      const copies = [recovery, changedOutline].filter(Boolean)
      if (copies.length) setRecoveryText(copies.join('\n\n'))
      setOutlineDraft(viewOutline(latest, currentOutline(next)))
      setEditing({ dirty: false, busy: false })
      onChapterChanged(latest)
      setSnapshot(next)
      setPending(null)
      setActiveJob(null)
      setNotice('已按最新正文开启新一轮；旧轮次和候选仍保留，作者编辑可从下方恢复。')
    } catch (caught) {
      setError(productionError(caught))
    } finally {
      setBusyAction(null)
    }
  }

  async function cancelJob() {
    if (!activeJob || busyAction) return
    setBusyAction('cancel-job')
    try {
      setActiveJob(await api.cancelJob(activeJob.id))
    } catch (caught) {
      setError(productionError(caught))
    } finally {
      setBusyAction(null)
    }
  }

  async function retryJob() {
    if (!activeJob || busyAction) return
    setBusyAction('retry-job')
    setError(null)
    try {
      setActiveJob(await api.retryJob(activeJob.id))
    } catch (caught) {
      setError(productionError(caught))
    } finally {
      setBusyAction(null)
    }
  }

  return (
    <div className="chapter-production-dialog-backdrop">
      <section ref={dialogRef} className="chapter-production-dialog" role="dialog" aria-modal="true" aria-labelledby="chapter-production-dialog-title" tabIndex={-1}>
        <header className="chapter-production-dialog-bar">
          <div>
            <span>单章创作</span>
            <strong id="chapter-production-dialog-title">本章候选生产台</strong>
          </div>
          <button ref={closeRef} type="button" aria-label="关闭单章生产工作台" disabled={editing.busy || Boolean(busyAction)} onClick={() => { void requestClose() }}>×</button>
        </header>

        <div className="chapter-production-dialog-content">
          {adopted ? (
            <section className="chapter-adoption-success" role="status">
              <h3 ref={successRef} tabIndex={-1}>已写入第 {adopted.chapter_number} 章，约 {adopted.content.replace(/\s/g, '').length} 字</h3>
              <p>正文已保存为草稿。可在审校工作区的“章节版本”中恢复到采用前的版本。</p>
              <div>
                <button type="button" onClick={() => { void afterAdoption(onReturnToEditor ?? onClose) }}>回到正文调整</button>
                {onOpenReview ? <button type="button" onClick={() => { void afterAdoption(onOpenReview) }}>去审校定稿</button> : null}
                <button type="button" onClick={() => { void afterAdoption(nextRound) }}>再生成一轮</button>
              </div>
            </section>
          ) : (
            <section className="chapter-production-command-strip" aria-label="本章 AI 生产设置">
              <label>
                本章创作意图（可选）
                <textarea
                  value={authorIntent}
                  rows={2}
                  maxLength={1000}
                  placeholder="例如：保留事实，让主角付出更具体的代价"
                  onChange={(event) => { setAuthorIntent(event.target.value); setPending(null) }}
                />
              </label>
              <label>
                上下文预算
                <select value={tokenBudget} onChange={(event) => { setTokenBudget(Number(event.target.value)); setPending(null) }}>
                  <option value={8000}>8,000 Token · 精简</option>
                  <option value={16000}>16,000 Token · 标准</option>
                  <option value={24000}>24,000 Token · 长篇推荐</option>
                  <option value={48000}>48,000 Token · 大上下文</option>
                </select>
              </label>
              <div>
                <span>本轮进度</span>
                <strong>{!snapshot ? '正在读取' : candidates.length ? '已有正文候选' : outlineCandidate ? '已有章纲候选' : '等待拟定章纲'}</strong>
                {!loading && outlineCandidate ? (
                  <>
                    <ModelAction task="chapter_brief" disabled={isGenerating || hasConflict || editing.busy || editing.dirty}
                      onClick={() => { void prepareOutline() }}>让 AI 重拟章纲</ModelAction>
                    {editing.dirty ? <span>请先保存当前修改，再重拟章纲。</span> : null}
                  </>
                ) : null}
              </div>
            </section>
          )}

          {!adopted && activeJob ? (
            <section className="chapter-production-job" role="status" aria-live="polite">
              <div>
                <strong>{jobLabel(activeJob)}</strong>
                <span>{activeJob.progress_current} / {activeJob.progress_total || '—'}</span>
              </div>
              {activeJobStates.has(activeJob.state) ? <progress value={activeJob.progress_current} max={Math.max(activeJob.progress_total, 1)} /> : null}
              <div>
                {activeJobStates.has(activeJob.state) ? (
                  <button type="button" disabled={Boolean(busyAction)} onClick={() => { void cancelJob() }}>停止任务</button>
                ) : retryableJobStates.has(activeJob.state) ? (
                  <button type="button" disabled={Boolean(busyAction)} onClick={() => { void retryJob() }}>从断点继续</button>
                ) : null}
                <button type="button" onClick={() => { void guardNavigation().then((allowed) => { if (allowed) onOpenTaskCenter() }) }}>在任务中心查看</button>
              </div>
            </section>
          ) : null}

          {pending ? (
            <section className="chapter-production-outbound" aria-labelledby="chapter-production-preview-title">
              <header>
                <div>
                  <p className="section-kicker">外发范围与费用</p>
                  <h3 id="chapter-production-preview-title" ref={previewTitleRef} tabIndex={-1}>发送前确认</h3>
                </div>
                <strong>{pending.preview.profile_name} · {pending.preview.model}</strong>
              </header>
              <p>{{
                outline: '拟定本章章纲候选', draft: '起草本章正文候选',
                rewrite: '改写所选片段', review: '审校当前候选',
              }[pending.action.kind]}，不会自动写入正文。</p>
              {pending.action.kind === 'outline' && outlineCandidate ? (
                <p>会生成新的章纲候选，不改动已保存的正式章纲。</p>
              ) : null}
              <ul aria-label="本次外发数据类型">
                {[...new Set(pending.preview.data_types.map(contentLabel))].map((item) => <li key={item}>{item}</li>)}
              </ul>
              <dl>
                <div><dt>预计发送字数</dt><dd>{pending.preview.character_count.toLocaleString('zh-CN')}</dd></div>
                <div><dt>预计输入</dt><dd>{pending.preview.estimated_input_tokens.toLocaleString('zh-CN')} Token</dd></div>
                <div><dt>预计输出</dt><dd>{pending.preview.estimated_output_tokens.toLocaleString('zh-CN')} Token</dd></div>
                <div><dt>预计费用</dt><dd>{formatCost(pending.preview.estimated_cost_microusd)}</dd></div>
              </dl>
              {pending.preview.estimated_cost_microusd === null ? (
                <label className="chapter-production-unknown-cost">
                  <input type="checkbox" checked={unknownCostConfirmed} onChange={(event) => setUnknownCostConfirmed(event.target.checked)} />
                  我知道该线路费用未知，仍要启动这一次
                </label>
              ) : null}
              <footer>
                <button className="secondary-control" type="button" onClick={() => setPending(null)} disabled={Boolean(busyAction)}>返回修改</button>
                <ModelAction task={productionTasks[pending.action.kind]}
                  type="button"
                  className="chapter-production-confirm"
                  disabled={Boolean(busyAction) || (pending.preview.estimated_cost_microusd === null && !unknownCostConfirmed)}
                  onClick={() => { void confirmPreview() }}
                >
                  {busyAction === 'confirm-preview' ? '正在启动…' : '确认发送并开始'}
                </ModelAction>
              </footer>
              <OutboundManifest key={pending.preview.context_packet_id} preview={pending.preview} />
            </section>
          ) : null}

          {error ? <p className="chapter-production-dialog-error" role="alert">{error}</p> : null}
          {notice ? <p className="chapter-production-dialog-notice" role="status">{notice}</p> : null}
          {hasConflict && candidates.length === 0 ? (
            <section className="chapter-production-conflict" role="alert">
              <strong>本轮生产基于旧正文，需要重新检查。</strong>
              <p>章节已更新。正式章纲有改动时，新一轮会以最新保存的章纲为准。</p>
              <button type="button" disabled={Boolean(busyAction)}
                onClick={() => { void recoverConflict({ authorText: '' }) }}>
                刷新正文并重新检查
              </button>
            </section>
          ) : null}

          {loading ? (
            <div className="chapter-production-dialog-loading" role="status">正在恢复本章的章纲、候选和任务进度…</div>
          ) : needsOutline ? (
            <section className="chapter-production-workbench" aria-labelledby="chapter-outline-title">
              <header className="chapter-production-heading">
                <h2 id="chapter-outline-title">{chapter.title}</h2>
                <span>正式正文 · 版本 {chapter.revision}</span>
              </header>
              <div className="chapter-production-summary">
                <section>
                  <h3>章纲</h3>
                  <div className="chapter-production-outline-fields">
                    {outlineFieldMeta.map(({ key, label }) => (
                      <label key={key}>{label}<textarea rows={2} value={outlineDraft[key]} readOnly /></label>
                    ))}
                  </div>
                  <p>先生成 AI 章纲候选，再在这里调整并保存。补充要求请填写上方“本章创作意图”。</p>
                </section>
                <section className="chapter-production-preflight">
                  <h3>写前检查</h3>
                  <ul>{preflight.checks.map((check) => (
                    <li key={check.id} data-state={check.state}>
                      <span>{check.state === 'passed' ? '已有' : '待拟'}</span>
                      <div><strong>{check.label}</strong><small>{check.detail}</small></div>
                    </li>
                  ))}</ul>
                </section>
              </div>
              <section className="chapter-production-generate" aria-label="拟定本章章纲">
                <div>
                  <strong>先拟章纲，确认后再起草正文</strong>
                  <p>章纲候选不会自动写入正式章纲或正文。</p>
                </div>
                <ModelAction task="chapter_brief" ref={firstOutlineButton} className="chapter-production-primary"
                  disabled={hasConflict || isGenerating} onClick={() => { void prepareOutline() }}>
                  先拟本章章纲
                </ModelAction>
              </section>
            </section>
          ) : snapshot ? (
            <ChapterProductionWorkbench
              key={snapshot.production.id}
              adopted={Boolean(adopted)}
              chapterTitle={chapter.title}
              emptyBriefFields={outlineFieldMeta.filter(({ apiKey }) => !chapter[apiKey]?.trim()).map(({ label }) => label)}
              outlineResultId={outlineCandidate?.current_version.source_job_id ?? undefined}
              chapterRevision={chapter.revision}
              officialText={chapter.content}
              outline={outlineDraft}
              preflight={preflight}
              candidates={candidates}
              initialFocus={initialFocus}
              isGenerating={isGenerating}
              conflict={hasConflict ? {
                latestChapterRevision: chapter.revision,
                message: `这一轮基于正文版本 ${snapshot.production.base_chapter_revision}，当前已是版本 ${chapter.revision}。`,
              } : null}
              onGenerate={() => withProductionError(prepareGeneration)}
              onOutlineChange={setOutlineDraft}
              onEditingStateChanged={handleEditingStateChanged}
              onOutlineSave={outlineCandidate ? (nextOutline) => withProductionError(async () => {
                await saveOutline(nextOutline)
              }) : undefined}
              onCandidateSave={(request) => withProductionError(async () => {
                await persistCandidateText(request)
              })}
              onSelectionInstruction={(request) => withProductionError(() => prepareRewrite(request))}
              onLockChange={(request) => withProductionError(() => lockSelection(request))}
              onUnlock={(request) => withProductionError(() => unlockSelection(request))}
              onUndo={(request) => withProductionError(() => undoCandidate(request))}
              onMergeCandidates={(request) => withProductionError(() => mergeCandidates(request))}
              onReview={(request) => withProductionError(() => prepareReview(request))}
              onAdopt={(request) => withProductionError(() => adoptCandidate(request))}
              onPreviewBoundOutline={(candidateId) => withProductionError(() => previewBoundOutline(candidateId))}
              onReject={(request) => withProductionError(() => rejectCandidate(request))}
              onRefreshConflict={(request) => withProductionError(() => recoverConflict(request))}
            />
          ) : null}

          {recoveryText ? (
            <details className="chapter-production-recovery" open>
              <summary>旧候选作者编辑 · 仅供恢复</summary>
              <p>已按最新正文开启新一轮；这段文字不会自动写入新候选。</p>
              <textarea value={recoveryText} readOnly aria-label="旧候选作者编辑恢复副本" />
            </details>
          ) : null}
        </div>
      </section>
    </div>
  )
}
