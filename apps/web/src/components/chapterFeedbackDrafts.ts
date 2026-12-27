import type {
  AuthorPreferenceCandidate,
  AuthorPreferenceDimension,
  CanonDecisionAction,
  CanonDeltaCandidate,
  CanonPayload,
  CanonReconciliationSnapshot,
  PreferenceScopeKind,
} from '@mozhou/contracts'

export interface CanonDraft {
  action: CanonDecisionAction | null
  subjectKey: string
  summary: string
  payload: CanonPayload
  rejectionReason: string
}

export interface PreferenceDraft {
  action: CanonDecisionAction | null
  scopeKind: PreferenceScopeKind
  scopeValue: string
  dimension: AuthorPreferenceDimension
  compactRule: string
  confidence: number
  rejectionReason: string
}

export interface FeedbackDrafts {
  canon: Record<string, CanonDraft>
  preferences: Record<string, PreferenceDraft>
}

export function canChoose(candidate: CanonDeltaCandidate | AuthorPreferenceCandidate) {
  return candidate.state === 'candidate' || candidate.state === 'skipped'
}

export function authorMessage(error: unknown, fallback: string) {
  const text = error instanceof Error ? error.message : error
  return typeof text === 'string' && /[一-龥]/.test(text)
    && !/[a-z]+_[a-z]+|[a-f0-9]{8}-[a-f0-9]{4}-|[a-f0-9]{32,}/i.test(text) ? text : fallback
}

export function cleanSummary(summary: string) {
  // Older local analyses embedded extraction warnings in the fact itself.
  return summary.replace(/^(?:(?:同一对象仅保留最后一次变化，请核对前序事件|主体待核对，未生成对应人物事实|本类已达 \d+ 条上限，仍可能遗漏|已达事实候选总计上限 \d+ 条，仍可能遗漏)；)+/, '')
}

export function initialCanonDraft(candidate: CanonDeltaCandidate): CanonDraft {
  return {
    action: null,
    subjectKey: candidate.subject_key,
    summary: cleanSummary(candidate.summary),
    payload: { ...candidate.payload },
    rejectionReason: '',
  }
}

export function initialPreferenceDraft(candidate: AuthorPreferenceCandidate): PreferenceDraft {
  return {
    action: null,
    scopeKind: candidate.scope_kind,
    scopeValue: candidate.scope_value,
    dimension: candidate.dimension,
    compactRule: candidate.compact_rule,
    confidence: candidate.confidence,
    rejectionReason: '',
  }
}

export function feedbackVersion(snapshot: CanonReconciliationSnapshot) {
  const { id, revision } = snapshot.reconciliation
  return `${id}:${revision}:${snapshot.approval.chapter_revision}`
}

export function feedbackKey(projectId: string, chapterId: string) {
  return `mozhou:chapter-feedback:${projectId}:${chapterId}`
}

export function hasFeedbackDrafts(key: string) {
  try {
    return Boolean(localStorage.getItem(key))
  } catch {
    return false
  }
}

function validAction(draft: CanonDraft | PreferenceDraft) {
  return draft && (draft.action === 'accept' || draft.action === 'edit' || draft.action === 'reject')
    && typeof draft.rejectionReason === 'string'
}

export function readDrafts(key: string, snapshot: CanonReconciliationSnapshot): FeedbackDrafts {
  const result: FeedbackDrafts = { canon: {}, preferences: {} }
  try {
    const json = localStorage.getItem(key)
    if (!json) return result
    const saved = JSON.parse(json)
    const { reconciliation, reading, approval } = snapshot
    const justMerged = reading?.base_revision === reconciliation.revision - 1
      && (reading.state === 'succeeded' || reading.state === 'running')
      && saved.version === `${reconciliation.id}:${reading.base_revision}:${approval.chapter_revision}`
    if (saved.version !== feedbackVersion(snapshot) && !justMerged) return result
    for (const candidate of snapshot.canon_candidates.filter(canChoose)) {
      const draft: CanonDraft = saved.canon?.[candidate.id]
      if (saved.revisions?.[candidate.id] !== candidate.revision || !validAction(draft)) continue
      if (typeof draft.summary !== 'string' || typeof draft.subjectKey !== 'string' || !draft.payload) continue
      const payload = draft.payload as unknown as Record<string, unknown>
      if (Object.keys(candidate.payload).every((field) => (
        field === 'event_year' ? payload[field] === null || Number.isInteger(payload[field]) : typeof payload[field] === 'string'
      ))) result.canon[candidate.id] = draft
    }
    for (const candidate of snapshot.preference_candidates.filter(canChoose)) {
      const draft: PreferenceDraft = saved.preferences?.[candidate.id]
      if (saved.revisions?.[candidate.id] !== candidate.revision || !validAction(draft)) continue
      if (typeof draft.compactRule === 'string' && typeof draft.scopeValue === 'string'
        && typeof draft.dimension === 'string' && typeof draft.scopeKind === 'string'
        && Number.isFinite(draft.confidence)) result.preferences[candidate.id] = draft
    }
  } catch {
    // Corrupt or unavailable storage must not prevent reviewing the chapter.
  }
  return result
}

export function saveDrafts(key: string, snapshot: CanonReconciliationSnapshot, drafts: FeedbackDrafts) {
  try {
    const canon = Object.fromEntries(Object.entries(drafts.canon).filter(([, draft]) => draft.action))
    const preferences = Object.fromEntries(Object.entries(drafts.preferences).filter(([, draft]) => draft.action))
    if (!Object.keys(canon).length && !Object.keys(preferences).length) {
      localStorage.removeItem(key)
      return
    }
    const revisions = Object.fromEntries([...snapshot.canon_candidates, ...snapshot.preference_candidates]
      .map((item) => [item.id, item.revision]))
    localStorage.setItem(key, JSON.stringify({ version: feedbackVersion(snapshot), revisions, canon, preferences }))
  } catch {
    // Keep the choices in memory when storage is full or disabled.
  }
}

export function clearDrafts(key: string) {
  try {
    localStorage.removeItem(key)
  } catch {
    // Storage may be disabled.
  }
}
