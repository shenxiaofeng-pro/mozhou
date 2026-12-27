import type { SandboxActor, SandboxOutcome } from '@mozhou/contracts'

const terms: Record<string, string> = {
  investigate: '打探', negotiate: '谈判', trade: '交易', invest: '投入', publicize: '造势',
  mobilize: '调集', observe: '观察', relocate: '转移',
  diplomacy: '外交', mobility: '机动', organization: '组织', media: '传播', commerce: '商贸',
  influence: '影响力', intelligence: '情报', capital: '资金', logistics: '后勤', goods: '物资',
  total_momentum: '总动量', remaining_resources: '剩余资源', relationship_balance: '关系总值',
  true: '发生', false: '不发生', bank: '地方银行', regulator: '行业主管部门',
}

// Persisted summaries from older engines contain action names and actor keys.
// Resolve against the frozen cast, including custom actors, without changing replay inputs.
export function sandboxText(text: string, actors: SandboxActor[]) {
  return text.replace(/\b[a-zA-Z][\w-]*\b/g, (key) => {
    const word = key.toLowerCase()
    if (word === 'ai') return 'AI'
    return actors.find((actor) => actor.id === key)?.name
      ?? (Object.hasOwn(terms, word) ? terms[word] : '未知状态')
  })
}

export function outcomeText(outcome: SandboxOutcome, actors: SandboxActor[]) {
  const describe = (name: string, amount: number) =>
    name + (amount > 0 ? '增加 ' : '减少 ') + Math.abs(amount)
  const changes = [
    ...Object.entries(outcome.resource_changes).filter(([, n]) => n)
      .map(([key, n]) => describe(sandboxText(key, actors), n)),
    ...Object.entries(outcome.relationship_changes).filter(([, n]) => n)
      .map(([key, n]) => describe('与' + (actors.find((item) => item.id === key)?.name ?? sandboxText(key, actors)) + '的关系值', n)),
  ]
  if (outcome.location_change) changes.push('转移至' + outcome.location_change)
  if (outcome.momentum_change) changes.push(describe('局势动量', outcome.momentum_change))
  return sandboxText(outcome.summary, actors).replace('行动改变了可用资源或局势动量', () =>
    changes.join('，') || '资源和局势均未变化')
}
