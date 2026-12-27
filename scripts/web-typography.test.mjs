import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('../apps/web/src/', import.meta.url))

function undersized(css) {
  const problems = []
  for (const [declaration, value] of css.matchAll(/(?:\bfont(?:-size)?|--text-[\w-]+)\s*:\s*([^;}]+)/gi)) {
    for (const [, size, unit] of value.matchAll(/(\d*\.?\d+)(rem|px|em)\b/gi)) {
      if (Number(size) * (unit.toLowerCase() === 'px' ? 1 : 16) < 12) problems.push(declaration)
    }
    if (/^0(?:\s|$)/.test(value)) problems.push(declaration)
  }
  return problems
}

test('detects small type in tokens, shorthand and responsive rules', () => {
  assert.equal(undersized('--text-xs: .7rem; font: 600 11px/1 sans-serif; font-size: clamp(.65rem, 2vw, 1rem); font-size: 0;').length, 4)
  assert.deepEqual(undersized('font: 600 .75rem/1.2 serif; font-size: 12px;'), [])
})

test('web styles keep text at least 12px at the default root size', () => {
  const files = readdirSync(root, { recursive: true }).filter((name) => name.endsWith('.css'))
  assert.ok(files.includes('styles.css'))
  assert.deepEqual(files.flatMap((file) => undersized(readFileSync(join(root, file), 'utf8'))
    .map((rule) => file + ' ' + rule)), [])
})
