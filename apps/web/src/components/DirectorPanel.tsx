import { authorLabel } from './authorLabels'
import type {
  AiChapterBriefProposal,
  AuthorWorkflowStage,
  Chapter,
  ChapterStatus,
  GenerationRun,
  Project,
  Workspace,
  WorkspaceSummary,
} from '@mozhou/contracts'
import { useCallback, useEffect, useRef, useState } from 'react'

import { ModelAction } from './ModelAction'
import { ApiError, api } from '../api'
import { focusCandidateHeading } from '../focusCandidateHeading'
import { useUnsavedChangesGuard, type NavigationGuard } from '../useUnsavedChangesGuard'
import { getStoryAnchorLabels } from '../genre'
import { AiCoauthorPanel } from './AiCoauthorPanel'
import { BookDirectorPanel } from './BookDirectorPanel'
import { ChapterFeedbackPanel, type ReconciliationStatus } from './ChapterFeedbackPanel'
import { FactTimelinePanel } from './FactTimelinePanel'
import { FutureKnowledgePanel } from './FutureKnowledgePanel'
import { RhythmWindowPanel } from './RhythmWindowPanel'
import { ReviewWorkbench } from './ReviewWorkbench'
import { SerialControlPanel } from './SerialControlPanel'
import { StoryLedgerPanel } from './StoryLedgerPanel'
import { SourceLibraryPanel } from './SourceLibraryPanel'
import './DirectorPanel.css'

interface DirectorPanelProps {
  project: Project
  workspace: WorkspaceSummary
  chapter: Chapter
  wordCount: number
  canUpdateChapter: boolean
  onChapterUpdated: (chapter: Chapter) => void
  onWorkspaceChanged: (workspace: Workspace | WorkspaceSummary) => void
  onOpenChapterProduction?: () => void
  onReconciliationChanged?: (status: ReconciliationStatus) => void
  onBriefGuardChanged?: (guard: NavigationGuard | null) => void
  activeStage?: AuthorWorkflowStage
}

const briefFields = [
  { key: 'reader_promise', label: '读者承诺', hint: '这一章承诺让读者得到什么？', required: false },
  { key: 'opening_hook', label: '开篇钩子', hint: '读者为什么必须继续看？', required: true },
  { key: 'state_change', label: '状态变化', hint: '人物、资源或关系发生什么变化？', required: true },
  { key: 'emotional_payoff', label: '情绪回报', hint: '本章兑现爽感、情感或信息差了吗？', required: false },
  { key: 'ending_cliffhanger', label: '章尾悬念', hint: '最后一屏留下什么未决问题？', required: true },
] as const
type BriefField = 'title' | typeof briefFields[number]['key']
type Brief = Record<BriefField, string>

function savedBrief(chapter: Chapter): Brief {
  return {
    title: chapter.title,
    reader_promise: chapter.reader_promise ?? '',
    opening_hook: chapter.opening_hook ?? '',
    state_change: chapter.state_change ?? '',
    emotional_payoff: chapter.emotional_payoff ?? '',
    ending_cliffhanger: chapter.ending_cliffhanger ?? '',
  }
}

const statusLabels: Record<ChapterStatus, string> = {
  planned: '待写',
  drafted: '草稿',
  reviewing: '审校中',
  approved: '已定稿',
}

const primaryTransitions: Record<ChapterStatus, { target: ChapterStatus, label: string }> = {
  planned: { target: 'drafted', label: '标记为草稿' },
  drafted: { target: 'reviewing', label: '提交审校' },
  reviewing: { target: 'approved', label: '批准定稿' },
  approved: { target: 'drafted', label: '重新打开修改' },
}

async function sha256Text(value: string): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(value))
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join('')
}

export function DirectorPanel({
  project,
  workspace,
  chapter,
  wordCount,
  canUpdateChapter,
  onChapterUpdated,
  onWorkspaceChanged,
  onOpenChapterProduction,
  onBriefGuardChanged,
  onReconciliationChanged,
  activeStage = 'book',
}: DirectorPanelProps) {
  const bookStage = useRef<HTMLElement>(null)
  useEffect(() => {
    // The book director owns its jobs and renders their results inside this stage.
    const director = bookStage.current?.querySelector('.book-director')
    if (!director) return
    const observer = new MutationObserver((records) => {
      for (const record of records) {
        for (const node of record.addedNodes) {
          if (!(node instanceof HTMLElement)) continue
          if (!node.matches('.startup-candidates, .expansion-proposal, .field-proposal, .pipeline-result')) continue
          focusCandidateHeading(node.querySelector('h4, .field-proposal > strong'))
          return
        }
      }
    })
    observer.observe(director, { childList: true })
    return () => observer.disconnect()
  }, [])

  const [changes, setChanges] = useState<Partial<Brief>>({})
  const [conflict, setConflict] = useState(false)
  const [comparison, setComparison] = useState(false)
  const saved = savedBrief(chapter)
  const brief = { ...saved, ...changes }
  const [contextReady, setContextReady] = useState(false)
  const [run, setRun] = useState<GenerationRun | null>(null)
  const [staleRunId, setStaleRunId] = useState<string | null>(null)
  const [isRunning, setIsRunning] = useState(false)
  const [isSavingBrief, setIsSavingBrief] = useState(false)
  const [transitionError, setTransitionError] = useState<string | null>(null)
  const [isTransitioning, setIsTransitioning] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const anchorLabels = getStoryAnchorLabels(project.genre)
  const missing = briefFields.filter(({ key, required }) => required && !brief[key].trim())
  const briefComplete = missing.length === 0
  const savedBriefComplete = briefFields.every(({ key, required }) => !required || saved[key].trim())
  const briefDirty = brief.title !== saved.title || briefFields.some(({ key }) => brief[key] !== saved[key])
  const briefBusy = isSavingBrief || isTransitioning
  const guardBrief = useUnsavedChangesGuard({ dirty: briefDirty, busy: briefBusy, label: '本章标题与章纲' })

  useEffect(() => {
    if (!onBriefGuardChanged || (!briefDirty && !briefBusy)) return
    onBriefGuardChanged(async () => {
      if (!await guardBrief()) return false
      setChanges({})
      setConflict(false)
      setComparison(false)
      setError(null)
      return true
    })
    return () => onBriefGuardChanged(null)
  }, [briefBusy, briefDirty, guardBrief, onBriefGuardChanged])

  const isApproved = chapter.status === 'approved'
  const canGenerate = chapter.status === 'planned' || chapter.status === 'drafted'
  const candidateIsStale = Boolean(
    run
    && run.state !== 'applied'
    && (
      staleRunId === run.id
      || run.expected_chapter_revision !== chapter.revision
      || isApproved
    ),
  )
  const primaryTransition = primaryTransitions[chapter.status]
  const transitionNeedsPlan = primaryTransition.target === 'reviewing' || primaryTransition.target === 'approved'
  const transitionDisabled = !canUpdateChapter
    || briefBusy || briefDirty || conflict
    || (primaryTransition.target !== 'drafted' && wordCount === 0)
    || (chapter.status === 'planned' && wordCount === 0)
    || (transitionNeedsPlan && !savedBriefComplete)

  function updateBrief(field: BriefField, value: string) {
    setChanges((current) => {
      const next = { ...current, [field]: value }
      if (value === saved[field]) delete next[field]
      return next
    })
    setContextReady(false)
    setRun(null)
    setStaleRunId(null)
  }

  async function compareLatest() {
    if (briefBusy || !canUpdateChapter) return
    setIsSavingBrief(true)
    try {
      const latest = await api.getChapter(chapter.id)
      onChapterUpdated(latest)
      setComparison(true)
      setConflict(false)
      setError(null)
    } catch {
      setError('最新章节读取失败，输入已保留，请重试。')
    } finally {
      setIsSavingBrief(false)
    }
  }

  async function saveBrief() {
    if (!canUpdateChapter || !briefDirty || isApproved || briefBusy || conflict || !brief.title.trim()) return
    setIsSavingBrief(true)
    setError(null)
    try {
      const updated = await api.updateChapterBrief(chapter.id, {
        ...brief,
        expected_revision: chapter.revision,
      })
      onChapterUpdated(updated)
      setChanges({})
      setComparison(false)
      setContextReady(false)
      setRun(null)
      setStaleRunId(null)
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 409) {
        setConflict(true)
        setError('章节已在别处更新。你的修改已保留，请先对照最新版本，再决定是否保存。')
      } else {
        setError('章纲保存失败，请检查标题和各项长度后重试。')
      }
    } finally {
      setIsSavingBrief(false)
    }
  }

  async function transitionChapter(targetStatus: ChapterStatus) {
    setIsTransitioning(true)
    setTransitionError(null)
    try {
      onChapterUpdated(await api.transitionChapter(chapter.id, {
        target_status: targetStatus,
        expected_revision: chapter.revision,
        ...(targetStatus === 'approved'
          ? { expected_content_sha256: await sha256Text(chapter.content) }
          : {}),
      }))
      setContextReady(false)
      setRun(null)
      setStaleRunId(null)
    } catch (caught) {
      setTransitionError(caught instanceof Error ? caught.message : '章节状态更新失败')
    } finally {
      setIsTransitioning(false)
    }
  }

  async function generateCandidate() {
    setIsRunning(true)
    setError(null)
    try {
      const nextRun = await api.startGeneration(chapter.id, chapter.revision)
      setRun(nextRun)
      setStaleRunId(null)
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '假模型运行失败')
    } finally {
      setIsRunning(false)
    }
  }

  async function applyCandidate() {
    if (!run || candidateIsStale) return
    setIsRunning(true)
    setError(null)
    try {
      onChapterUpdated(await api.applyGeneration(run.id, chapter.revision))
      setRun((current) => current ? { ...current, state: 'applied' } : current)
    } catch (caught) {
      if (caught instanceof ApiError && caught.status === 409) {
        setStaleRunId(run.id)
        setError(null)
      } else {
        setError(caught instanceof Error ? caught.message : '候选稿采用失败')
      }
    } finally {
      setIsRunning(false)
    }
  }

  function adoptAiProposal(proposal: AiChapterBriefProposal) {
    setChanges({
      title: proposal.title,
      reader_promise: proposal.reader_promise,
      opening_hook: proposal.opening_hook,
      state_change: proposal.state_change,
      emotional_payoff: proposal.emotional_payoff,
      ending_cliffhanger: proposal.ending_cliffhanger,
    })
    setContextReady(false)
    setRun(null)
    setStaleRunId(null)
  }

  const showDraftCandidate = useCallback((nextRun: GenerationRun) => {
    setRun(nextRun)
    setStaleRunId(null)
    setError(null)
  }, [])

  function closeCandidate() {
    setRun(null)
    setStaleRunId(null)
    setError(null)
  }

  return (
    <aside className="agent-panel" aria-label="AI 工作台">
      <header>
        <p className="section-kicker">本章导演台</p>
        <h2>先确定这一章改变什么</h2>
      </header>
      <details className="director-stage-group" open={activeStage === 'book' || activeStage === 'topic'}>
        <summary>整书计划与章节安排</summary>
      <section ref={bookStage} id="director-stage-book" className="director-stage-target" tabIndex={-1} aria-label="选题与整书阶段">
        <BookDirectorPanel
          project={project}
          workspace={workspace}
          chapter={chapter}
          canUseChapter={canGenerate && canUpdateChapter}
          onWorkspaceChanged={onWorkspaceChanged}
          onAdoptBrief={adoptAiProposal}
          onDraftGenerated={showDraftCandidate}
          onOpenChapterProduction={onOpenChapterProduction}
        />
      </section>
      </details>
      <AiCoauthorPanel
        chapter={chapter}
        canUseAi={canGenerate && canUpdateChapter}
        canGenerateDraft={canGenerate && canUpdateChapter && savedBriefComplete && !briefDirty}
        onAdoptProposal={adoptAiProposal}
        onDraftGenerated={showDraftCandidate}
        onOpenChapterProduction={onOpenChapterProduction}
      />
      <section className="chapter-brief" aria-label="正式章纲">
        <h3>标题与正式章纲</h3>
        <p className="brief-hint" id="brief-review-hint">提交审校和批准定稿前，需保存开篇钩子、状态变化和章尾悬念。</p>
        {comparison ? (
          <div className="brief-comparison" role="status">
            <strong>已读取最新章节，请核对你的修改。</strong>
            {[{ key: 'title' as const, label: '章节标题' }, ...briefFields].map(({ key, label }) => (
              brief[key] !== saved[key] ? <p key={key}>最新{label}：{saved[key] || '未填写'}</p> : null
            ))}
            <button type="button" onClick={() => { setChanges({}); setComparison(false) }}>放弃我的修改，使用最新章纲</button>
          </div>
        ) : null}
        <div className="brief-fields">
          <label>
            章节标题
            <input id="chapter-brief-title" value={brief.title} required
              onChange={(event) => updateBrief('title', event.target.value)}
              maxLength={120} readOnly={isApproved || briefBusy} />
          </label>
          {briefFields.map(({ key, label, hint, required }) => (
            <label key={key}>
              <span>{label}{required ? <small aria-hidden="true"> · 审校必填</small> : null}</span>
              <textarea
                id={'chapter-brief-' + key}
                aria-label={label}
                aria-describedby={required ? 'brief-review-hint' : undefined}
                aria-required={required}
                value={brief[key]}
                onChange={(event) => updateBrief(key, event.target.value)}
                maxLength={300}
                rows={2}
                readOnly={isApproved || briefBusy}
                placeholder={hint}
              />
            </label>
          ))}
        </div>
        {!brief.title.trim() ? <p role="alert">请填写章节标题。</p> : null}
        {error ? <p className="agent-error" role="alert">{error}</p> : null}
        {conflict ? (
          <button type="button" onClick={compareLatest} disabled={briefBusy || !canUpdateChapter}>
            读取最新章节并对照
          </button>
        ) : null}
        <button
          type="button"
          className="brief-save-action"
          onClick={saveBrief}
          disabled={!briefDirty || !canUpdateChapter || briefBusy || isApproved || conflict || !brief.title.trim()}
        >
          {isSavingBrief ? '正在保存章纲…' : briefDirty ? '保存章纲' : briefFields.every(({ key }) => !brief[key].trim()) ? '填写章纲后可保存' : '没有新的改动'}
        </button>
        {!canUpdateChapter ? <p className="brief-hint">正文保存完成后才能更新章纲。</p> : null}
        {isApproved ? <p className="brief-hint">定稿章节已锁定，重新打开后才能修改。</p> : null}
        {onOpenChapterProduction ? (
          canGenerate ? <ModelAction task="chapter_brief" type="button" className="brief-ai-action" onClick={onOpenChapterProduction}>{briefFields.every(({ key }) => brief[key].trim()) ? '让 AI 重拟章纲' : '让 AI 先拟章纲'}</ModelAction> : null
        ) : <button
          type="button"
          className="secondary-action"
          onClick={() => setContextReady(true)}
          disabled={contextReady || briefDirty || !briefComplete || !canGenerate}
        >
          {contextReady
            ? '上下文已准备'
            : !canGenerate
              ? '当前状态不允许生成'
              : briefComplete && !briefDirty
                ? '准备章节上下文'
                : '先完成并保存章纲'}
        </button>}
      </section>

      {contextReady && !onOpenChapterProduction ? (
        <section className="context-preview" aria-labelledby="context-title">
          <div className="pulse-heading">
            <h3 id="context-title">本次使用的上下文</h3>
            <span>本地预览</span>
          </div>
          <ul>
            <li><span>{anchorLabels.anchor}</span><strong>{project.rebirth_year} · {project.rebirth_location}</strong></li>
            <li><span>当前正文</span><strong>{wordCount} 字 · 版本 {chapter.revision}</strong></li>
            <li><span>章节目标</span><strong>{chapter.state_change || '尚未设置'}</strong></li>
            <li><span>运行模型</span><strong>内置假模型 · ¥0</strong></li>
          </ul>
          <button className="generate-action" type="button" onClick={generateCandidate} disabled={isRunning || !canGenerate}>
            {isRunning && !run ? '正在生成检查点…' : '生成示范候选稿'}
          </button>
        </section>
      ) : null}

      {run?.candidate_content && !onOpenChapterProduction ? (
        <section className="candidate-card" aria-labelledby="candidate-title">
          <div className="pulse-heading">
            <h3 id="candidate-title">候选正文</h3>
            <span>{run.state === 'applied' ? '已采用' : candidateIsStale ? '旧版本' : `${authorLabel(run.provider)} · ${run.model}`}</span>
          </div>
          <p>{run.candidate_content}</p>
          {candidateIsStale ? (
            <div id="candidate-stale-explanation" className="agent-error" role="alert">
              <strong>候选基于旧版本</strong>
              <p>生成后正文已被修改或定稿，这份候选不能再覆盖当前稿件。</p>
              <div className="state-actions">
                <button type="button" onClick={generateCandidate} disabled={isRunning || !canGenerate}>
                  {isRunning ? '正在重新生成…' : '基于当前正文重新生成'}
                </button>
                <button type="button" onClick={closeCandidate} disabled={isRunning}>关闭此候选</button>
              </div>
            </div>
          ) : null}
          <button
            className="primary-action"
            type="button"
            onClick={applyCandidate}
            disabled={isRunning || run.state === 'applied' || candidateIsStale}
            aria-describedby={candidateIsStale ? 'candidate-stale-explanation' : undefined}
          >
            {run.state === 'applied' ? '已写入草稿' : '采用并写入编辑器'}
          </button>
        </section>
      ) : null}

      <details className="director-stage-group" open={activeStage === 'review' || activeStage === 'complete'}>
        <summary>审校工作区</summary>
      <section id="director-stage-review" className="director-stage-target" tabIndex={-1} aria-label="审校定稿阶段">
        <ReviewWorkbench
          key={`${chapter.id}:${chapter.revision}`}
          chapter={chapter}
          canReview={canUpdateChapter && !briefDirty && !briefBusy && wordCount > 0}
          onChapterUpdated={onChapterUpdated}
        />
      </section>
      </details>
      <section className="chapter-state-card" aria-labelledby="chapter-state-title">
        <div className="pulse-heading">
          <h3 id="chapter-state-title">章节状态</h3>
          <span>{statusLabels[chapter.status]}</span>
          {isApproved ? <button type="button" className="secondary-control"
            onClick={() => transitionChapter(primaryTransition.target)}
            disabled={transitionDisabled}>{isTransitioning ? '正在更新…' : primaryTransition.label}</button> : null}
        </div>
        <p>
          {chapter.status === 'planned' ? '正文保存后可进入草稿。' : null}
          {chapter.status === 'drafted' ? '章纲完整后可提交审校。' : null}
          {chapter.status === 'reviewing' ? '确认本章可发布后批准定稿。' : null}
          {chapter.status === 'approved' ? '定稿正文和章纲已锁定。' : null}
        </p>
        {transitionError ? <p className="agent-error" role="alert">{transitionError}</p> : null}
        {transitionNeedsPlan && !briefComplete ? (
          <div className="brief-missing" id="missing-brief">
            <span>还需填写</span>
            {missing.map(({ key, label }) => (
              <button type="button" key={key} onClick={() => document.getElementById('chapter-brief-' + key)?.focus()}>
                {label}
              </button>
            ))}
          </div>
        ) : briefDirty ? <p>请先保存标题与章纲。</p> : null}
        {!isApproved && <div className="state-actions">
          {chapter.status === 'reviewing' ? (
            <button
              type="button"
              onClick={() => transitionChapter('drafted')}
              disabled={!canUpdateChapter || briefBusy || briefDirty || conflict}
            >
              退回修改
            </button>
          ) : null}
          <button
            type="button"
            className="state-primary"
            onClick={() => transitionChapter(primaryTransition.target)}
            aria-describedby={transitionNeedsPlan && !briefComplete ? 'missing-brief' : undefined}
            disabled={transitionDisabled}
          >
            {isTransitioning ? '正在更新…' : primaryTransition.label}
          </button>
        </div>}
      </section>

      <ChapterFeedbackPanel
        waitingForTask={Boolean(workspace.author_next_action?.blocked && workspace.author_next_action.chapter_id === chapter.id)}
        onReconciliationChanged={onReconciliationChanged}
        project={project}
        chapter={chapter}
        onWorkspaceChanged={onWorkspaceChanged}
      />

      <details className="director-support-tools">
        <summary>辅助检查与设定资料<span>节奏 · 连载 · 账本 · 时间线 · 资料</span></summary>
        <p className="director-support-note">需要核对细节时再展开；这里的资料不会自动改写正文。</p>
      <RhythmWindowPanel chapters={workspace.chapters} activeChapterId={chapter.id} />

      <SerialControlPanel workspace={workspace} />

      <StoryLedgerPanel
        workspace={workspace}
        chapter={chapter}
        onWorkspaceChanged={onWorkspaceChanged}
      />


      <FactTimelinePanel
        workspace={workspace}
        chapter={chapter}
        onWorkspaceChanged={onWorkspaceChanged}
      />

      <FutureKnowledgePanel
        workspace={workspace}
        onWorkspaceChanged={onWorkspaceChanged}
      />

      <SourceLibraryPanel
        workspace={workspace}
        onWorkspaceChanged={onWorkspaceChanged}
      />
      </details>

      <section className="context-note">
        <strong>所有 AI 结果都先作为候选</strong>
        <p>只有你点击“采用”并通过版本核对后，候选才会写入正文。</p>
      </section>
    </aside>
  )
}
