import type { Job, ReviewDimension, ReviewSeverity } from '@mozhou/contracts'

export const reviewDimensions: Record<ReviewDimension, string> = {
  continuity: '连续性', serial_rhythm: '连载节奏', character: '人物', realism: '现实性',
  rebirth_logic: '世界机制 / 重生逻辑', style: '文风', format: '格式',
}
export const severityLabels = { critical: '严重', warning: '警告', info: '提示' } as const

export function reviewCounts(items: { severity: ReviewSeverity }[]) {
  return (Object.keys(severityLabels) as ReviewSeverity[]).map((severity) =>
    severityLabels[severity] + ' ' + items.filter((item) => item.severity === severity).length,
  ).join(' · ')
}

const labels: Record<string, string> = {
  state_change: '状态变化', open_thread: '待回收的伏笔',
  local: '本地处理', openai: 'OpenAI', openai_compatible: '兼容线路', unavailable: '未连接',
  created: '已建立', outline_ready: '章纲已就绪', candidate_ready: '候选已就绪',
  reviewed: '已审校', adopted: '已采用', rejected: '已拒绝', approved: '已批准', candidate: '待确认',
  high: '高', medium: '中', low: '低', character: '人物', resource: '资源', prop: '道具',
  location: '场景', INT: '内景', EXT: '外景', 'INT/EXT': '内外景',
  queued: '排队中', running: '进行中', pause_requested: '正在停止',
  succeeded: '已完成', cancelled: '已取消', failed: '任务失败', interrupted: '任务中断',
  empty_chapter: '有章节没有正文。', long_chapter: '有章节较长，请核对分章。',
  oversized_chapter_split: '超长章节已拆分，请核对分章。',
  no_chapter_headings: '没有识别到章节标题。', unrecognized_preamble: '首章之前还有未归入章节的文字。',
  encoding_confirmation_required: '请核对文件编码，确认正文没有乱码。',
  author_kept_ai_candidate: '作者保留了候选内容',
}

export function authorLabel(key: string) {
  return Object.hasOwn(labels, key) ? labels[key] : '未知状态'
}

export function jobLabel(job: Pick<Job, 'state' | 'current_step'>) {
  if (['queued', 'running', 'pause_requested'].includes(job.state) && job.current_step) {
    const step = job.current_step
    return /[\u4e00-\u9fff]/.test(step) && !/[a-z]+_[a-z]+|[a-f0-9]{8}-[a-f0-9]{4}-|[a-f0-9]{32,}/i.test(step)
      ? step : authorLabel(job.state)
  }
  return authorLabel(job.state)
}

export function formatCost(value: number | null) {
  if (value === null) return '未配置价格，无法估算'
  return '约 US$ ' + (value / 1_000_000).toFixed(value % 100 === 0 ? 4 : 6)
}
