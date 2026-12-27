import { describe, expect, it } from 'vitest'

import { authorLabel, formatCost, jobLabel, reviewCounts } from './authorLabels'
import { outcomeText, sandboxText } from './sandboxLabels'

describe('author-facing labels', () => {
  it('does not expose unknown keys or reuse the last running step for terminal tasks', () => {
    expect(authorLabel('unknown_internal_key')).toBe('未知状态')
    expect(jobLabel({ state: 'running', current_step: '等待 candidate_ready' })).toBe('进行中')
    expect(authorLabel('INT')).toBe('内景')
    expect(authorLabel('medium')).toBe('中')
    expect(authorLabel('author_kept_ai_candidate')).toBe('作者保留了候选内容')
    for (const state of ['cancelled', 'failed', 'succeeded', 'interrupted'] as const) {
      expect(jobLabel({ state, current_step: '仍在生成' })).toBe(authorLabel(state))
    }
    expect(reviewCounts([{ severity: 'warning' }, { severity: 'info' }])).toBe('严重 0 · 警告 1 · 提示 1')
  })

  it('distinguishes missing prices from an actual zero and a small positive estimate', () => {
    expect(formatCost(null)).toBe('未配置价格，无法估算')
    expect(formatCost(0)).toBe('约 US$ 0.0000')
    expect(formatCost(1)).toBe('约 US$ 0.000001')
  })

  it('reads legacy outcomes without mutating frozen replay data', () => {
    const outcome = Object.freeze({
      actor_id: 'bank', summary: '地方银行在南平执行“investigate”；行动改变了可用资源或局势动量。',
      resource_changes: { intelligence: -1 }, relationship_changes: { regulator: 5 },
      location_change: null, momentum_change: 2, confidence: 0.72,
    })
    expect(outcomeText(outcome, [])).toBe('地方银行在南平执行“打探”；情报减少 1，与行业主管部门的关系值增加 5，局势动量增加 2。')
    expect(sandboxText('变量“降价”设为“True”，停市为 false', [])).toBe('变量“降价”设为“发生”，停市为 不发生')
    expect(outcome.summary).toContain('investigate')
  })
})
