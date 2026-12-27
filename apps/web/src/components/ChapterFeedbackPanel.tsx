import type {
  AuthorPreferenceCandidate,
  AuthorPreferenceDimension,
  CanonCandidateDecisionInput,
  CanonDeltaCandidate,
  CanonKind,
  CanonPayload,
  CanonReconciliationSnapshot,
  Chapter,
  CharacterKnowledgeCanonPayload,
  CharacterStateCanonPayload,
  FutureKnowledgeCanonPayload,
  LocationStateCanonPayload,
  PreferenceCandidateDecisionInput,
  PreferenceScopeKind,
  ProgressionCanonPayload,
  Project,
  RelationshipCanonPayload,
  ResourceStateCanonPayload,
  StoryThreadCanonPayload,
  TimelineEventCanonPayload,
  Workspace,
  WorkspaceSummary,
} from '@mozhou/contracts'
import { useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react'

import { ApiError, api } from '../api'
import { focusCandidateHeading } from '../focusCandidateHeading'
import {
  authorMessage, canChoose, cleanSummary, clearDrafts, feedbackKey, hasFeedbackDrafts,
  initialCanonDraft, initialPreferenceDraft, readDrafts, saveDrafts,
  type CanonDraft, type PreferenceDraft,
} from './chapterFeedbackDrafts'
import { ChapterFeedbackNavigation } from './chapterFeedbackNavigation'
import { ChapterFeedbackReading } from './chapterFeedbackReading'
import './ChapterFeedbackPanel.css'

export interface ReconciliationFailure {
  reason: string
  retry: () => void
  retrying: boolean
}

export type ReconciliationStatus = ReconciliationFailure | 'pending' | null

interface ChapterFeedbackPanelProps {
  waitingForTask?: boolean
  onReconciliationChanged?: (status: ReconciliationStatus) => void
  project: Pick<Project, 'id' | 'genre'>
  chapter: Chapter
  onWorkspaceChanged: (workspace: Workspace | WorkspaceSummary) => void
}

const MAX_PENDING_POLLS = 12
const PENDING_POLL_INTERVAL_MS = 700

const canonKindLabels: Record<CanonKind, string> = {
  character_state: '人物状态',
  relationship: '人物关系',
  resource_state: '资源变化',
  location_state: '位置变化',
  character_knowledge: '角色认知',
  future_knowledge: '未来知识',
  story_thread: '伏笔线索',
  progression: '境界与能力',
  timeline_event: '时间线事件',
}

const preferenceDimensionLabels: Record<AuthorPreferenceDimension, string> = {
  pacing: '节奏',
  paragraphing: '段落组织',
  dialogue_density: '对话密度',
  narrative_distance: '叙事距离',
  tension: '张力',
  sentence_style: '句式风格',
}

const preferenceScopeLabels: Record<PreferenceScopeKind, string> = {
  project: '当前作品',
  genre: '当前题材',
  chapter: '当前章节',
}

const conflictLabels = {
  duplicate: '可能重复',
  supersedes: '将替代旧事实',
  inconsistent: '存在冲突',
} as const

interface FeedbackTextFieldProps {
  label: string
  value: string
  maxLength: number
  multiline?: boolean
  required?: boolean
  onChange: (value: string) => void
}

function FeedbackTextField({
  label,
  value,
  maxLength,
  multiline = false,
  required = false,
  onChange,
}: FeedbackTextFieldProps) {
  return (
    <label className="chapter-feedback-field" data-multiline={multiline}>
      <span>{label}</span>
      {multiline ? (
        <textarea
          value={value}
          rows={3}
          maxLength={maxLength}
          required={required}
          onChange={(event) => onChange(event.target.value)}
        />
      ) : (
        <input
          value={value}
          maxLength={maxLength}
          required={required}
          onChange={(event) => onChange(event.target.value)}
        />
      )}
    </label>
  )
}

function optionalYear(value: string): number | null {
  if (value.trim() === '') return null
  const year = Number(value)
  return Number.isInteger(year) ? year : null
}

function CanonPayloadEditor({
  kind,
  payload,
  onChange,
}: {
  kind: CanonKind
  payload: CanonPayload
  onChange: (payload: CanonPayload) => void
}) {
  if (kind === 'character_state') {
    const value = payload as CharacterStateCanonPayload
    return (
      <div className="chapter-feedback-fields">
        <FeedbackTextField label="人物" value={value.character_name} maxLength={120} required onChange={(character_name) => onChange({ ...value, character_name })} />
        <FeedbackTextField label="当前状态" value={value.state} maxLength={1_000} multiline required onChange={(state) => onChange({ ...value, state })} />
        <FeedbackTextField label="本章变化" value={value.change} maxLength={1_000} multiline required onChange={(change) => onChange({ ...value, change })} />
      </div>
    )
  }
  if (kind === 'relationship') {
    const value = payload as RelationshipCanonPayload
    return (
      <div className="chapter-feedback-fields">
        <FeedbackTextField label="关系发起方" value={value.source_name} maxLength={120} required onChange={(source_name) => onChange({ ...value, source_name })} />
        <FeedbackTextField label="关系对象" value={value.target_name} maxLength={120} required onChange={(target_name) => onChange({ ...value, target_name })} />
        <FeedbackTextField label="关系类型" value={value.relation_type} maxLength={80} required onChange={(relation_type) => onChange({ ...value, relation_type })} />
        <FeedbackTextField label="关系说明" value={value.summary} maxLength={1_000} multiline onChange={(summary) => onChange({ ...value, summary })} />
      </div>
    )
  }
  if (kind === 'resource_state') {
    const value = payload as ResourceStateCanonPayload
    return (
      <div className="chapter-feedback-fields">
        <FeedbackTextField label="资源" value={value.resource_name} maxLength={120} required onChange={(resource_name) => onChange({ ...value, resource_name })} />
        <FeedbackTextField label="归属者" value={value.owner_name} maxLength={120} onChange={(owner_name) => onChange({ ...value, owner_name })} />
        <FeedbackTextField label="增减变化" value={value.delta} maxLength={500} required onChange={(delta) => onChange({ ...value, delta })} />
        <FeedbackTextField label="变化后状态" value={value.state} maxLength={1_000} multiline required onChange={(state) => onChange({ ...value, state })} />
      </div>
    )
  }
  if (kind === 'location_state') {
    const value = payload as LocationStateCanonPayload
    return (
      <div className="chapter-feedback-fields">
        <FeedbackTextField label="人物或物件" value={value.subject_name} maxLength={120} required onChange={(subject_name) => onChange({ ...value, subject_name })} />
        <FeedbackTextField label="所在地点" value={value.location} maxLength={160} required onChange={(location) => onChange({ ...value, location })} />
        <FeedbackTextField label="移动说明" value={value.movement} maxLength={1_000} multiline required onChange={(movement) => onChange({ ...value, movement })} />
      </div>
    )
  }
  if (kind === 'character_knowledge') {
    const value = payload as CharacterKnowledgeCanonPayload
    return (
      <div className="chapter-feedback-fields">
        <FeedbackTextField label="知情角色" value={value.character_name} maxLength={120} required onChange={(character_name) => onChange({ ...value, character_name })} />
        <FeedbackTextField label="新获认知" value={value.knowledge} maxLength={1_000} multiline required onChange={(knowledge) => onChange({ ...value, knowledge })} />
      </div>
    )
  }
  if (kind === 'future_knowledge') {
    const value = payload as FutureKnowledgeCanonPayload
    return (
      <div className="chapter-feedback-fields">
        <FeedbackTextField label="持有者" value={value.holder_name} maxLength={120} required onChange={(holder_name) => onChange({ ...value, holder_name })} />
        <FeedbackTextField label="未来知识" value={value.knowledge} maxLength={500} multiline required onChange={(knowledge) => onChange({ ...value, knowledge })} />
        <label className="chapter-feedback-field">
          <span>可信程度</span>
          <select value={value.confidence} onChange={(event) => onChange({ ...value, confidence: event.target.value as FutureKnowledgeCanonPayload['confidence'] })}>
            <option value="certain">确定</option>
            <option value="likely">大概率</option>
            <option value="uncertain">不确定</option>
          </select>
        </label>
        <label className="chapter-feedback-field">
          <span>发生年份</span>
          <input type="number" min={-3_000} max={2_100} value={value.event_year ?? ''} onChange={(event) => onChange({ ...value, event_year: optionalYear(event.target.value) })} />
        </label>
      </div>
    )
  }
  if (kind === 'story_thread') {
    const value = payload as StoryThreadCanonPayload
    return (
      <div className="chapter-feedback-fields">
        <FeedbackTextField label="线索标题" value={value.title} maxLength={300} required onChange={(title) => onChange({ ...value, title })} />
        <label className="chapter-feedback-field">
          <span>线索状态</span>
          <select value={value.status} onChange={(event) => onChange({ ...value, status: event.target.value as StoryThreadCanonPayload['status'] })}>
            <option value="open">待回收</option>
            <option value="resolved">已回收</option>
            <option value="abandoned">已放弃</option>
          </select>
        </label>
        <FeedbackTextField label="线索说明" value={value.summary} maxLength={1_000} multiline onChange={(summary) => onChange({ ...value, summary })} />
      </div>
    )
  }
  if (kind === 'progression') {
    const value = payload as ProgressionCanonPayload
    return (
      <div className="chapter-feedback-fields">
        <FeedbackTextField label="成长角色" value={value.character_name} maxLength={120} required onChange={(character_name) => onChange({ ...value, character_name })} />
        <FeedbackTextField label="体系" value={value.system} maxLength={160} onChange={(system) => onChange({ ...value, system })} />
        <FeedbackTextField label="境界或能力" value={value.rank} maxLength={160} required onChange={(rank) => onChange({ ...value, rank })} />
        <FeedbackTextField label="成长变化" value={value.change} maxLength={1_000} multiline required onChange={(change) => onChange({ ...value, change })} />
      </div>
    )
  }

  const value = payload as TimelineEventCanonPayload
  return (
    <div className="chapter-feedback-fields">
      <label className="chapter-feedback-field">
        <span>时间线</span>
        <select value={value.layer} onChange={(event) => onChange({ ...value, layer: event.target.value as TimelineEventCanonPayload['layer'] })}>
          <option value="novel">小说演变</option>
          <option value="original">世界底稿</option>
        </select>
      </label>
      <label className="chapter-feedback-field">
        <span>事件年份</span>
        <input type="number" min={-3_000} max={2_100} value={value.event_year ?? ''} onChange={(event) => onChange({ ...value, event_year: optionalYear(event.target.value) })} />
      </label>
      <FeedbackTextField label="事件标题" value={value.title} maxLength={120} required onChange={(title) => onChange({ ...value, title })} />
      <FeedbackTextField label="事件摘要" value={value.summary} maxLength={1_000} multiline onChange={(summary) => onChange({ ...value, summary })} />
    </div>
  )
}

function hasText(value: string): boolean {
  return value.trim().length > 0
}

function canonPayloadIsValid(kind: CanonKind, payload: CanonPayload): boolean {
  if (kind === 'character_state') {
    const value = payload as CharacterStateCanonPayload
    return hasText(value.character_name) && hasText(value.state) && hasText(value.change)
  }
  if (kind === 'relationship') {
    const value = payload as RelationshipCanonPayload
    return hasText(value.source_name)
      && hasText(value.target_name)
      && value.source_name.trim().toLocaleLowerCase() !== value.target_name.trim().toLocaleLowerCase()
      && hasText(value.relation_type)
  }
  if (kind === 'resource_state') {
    const value = payload as ResourceStateCanonPayload
    return hasText(value.resource_name) && hasText(value.delta) && hasText(value.state)
  }
  if (kind === 'location_state') {
    const value = payload as LocationStateCanonPayload
    return hasText(value.subject_name) && hasText(value.location) && hasText(value.movement)
  }
  if (kind === 'character_knowledge') {
    const value = payload as CharacterKnowledgeCanonPayload
    return hasText(value.character_name) && hasText(value.knowledge)
  }
  if (kind === 'future_knowledge') {
    const value = payload as FutureKnowledgeCanonPayload
    return hasText(value.holder_name) && hasText(value.knowledge)
  }
  if (kind === 'story_thread') {
    return hasText((payload as StoryThreadCanonPayload).title)
  }
  if (kind === 'progression') {
    const value = payload as ProgressionCanonPayload
    return hasText(value.character_name) && hasText(value.rank) && hasText(value.change)
  }
  return hasText((payload as TimelineEventCanonPayload).title)
}

function canonDraftIsReady(candidate: CanonDeltaCandidate, draft: CanonDraft): boolean {
  if (draft.action === 'accept') return true
  if (draft.action === 'reject') return true
  return draft.action === 'edit'
    && hasText(draft.subjectKey)
    && hasText(draft.summary)
    && canonPayloadIsValid(candidate.kind, draft.payload)
}

function RejectionReason({ value, onChange }: { value: string, onChange: (value: string) => void }) {
  return (
    <div className="chapter-feedback-reasons">
      <div className="chapter-feedback-tools" role="group" aria-label="快捷原因">
        {['不是事实', '重复', '说法不准', '只是角色说法'].map((reason) => (
          <button key={reason} type="button" aria-pressed={value === reason} onClick={() => onChange(value === reason ? '' : reason)}>
            {reason}
          </button>
        ))}
      </div>
      <FeedbackTextField label="拒绝原因（选填）" value={value} maxLength={1_000} onChange={onChange} />
    </div>
  )
}

function SourceDetails({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="chapter-feedback-source">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? '收起出处' : '查看出处'}</button>
      {open ? children : null}
    </div>
  )
}

function ChoiceButtons({ label, action, onChoose }: {
  label: string
  action: CanonDraft['action']
  onChoose: (action: CanonDraft['action']) => void
}) {
  const choices = { accept: '接受', edit: '编辑后接受', reject: '拒绝' } as const
  return (
    <div className="chapter-feedback-choice" role="group" aria-label={label}>
      {(['accept', 'edit', 'reject'] as const).map((value) => (
        <button
          key={value} type="button" aria-pressed={action === value}
          onClick={() => onChoose(action === value ? null : value)}
        >{choices[value]}</button>
      ))}
    </div>
  )
}

function CanonCandidateCard({
  candidate,
  approvalNumber,
  draft,
  onChange,
}: {
  candidate: CanonDeltaCandidate
  approvalNumber: number
  draft: CanonDraft
  onChange: (draft: CanonDraft) => void
}) {
  const titleId = `canon-candidate-${candidate.id}`
  const decided = !canChoose(candidate)
  const stateLabel = candidate.state === 'accepted'
    ? '已写入正式设定'
    : candidate.state === 'rejected'
      ? '已拒绝'
      : candidate.state === 'stale'
        ? '已失效'
        : '已跳过'

  return (
    <article className="chapter-feedback-candidate" data-state={candidate.state} aria-labelledby={titleId}>
      <header>
        <div>
          <div className="chapter-feedback-labels">
            <span>{canonKindLabels[candidate.kind]}</span>
            <span className="chapter-feedback-origin">
              {candidate.evidence.source === 'ai' ? 'AI 通读' : '本地规则'}
            </span>
          </div>
          <h5 id={titleId}>{cleanSummary(candidate.summary)}</h5>
        </div>
        {candidate.state !== 'candidate' ? <small>{stateLabel}</small> : null}
      </header>

      <blockquote className="chapter-feedback-evidence">
        <p>{candidate.evidence.excerpt}</p>
      </blockquote>
      <SourceDetails>
        <dl className="chapter-feedback-candidate-meta">
          <div><dt>归档对象</dt><dd>{candidate.subject_key}</dd></div>
          <div><dt>候选序号</dt><dd>第 {candidate.ordinal} 条</dd></div>
          <div><dt>正文版本</dt><dd>第 {approvalNumber} 次定稿</dd></div>
          <div><dt>字符位置</dt><dd>第 {candidate.evidence.start_char + 1}–{candidate.evidence.end_char} 字</dd></div>
        </dl>
      </SourceDetails>

      {candidate.conflicts.length > 0 ? (
        <ul className="chapter-feedback-conflicts" aria-label="事实冲突提示">
          {candidate.conflicts.map((conflict, index) => (
            <li key={`${conflict.kind}:${index}`}>
              <strong>{conflictLabels[conflict.kind]}</strong>
              <span>{conflict.summary}</span>
            </li>
          ))}
        </ul>
      ) : null}

      {decided ? (
        candidate.rejection_reason ? <p className="chapter-feedback-reason">拒绝原因：{candidate.rejection_reason}</p> : null
      ) : (
        <>
          <ChoiceButtons
            label={`处理事实：${cleanSummary(candidate.summary)}`}
            action={draft.action}
            onChoose={(action) => onChange({ ...draft, action })}
          />

          {draft.action === 'edit' ? (
            <div className="chapter-feedback-editor" aria-label={`编辑事实：${cleanSummary(candidate.summary)}`}>
              <FeedbackTextField label="归档对象" value={draft.subjectKey} maxLength={240} required onChange={(subjectKey) => onChange({ ...draft, subjectKey })} />
              <FeedbackTextField label="事实摘要" value={draft.summary} maxLength={1_200} multiline required onChange={(summary) => onChange({ ...draft, summary })} />
              <CanonPayloadEditor kind={candidate.kind} payload={draft.payload} onChange={(payload) => onChange({ ...draft, payload })} />
            </div>
          ) : null}

          {draft.action === 'reject' ? (
            <RejectionReason value={draft.rejectionReason} onChange={(rejectionReason) => onChange({ ...draft, rejectionReason })} />
          ) : null}
        </>
      )}
    </article>
  )
}

function preferenceDraftIsReady(draft: PreferenceDraft): boolean {
  if (draft.action === 'accept') return true
  if (draft.action === 'reject') return true
  return draft.action === 'edit'
    && hasText(draft.scopeValue)
    && hasText(draft.compactRule)
    && Number.isFinite(draft.confidence)
    && draft.confidence >= 0
    && draft.confidence <= 1
}

function metricLabel(name: string) {
  const fields: Record<string, string> = {
    characters: '字数', paragraphs: '段落数', average_paragraph_characters: '平均段长',
    average_sentence_characters: '平均句长', dialogue_ratio: '对白占比', emphasis_ratio: '强调标点占比',
    length_ratio: '篇幅比', paragraph_length_ratio: '段长比', dialogue_ratio_delta: '对白占比变化',
    sentence_length_ratio: '句长比', paragraph_delta: '段落数变化',
  }
  const label = fields[name.replace(/^(candidate|final)_/, '')]
  const prefix = name.startsWith('candidate_') ? '初稿' : name.startsWith('final_') ? '定稿' : ''
  return label ? prefix + label : null
}

function PreferenceCandidateCard({
  candidate,
  draft,
  project,
  chapter,
  onChange,
}: {
  candidate: AuthorPreferenceCandidate
  draft: PreferenceDraft
  project: Pick<Project, 'id' | 'genre'>
  chapter: Chapter
  onChange: (draft: PreferenceDraft) => void
}) {
  const titleId = `preference-candidate-${candidate.id}`
  const decided = !canChoose(candidate)
  const stateLabel = candidate.state === 'confirmed'
    ? '已进入后续上下文'
    : candidate.state === 'rejected'
      ? '已拒绝'
      : candidate.state === 'stale'
        ? '已失效'
        : '已跳过'

  function changeScope(scopeKind: PreferenceScopeKind) {
    const scopeValue = scopeKind === 'project'
      ? project.id
      : scopeKind === 'genre'
        ? project.genre
        : chapter.id
    onChange({ ...draft, scopeKind, scopeValue })
  }

  return (
    <article className="chapter-feedback-candidate chapter-feedback-preference" data-state={candidate.state} aria-labelledby={titleId}>
      <header>
        <div>
          <span>写作偏好 · {preferenceDimensionLabels[candidate.dimension]}</span>
          <h5 id={titleId}>{candidate.compact_rule}</h5>
        </div>
        {candidate.state !== 'candidate' ? <small>{stateLabel}</small> : null}
      </header>

      <SourceDetails>
        <dl className="chapter-feedback-candidate-meta">
          <div><dt>适用范围</dt><dd>{preferenceScopeLabels[candidate.scope_kind]}</dd></div>
          <div><dt>置信度</dt><dd>{Math.round(candidate.confidence * 100)}%</dd></div>
        </dl>
        <dl className="chapter-feedback-metrics" aria-label="修改对比指标">
          {Object.entries(candidate.comparison_metrics).map(([name, value]) => {
            const label = metricLabel(name)
            return label && typeof value === 'number'
              ? <div key={name}><dt>{label}</dt><dd>{value}</dd></div>
              : null
          })}
        </dl>
      </SourceDetails>

      {decided ? (
        candidate.rejection_reason ? <p className="chapter-feedback-reason">拒绝原因：{candidate.rejection_reason}</p> : null
      ) : (
        <>
          <ChoiceButtons
            label={`处理偏好：${candidate.compact_rule}`}
            action={draft.action}
            onChoose={(action) => onChange({ ...draft, action })}
          />

          {draft.action === 'edit' ? (
            <div className="chapter-feedback-editor" aria-label={`编辑偏好：${candidate.compact_rule}`}>
              <label className="chapter-feedback-field">
                <span>适用范围</span>
                <select value={draft.scopeKind} onChange={(event) => changeScope(event.target.value as PreferenceScopeKind)}>
                  <option value="project">当前作品</option>
                  <option value="genre">当前题材</option>
                  <option value="chapter">仅当前章节</option>
                </select>
              </label>
              <label className="chapter-feedback-field">
                <span>偏好维度</span>
                <select value={draft.dimension} onChange={(event) => onChange({ ...draft, dimension: event.target.value as AuthorPreferenceDimension })}>
                  {Object.entries(preferenceDimensionLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </select>
              </label>
              <FeedbackTextField label="抽象偏好规则" value={draft.compactRule} maxLength={500} multiline required onChange={(compactRule) => onChange({ ...draft, compactRule })} />
              <label className="chapter-feedback-field">
                <span>置信度</span>
                <input type="number" min={0} max={1} step={0.05} value={draft.confidence} onChange={(event) => onChange({ ...draft, confidence: Number(event.target.value) })} />
              </label>
            </div>
          ) : null}

          {draft.action === 'reject' ? (
            <RejectionReason value={draft.rejectionReason} onChange={(rejectionReason) => onChange({ ...draft, rejectionReason })} />
          ) : null}
        </>
      )}
    </article>
  )
}

function idempotencyKey(prefix: string): string {
  if (typeof crypto !== 'undefined' && 'randomUUID' in crypto) return `${prefix}:${crypto.randomUUID()}`
  return `${prefix}:${Date.now()}:${Math.random().toString(16).slice(2)}`
}

function canonDecision(candidate: CanonDeltaCandidate, draft: CanonDraft): CanonCandidateDecisionInput | null {
  if (!draft.action || !canonDraftIsReady(candidate, draft)) return null
  if (draft.action === 'accept') {
    return { candidate_id: candidate.id, expected_revision: candidate.revision, action: 'accept' }
  }
  if (draft.action === 'reject') {
    return {
      candidate_id: candidate.id,
      expected_revision: candidate.revision,
      action: 'reject',
      ...(draft.rejectionReason.trim() ? { rejection_reason: draft.rejectionReason.trim() } : {}),
    }
  }
  return {
    candidate_id: candidate.id,
    expected_revision: candidate.revision,
    action: 'edit',
    edited_subject_key: draft.subjectKey.trim(),
    edited_summary: draft.summary.trim(),
    edited_payload: draft.payload,
  }
}

function preferenceDecision(
  candidate: AuthorPreferenceCandidate,
  draft: PreferenceDraft,
): PreferenceCandidateDecisionInput | null {
  if (!draft.action || !preferenceDraftIsReady(draft)) return null
  if (draft.action === 'accept') {
    return { candidate_id: candidate.id, expected_revision: candidate.revision, action: 'accept' }
  }
  if (draft.action === 'reject') {
    return {
      candidate_id: candidate.id,
      expected_revision: candidate.revision,
      action: 'reject',
      ...(draft.rejectionReason.trim() ? { rejection_reason: draft.rejectionReason.trim() } : {}),
    }
  }
  return {
    candidate_id: candidate.id,
    expected_revision: candidate.revision,
    action: 'edit',
    edited_scope_kind: draft.scopeKind,
    edited_scope_value: draft.scopeValue,
    edited_dimension: draft.dimension,
    edited_compact_rule: draft.compactRule.trim(),
    edited_confidence: draft.confidence,
  }
}

const VISIBLE_LIMIT = 12
type SubmitMode = 'skip' | 'ignoreAndContinue'

function FeedbackReview({
  snapshot, project, chapter, busy: saving, writtenBeforeClues, onSubmit, onUpdate, children,
}: Pick<ChapterFeedbackPanelProps, 'project' | 'chapter'> & {
  snapshot: CanonReconciliationSnapshot
  busy: boolean
  writtenBeforeClues: number | null
  onUpdate: (next: CanonReconciliationSnapshot) => void
  onSubmit: (canon: CanonCandidateDecisionInput[], preferences: PreferenceCandidateDecisionInput[], mode?: SubmitMode) => void
  children: ReactNode
}) {
  const key = feedbackKey(project.id, chapter.id)
  const [drafts, setDrafts] = useState(() => readDrafts(key, snapshot))
  const [expanded, setExpanded] = useState(false)
  const [showClues, setShowClues] = useState(false)
  const [sending, setSending] = useState(false)
  const running = Boolean(snapshot.reading && ['queued', 'running', 'pause_requested'].includes(snapshot.reading.state))
  const busy = saving || sending || running
  const [showHistory, setShowHistory] = useState(false)
  const { reconciliation } = snapshot
  const all = [
    ...snapshot.canon_candidates.filter((item) => item.evidence.source === 'ai'),
    ...snapshot.canon_candidates.filter((item) => item.evidence.source !== 'ai'),
    ...snapshot.preference_candidates,
  ]
  const skipped = all.filter((item) => item.state === 'skipped')
  const [reviewSkipped, setReviewSkipped] = useState(() => skipped.some((item) => (
    'kind' in item ? drafts.canon[item.id]?.action : drafts.preferences[item.id]?.action
  )))
  const pending = all.filter((item) => item.state === 'candidate' || (reviewSkipped && item.state === 'skipped'))
  const clues = pending.filter((item) => 'kind' in item && item.evidence.uncertain)
  const ordinary = pending.filter((item) => !('kind' in item && item.evidence.uncertain))
  const history = all.filter((item) => !canChoose(item))
  const chosen = pending.filter((item) => (
    'kind' in item ? drafts.canon[item.id]?.action : drafts.preferences[item.id]?.action
  ))
  const offerClueActions = writtenBeforeClues !== null && !reviewSkipped && !showClues && !chosen.length
  const reviewing = reconciliation.state === 'ready' || (reconciliation.state === 'decided' && reviewSkipped)
  const overflow = ordinary.length - VISIBLE_LIMIT
  const layered = snapshot.local_rules_version != null || clues.length > 0 || snapshot.reading != null
  const conflicts = ordinary.filter((item) => 'kind' in item && item.conflicts.length && !drafts.canon[item.id]?.action)
  const acceptCount = ordinary.filter((item) => !chosen.includes(item)).length - conflicts.length
  const readingPrimary = !chosen.length && !snapshot.canon_candidates.length
  const chosenClues = clues.filter((item) => chosen.includes(item))
  const ignoredClues = chosenClues.filter((item) => drafts.canon[item.id]?.action === 'reject').length
  const canon: CanonCandidateDecisionInput[] = []
  const preferences: PreferenceCandidateDecisionInput[] = []
  for (const item of chosen) {
    if ('kind' in item) {
      const decision = canonDecision(item, drafts.canon[item.id])
      if (!decision) continue
      if (chosen.length > 1 && item.conflicts.length && decision.action !== 'reject') decision.reviewed_conflict = true
      if (chosen.length > 1 && item.evidence.uncertain && decision.action !== 'reject') decision.reviewed_clue = true
      canon.push(decision)
    } else {
      const decision = preferenceDecision(item, drafts.preferences[item.id])
      if (decision) preferences.push(decision)
    }
  }
  const rejected = [...canon, ...preferences].filter((item) => item.action === 'reject').length
  const valid = canon.length + preferences.length === chosen.length
  const topic = canon.length && preferences.length ? '' : preferences.length ? '偏好' : '事实'

  useEffect(() => {
    saveDrafts(key, snapshot, drafts)
  }, [drafts, key, snapshot])

  function chooseRemaining(action: 'accept' | 'reject') {
    const next = { canon: { ...drafts.canon }, preferences: { ...drafts.preferences } }
    for (const candidate of pending) {
      if ('kind' in candidate) {
        if (action === 'accept' && (candidate.conflicts.length > 0 || candidate.evidence.uncertain)) continue
        const draft = next.canon[candidate.id] ?? initialCanonDraft(candidate)
        if (!draft.action) next.canon[candidate.id] = { ...draft, action }
      } else {
        const draft = next.preferences[candidate.id] ?? initialPreferenceDraft(candidate)
        if (!draft.action) next.preferences[candidate.id] = { ...draft, action }
      }
    }
    setDrafts(next)
  }

  function card(candidate: CanonDeltaCandidate | AuthorPreferenceCandidate) {
    return 'kind' in candidate ? (
      <CanonCandidateCard
        key={candidate.id}
        candidate={candidate}
        approvalNumber={snapshot.approval_number ?? 1}
        draft={drafts.canon[candidate.id] ?? initialCanonDraft(candidate)}
        onChange={(draft) => setDrafts({ ...drafts, canon: { ...drafts.canon, [candidate.id]: draft } })}
      />
    ) : (
      <PreferenceCandidateCard
        key={candidate.id}
        candidate={candidate}
        draft={drafts.preferences[candidate.id] ?? initialPreferenceDraft(candidate)}
        project={project}
        chapter={chapter}
        onChange={(draft) => setDrafts({ ...drafts, preferences: { ...drafts.preferences, [candidate.id]: draft } })}
      />
    )
  }

  return (
    <div className="chapter-feedback-review">
      {snapshot.reorganized ? <p className="chapter-feedback-notice" role="status">已按新规则重新整理。</p> : null}
      {reconciliation.state !== 'stale' ? (
        <ChapterFeedbackReading
          key={reconciliation.revision}
          snapshot={snapshot}
          protectedIds={Object.keys(drafts.canon).filter((id) => drafts.canon[id].action)}
          busy={busy}
          running={running}
          onSending={setSending}
          onUpdate={onUpdate}
        />
      ) : null}
      {!reviewing || !pending.length ? children : null}
      {skipped.length > 0 ? (
        <div className="chapter-feedback-tools">
          <button type="button" aria-expanded={reviewSkipped} disabled={chosen.some((item) => item.state === 'skipped')} onClick={() => setReviewSkipped(!reviewSkipped)}>
            {reviewSkipped ? '收起已跳过的线索' : `查看已跳过的 ${skipped.length} 条线索`}
          </button>
        </div>
      ) : null}
      {reviewing && pending.length > 0 ? (
        <section aria-label="核对本章变化">
          <div className="chapter-feedback-batch">
            {offerClueActions ? (
              <p role="status">
                已写入 {writtenBeforeClues} 条；还剩 {clues.length} 条不太确定的线索未处理，已收起。
                可展开逐条判断，或直接忽略，继续写下一章。
              </p>
            ) : null}
            <div className="chapter-feedback-tools">
              {chosen.length > 0 ? (
                <button
                  type="button" className="state-primary" disabled={busy || !valid}
                  onClick={() => onSubmit(canon, preferences)}
                >提交 {chosen.length} 条{topic}决定</button>
              ) : null}
              {acceptCount > 0 ? (
                <button type="button" className={chosen.length || readingPrimary ? undefined : 'state-primary'} disabled={busy} onClick={() => chooseRemaining('accept')}>
                  {chosen.length ? '接受其余' : '全部接受'}
                </button>
              ) : null}
              {offerClueActions ? (
                <>
                  <button
                    type="button" className="state-primary" disabled={busy}
                    onClick={() => onSubmit(clues.map((item) => ({
                      candidate_id: item.id, expected_revision: item.revision, action: 'reject',
                    })), [], 'ignoreAndContinue')}
                  >忽略其余 {clues.length} 条并写下一章</button>
                  <button type="button" disabled={busy} aria-expanded={false} onClick={() => setShowClues(true)}>查看这 {clues.length} 条</button>
                </>
              ) : (
                <button
                  type="button" className={!chosen.length && !acceptCount && ordinary.length > 0 ? 'state-primary' : undefined}
                  disabled={busy || chosen.length === pending.length} onClick={() => chooseRemaining('reject')}
                >{chosen.length ? '忽略其余' : '全部忽略'}</button>
              )}
              {chosen.length ? (
                <button type="button" disabled={busy} onClick={() => setDrafts({ canon: {}, preferences: {} })}>清空选择</button>
              ) : null}
            </div>
            {!offerClueActions ? <p role="status">
              {!valid ? '请补全已选择的编辑内容。' : chosen.length > 0
                ? `将写入 ${chosen.length - rejected} 条，忽略 ${rejected} 条。`
                : '先选择，再提交。只有确认接受的内容会用于后续写作。'}
              {conflicts.length ? `有 ${conflicts.length} 条与已有事实相关，需单独核对才能接受。` : ''}
              {overflow > 0 && !expanded ? '批量操作包含收起的线索。' : ''}
              {clues.length ? `不太确定的 ${clues.length} 条需逐条接受` : ''}
              {clues.length ? chosen.length
                ? `，本次将写入 ${chosenClues.length - ignoredClues} 条，忽略 ${ignoredClues} 条。`
                : '。' : ''}
            </p> : null}
            {reconciliation.state === 'ready' ? (
              <button type="button" disabled={busy} className="chapter-feedback-skip" onClick={() => onSubmit([], [], 'skip')}>
                这一章先不处理，继续写下一章
              </button>
            ) : null}
            {reconciliation.state === 'ready' && chosen.length ? <small>跳过会清除本次选择，不会写入新事实或偏好。</small> : null}
          </div>
          <fieldset className="chapter-feedback-list" disabled={busy}>
            {ordinary.slice(0, expanded ? undefined : VISIBLE_LIMIT).map(card)}
          </fieldset>
          {overflow > 0 ? (
            <div className="chapter-feedback-tools">
              <button type="button" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
                {expanded ? '收起更多线索' : layered ? `另有 ${overflow} 条候选` : `另有 ${overflow} 条不太确定的线索`}
              </button>
            </div>
          ) : null}
          {clues.length && !offerClueActions ? (
            <>
              <div className="chapter-feedback-tools">
                <button type="button" aria-expanded={showClues} onClick={() => setShowClues(!showClues)}>
                  {showClues ? '收起不太确定的线索' : `另有 ${clues.length} 条不太确定的线索`}
                </button>
              </div>
              {showClues ? (
                <fieldset className="chapter-feedback-list" disabled={busy}>
                  <legend>可能的变化</legend>
                  <p className="chapter-feedback-clue-note">这里保留了原句，请对照正文逐条判断。全部接受不会选中这些线索。</p>
                  {clues.map(card)}
                </fieldset>
              ) : null}
            </>
          ) : null}
        </section>
      ) : null}
      {history.length ? (
        <div className="chapter-feedback-tools">
          <button type="button" aria-expanded={showHistory} onClick={() => setShowHistory(!showHistory)}>
            {showHistory ? '收起记录' : `查看 ${history.length} 条${reconciliation.state === 'stale' ? '已失效' : '已处理'}记录`}
          </button>
        </div>
      ) : null}
      {showHistory ? <div className="chapter-feedback-list">{history.map(card)}</div> : null}
    </div>
  )
}

function checkVersion(next: CanonReconciliationSnapshot | null, revision: number): CanonReconciliationSnapshot | null {
  if (!next || next.approval.chapter_revision === revision) return next
  return {
    ...next,
    reconciliation: { ...next.reconciliation, state: 'stale' },
    canon_candidates: next.canon_candidates.map((c) => canChoose(c) ? { ...c, state: 'stale' } : c),
    preference_candidates: next.preference_candidates.map((c) => canChoose(c) ? { ...c, state: 'stale' } : c),
  }
}

export function ChapterFeedbackPanel(props: ChapterFeedbackPanelProps) {
  const key = feedbackKey(props.project.id, props.chapter.id)
  return <ChapterFeedbackContent key={`${key}:${props.chapter.revision}`} {...props} />
}

function ChapterFeedbackContent({
  project,
  chapter,
  onWorkspaceChanged,
  onReconciliationChanged,
  waitingForTask,
}: ChapterFeedbackPanelProps) {
  const [snapshot, setSnapshot] = useState<CanonReconciliationSnapshot | null>(null)
  const [loadedChapterKey, setLoadedChapterKey] = useState<string | null>(null)
  const nextChapter = useContext(ChapterFeedbackNavigation)
  const panel = useRef<HTMLElement>(null)
  const storageKey = feedbackKey(project.id, chapter.id)
  const [pollingExhausted, setPollingExhausted] = useState(false)
  const [pollingRestart, setPollingRestart] = useState(0)
  const [reviewReset, setReviewReset] = useState(0)
  const [busyAction, setBusyAction] = useState<'refresh' | 'retry' | 'submit' | 'plan' | null>(null)
  const [hasRevisionConflict, setHasRevisionConflict] = useState(false)
  const [notice, setNotice] = useState<string | { written: number; ignored: number } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const decisionKeys = useRef(new Map<string, string>())
  const enterAfterDecision = useRef(false)
  const chapterKey = `${chapter.id}:${chapter.revision}`
  const activeSnapshot = loadedChapterKey === chapterKey ? snapshot : null
  const loading = chapter.status === 'approved' && loadedChapterKey !== chapterKey
  const activeError = loadedChapterKey === chapterKey ? error : null
  const activeNotice = loadedChapterKey === chapterKey ? notice : null

  const busy = busyAction !== null

  useEffect(() => {
    if (activeNotice || activeError) focusCandidateHeading(panel.current)
  }, [activeError, activeNotice])

  useEffect(() => {
    // The next action only becomes available when the refreshed workspace renders.
    if (!enterAfterDecision.current || busy) return
    enterAfterDecision.current = false
    if (nextChapter && !nextChapter.disabled && activeSnapshot?.reconciliation.state === 'decided'
      && activeSnapshot.rolling_plan_replenishment?.state !== 'candidate') {
      nextChapter.enter()
    }
  }, [activeSnapshot, busy, nextChapter])

  function rememberKey(identity: string): string {
    const existing = decisionKeys.current.get(identity)
    if (existing) return existing
    const next = idempotencyKey('canon-feedback')
    decisionKeys.current.set(identity, next)
    return next
  }

  function acceptSnapshot(next: CanonReconciliationSnapshot | null) {
    setSnapshot(checkVersion(next, chapter.revision))
    setReviewReset((n) => n + 1)
    setLoadedChapterKey(chapterKey)
    if (!next || next.reconciliation.state === 'stale') clearDrafts(storageKey)
  }

  const updateReading = useCallback((next: CanonReconciliationSnapshot) => {
    setSnapshot((current) => {
      if (current && current.reconciliation.revision > next.reconciliation.revision) return current
      return checkVersion(next, chapter.revision)
    })
  }, [chapter.revision])

  useEffect(() => {
    if (chapter.status !== 'approved') {
      clearDrafts(storageKey)
      return undefined
    }

    let active = true
    let timer: number | undefined
    let pendingPolls = 0

    async function load() {
      try {
        const next = hasFeedbackDrafts(storageKey)
          ? await api.getLatestCanonReconciliation(project.id, chapter.id, true)
          : await api.getLatestCanonReconciliation(project.id, chapter.id)
        if (!active) return
        setSnapshot(checkVersion(next, chapter.revision))
        setLoadedChapterKey(`${chapter.id}:${chapter.revision}`)
        if (!next || !['ready', 'decided'].includes(next.reconciliation.state)) clearDrafts(storageKey)
        setPollingExhausted(false)
        setHasRevisionConflict(false)
        setNotice(null)
        setError(null)

        // While the rail polls the task, reload the details once its blocked flag changes.
        if (waitingForTask || next?.reconciliation.state !== 'pending' || next.approval.chapter_revision !== chapter.revision) return
        if (pendingPolls >= MAX_PENDING_POLLS) {
          setPollingExhausted(true)
          return
        }
        pendingPolls += 1
        timer = window.setTimeout(() => { void load() }, document.hidden ? 10_000 : PENDING_POLL_INTERVAL_MS)
      } catch (caught) {
        if (!active) return
        setSnapshot(null)
        setHasRevisionConflict(true)
        setLoadedChapterKey(`${chapter.id}:${chapter.revision}`)
        setError(authorMessage(caught instanceof Error ? caught.message : null, '读取定稿整理任务失败'))
      }
    }

    void load()

    return () => {
      active = false
      if (timer !== undefined) window.clearTimeout(timer)
    }
  }, [chapter.id, chapter.revision, chapter.status, pollingRestart, project.id, storageKey, waitingForTask])

  const retryReconciliation = useCallback(async () => {
    if (busy || !activeSnapshot || activeSnapshot.reconciliation.state !== 'failed') return
    setBusyAction('retry')
    setPollingExhausted(false)
    setNotice(null)
    setError(null)
    try {
      await api.retryJob(activeSnapshot.reconciliation.job_id)
      setLoadedChapterKey(null)
      setPollingRestart((current) => current + 1)
    } catch (caught) {
      setError(authorMessage(caught instanceof Error ? caught.message : null, '重试定稿整理任务失败'))
    } finally {
      setBusyAction(null)
    }
  }, [activeSnapshot, busy])

  const failure = activeSnapshot?.reconciliation.state === 'failed'
    ? activeError ?? authorMessage(activeSnapshot.reconciliation.error_message, '定稿整理失败，请稍后重试。')
    : null
  const pending = activeSnapshot?.reconciliation.state === 'pending' || (loading && pollingRestart > 0)
  useEffect(() => {
    if (!onReconciliationChanged) return
    if (failure) onReconciliationChanged({ reason: failure, retry: retryReconciliation, retrying: busy })
    else onReconciliationChanged(pending ? 'pending' : null)
    return () => onReconciliationChanged(null)
  }, [busy, failure, onReconciliationChanged, pending, retryReconciliation])

  async function refreshSnapshot() {
    setBusyAction('refresh')
    setError(null)
    try {
      const [next, workspace] = await Promise.all([
        api.getLatestCanonReconciliation(project.id, chapter.id, hasFeedbackDrafts(storageKey)),
        api.getProjectSummary(project.id),
      ])
      acceptSnapshot(next)
      onWorkspaceChanged(workspace)
      setHasRevisionConflict(false)
    } catch (caught) {
      setError(authorMessage(caught instanceof Error ? caught.message : null, '刷新定稿整理任务失败'))
    } finally {
      setBusyAction(null)
    }
  }

  function handleDecisionFailure(caught: unknown, fallback: string) {
    if (caught instanceof ApiError && caught.status === 409) {
      setHasRevisionConflict(true)
      setError('候选已有新版本。请先核对本地编辑，刷新后失效的选择将清除。')
      return
    }
    setError(authorMessage(caught instanceof Error ? caught.message : null, fallback))
  }

  async function submitDecisions(
    canon: CanonCandidateDecisionInput[], preferences: PreferenceCandidateDecisionInput[], mode?: SubmitMode,
  ) {
    const skip = mode === 'skip'
    if (busy || !activeSnapshot || (!skip && !canon.length && !preferences.length)) return
    const reconciliation = activeSnapshot.reconciliation
    if (reconciliation.state !== 'ready' && (skip || reconciliation.state !== 'decided')) return
    const payload = {
      reconciliation_id: reconciliation.id,
      expected_reconciliation_revision: reconciliation.revision,
      canon_decisions: canon,
      preference_decisions: preferences,
      ...(skip ? { skip_remaining: true } : {}),
    }
    setBusyAction('submit')
    setHasRevisionConflict(false)
    setNotice(null)
    setError(null)
    let submitted = false
    try {
      await api.decideCanonReconciliation(project.id, reconciliation.id, {
        ...payload,
        idempotency_key: rememberKey(JSON.stringify(payload)),
      })
      submitted = true
      clearDrafts(storageKey)
      const [next, workspace] = await Promise.all([
        api.getLatestCanonReconciliation(project.id, chapter.id),
        api.getProjectSummary(project.id),
      ])
      if (!next) throw new Error('暂时无法读取结果。')
      acceptSnapshot(next)
      onWorkspaceChanged(workspace)
      const ignored = [...canon, ...preferences].filter((decision) => decision.action === 'reject').length
      enterAfterDecision.current = mode === 'ignoreAndContinue' && next.reconciliation.id === reconciliation.id
      if (skip) setNotice('本章已跳过，随时可以回来补选。')
      else if (mode === 'ignoreAndContinue') setNotice(`已忽略剩余 ${ignored} 条线索。`)
      else setNotice({ written: canon.length + preferences.length - ignored, ignored })
    } catch (caught) {
      if (submitted) {
        setSnapshot(null)
        setHasRevisionConflict(true)
        setError('决定已保存，请刷新查看下一步。')
      } else {
        handleDecisionFailure(caught, '提交失败，请稍后重试。')
      }
    } finally {
      setBusyAction(null)
    }
  }

  async function adoptRollingPlan() {
    const replenishment = activeSnapshot?.rolling_plan_replenishment
    if (!replenishment || replenishment.state !== 'candidate') return
    const identity = [
      'rolling-plan',
      replenishment.id,
      replenishment.revision,
      replenishment.plans_sha256,
    ].join(':')
    setBusyAction('plan')
    setNotice(null)
    setError(null)
    try {
      const updated = await api.adoptRollingPlanReplenishment(
        project.id,
        replenishment.id,
        replenishment.revision,
        replenishment.plans_sha256,
        rememberKey(identity),
      )
      setSnapshot((current) => current ? { ...current, rolling_plan_replenishment: updated } : current)
      onWorkspaceChanged(await api.getProjectSummary(project.id))
      setNotice(`已采用未来 ${updated.plans.length} 章滚动计划。`)
    } catch (caught) {
      handleDecisionFailure(caught, '滚动计划采用失败')
    } finally {
      setBusyAction(null)
    }
  }

  if (chapter.status !== 'approved') return null

  const reconciliationState = activeSnapshot?.reconciliation.state
  const preferenceCount = activeSnapshot?.preference_candidates.filter((item) => item.state === 'candidate').length ?? 0
  const pendingCanon = activeSnapshot?.canon_candidates.filter((item) => item.state === 'candidate') ?? []
  const onlyClues = reconciliationState === 'ready' && !preferenceCount && pendingCanon.length > 0
    && pendingCanon.every((item) => item.evidence.uncertain)
  const submitted = typeof activeNotice === 'object' ? activeNotice : null
  const noticeText = typeof activeNotice === 'string' ? activeNotice
    : submitted ? `已写入 ${submitted.written} 条，忽略 ${submitted.ignored} 条。` : null
  const totalWritten = activeSnapshot
    ? activeSnapshot.canon_candidates.filter((item) => item.state === 'accepted').length
      + activeSnapshot.preference_candidates.filter((item) => item.state === 'confirmed').length
    : 0
  const showCandidates = reconciliationState === 'ready'
    || reconciliationState === 'decided'
    || reconciliationState === 'stale'
  const statusLabel = reconciliationState === 'ready'
    ? onlyClues ? '剩余线索待判断' : '等待确认'
    : reconciliationState === 'decided'
      ? '已处理'
      : reconciliationState === 'stale'
        ? '版本失效'
        : reconciliationState === 'failed'
          ? '任务失败'
          : '后台整理'
  const replenishment = activeSnapshot?.rolling_plan_replenishment ?? null

  return (
    <section
      ref={panel}
      id="director-stage-feedback"
      className="chapter-feedback-panel director-stage-target"
      aria-labelledby="chapter-feedback-title"
      tabIndex={-1}
    >
      <div className="pulse-heading">
        <h3 id="chapter-feedback-title">这一章留下了什么</h3>
        <span>{statusLabel}</span>
      </div>

      {loading ? <p className="chapter-feedback-status" role="status">正在读取定稿整理任务…</p> : null}

      {!loading && activeSnapshot === null && activeError === null ? (
        <p className="chapter-feedback-status">这次定稿尚未生成事实与偏好候选。</p>
      ) : null}

      {activeSnapshot?.reconciliation.state === 'pending' ? (
        <div className="chapter-feedback-job" role="status">
          <strong>正在从最终正文整理事实与作者偏好</strong>
          <p>候选完成前不会改动正式设定或后续章节上下文。</p>
          {pollingExhausted ? (
            <div className="chapter-feedback-job-wait">
              <small>任务仍在后台运行，你可以稍后刷新结果。</small>
              <button type="button" disabled={busy} onClick={() => { void refreshSnapshot() }}>刷新结果</button>
            </div>
          ) : null}
        </div>
      ) : null}

      {activeSnapshot?.reconciliation.state === 'ready' && !onlyClues ? (
        <p className="chapter-feedback-status" role="status">
          已生成 {pendingCanon.length} 条事实{preferenceCount ? `与 ${preferenceCount} 条偏好` : ''}候选。
          <small>同一对象的同类变化只列最后一次，请对照正文核实。</small>
          {activeSnapshot.canon_candidates.filter((item) => item.evidence.source !== 'ai').length >= 100 ? <small>本地规则最多列出 100 条候选，可能有遗漏。</small> : null}
        </p>
      ) : null}

      {activeSnapshot?.reconciliation.state === 'decided' ? (
        <p className="chapter-feedback-status">{activeSnapshot.canon_candidates.length + activeSnapshot.preference_candidates.length ? '本章处理完成。' : '本章没有需要确认的新事实或偏好。'}</p>
      ) : null}

      {activeSnapshot?.reconciliation.state === 'stale' ? (
        <p className="chapter-feedback-warning" role="alert">正文版本已变化，这批候选只能查看，不能再写入正式设定。</p>
      ) : null}

      {activeSnapshot?.reconciliation.state === 'failed' ? (
        <div className="chapter-feedback-warning" role="alert">
          <p>{failure}</p>
          <button type="button" disabled={busy} onClick={() => { void retryReconciliation() }}>
            {busyAction === 'retry' ? '正在重试…' : '重试定稿回流'}
          </button>
        </div>
      ) : null}

      {noticeText && !onlyClues ? <p className="chapter-feedback-notice" role="status">{noticeText}</p> : null}
      {activeError && !failure ? (
        <div className="chapter-feedback-warning" role="alert">
          <p>{activeError}</p>
          {hasRevisionConflict ? <button type="button" disabled={busy} onClick={() => { void refreshSnapshot() }}>刷新候选</button> : null}
        </div>
      ) : null}

      {showCandidates && activeSnapshot ? (
        <FeedbackReview
          key={`${activeSnapshot.reconciliation.id}:${reviewReset}`}
          snapshot={activeSnapshot}
          writtenBeforeClues={onlyClues ? totalWritten || submitted?.written || 0 : null}
          project={project}
          chapter={chapter}
          busy={busy}
          onSubmit={submitDecisions}
          onUpdate={updateReading}
        >
          {reconciliationState === 'decided' && replenishment?.state !== 'candidate' && nextChapter ? (
            <div className="chapter-feedback-submit">
              <small>定稿已保存，可以接着写了。</small>
              <button type="button" className={activeSnapshot.canon_candidates.length ? 'state-primary' : undefined} disabled={busy || nextChapter.disabled} onClick={nextChapter.enter}>进入下一章</button>
            </div>
          ) : null}
          {replenishment && reconciliationState !== 'stale' && replenishment.state !== 'not_needed' ? (
            <section className="chapter-feedback-plan" data-state={replenishment.state} aria-labelledby="chapter-feedback-plan-title">
              <div className="chapter-feedback-section-heading">
                <div><h4 id="chapter-feedback-plan-title">补齐后续章节计划</h4></div>
                <span>{replenishment.state === 'candidate' ? '等待采用' : replenishment.state === 'adopted' ? '已采用' : '未写入'}</span>
              </div>
              {replenishment.state === 'candidate' ? (
                <div className="chapter-feedback-submit">
                  <small>点击采用后才会建立后续章节。</small>
                  <button type="button" className="state-primary" disabled={busy} onClick={() => { void adoptRollingPlan() }}>
                    {busyAction === 'plan' ? '正在采用…' : `采用未来 ${replenishment.plans.length} 章计划`}
                  </button>
                </div>
              ) : null}
              {replenishment.plans.length > 0 ? (
                <ol>
                  {replenishment.plans.map((plan) => (
                    <li key={plan.chapter_number}>
                      <span>第 {plan.chapter_number} 章</span>
                      <strong>{plan.title}</strong>
                      <p>{plan.reader_promise}</p>
                      <small>{plan.state_change} · {plan.ending_cliffhanger}</small>
                    </li>
                  ))}
                </ol>
              ) : (
                <p className="chapter-feedback-empty">{authorMessage(replenishment.blocked_reason, '当前无需补充后续章节。')}</p>
              )}
            </section>
          ) : null}
        </FeedbackReview>
      ) : null}
      {activeSnapshot?.reconciliation.preference_skip_reason && reconciliationState === 'ready' ? (
        <p className="chapter-feedback-empty">
          {authorMessage(activeSnapshot.reconciliation.preference_skip_reason, '本章没有需要确认的写作偏好。')}
        </p>
      ) : null}
    </section>
  )
}
