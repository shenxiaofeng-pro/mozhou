import type { Job } from '@mozhou/contracts'

export type CraftJobRecoveryAction = 'resume' | 'reconnect_model' | 're_preflight'

const craftPatternWorkflows = new Set([
  'craft_pattern_analysis_v2',
  'craft_pattern_fusion_v2',
])

const freshPreflightErrorCodes = new Set([
  'restored_requires_resubmission',
  'profile_changed',
  'craft_source_changed',
  'preflight_cache_changed',
])

type RecoverableJob = Pick<Job, 'kind' | 'workflow' | 'error_code'>

export function isCraftPatternJob(job: Pick<Job, 'workflow'>): boolean {
  return craftPatternWorkflows.has(job.workflow)
}

export function supportsFreshPreflight(job: Pick<Job, 'kind' | 'workflow'>): boolean {
  return isCraftPatternJob(job) || job.kind === 'pattern_adaptation'
}

export function craftJobRecoveryAction(job: RecoverableJob): CraftJobRecoveryAction {
  if (!supportsFreshPreflight(job) || job.error_code === null) return 'resume'
  if (freshPreflightErrorCodes.has(job.error_code)) return 're_preflight'
  if (isCraftPatternJob(job) && job.error_code === 'profile_not_active') {
    return 'reconnect_model'
  }
  return 'resume'
}
