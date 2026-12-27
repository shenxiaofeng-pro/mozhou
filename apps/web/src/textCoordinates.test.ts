import { describe, expect, it } from 'vitest'
import { changedTextRange, toApiTextRange, toCodePointOffset, toUtf16Offset } from './textCoordinates'

describe('text coordinate boundary', () => {
  it.each(['甲乙丙', '甲𠮷乙丙', '甲😀乙丙丁', 'A😀𠮷乙\n结尾'])('round-trips complete characters in %s', (text) => {
    for (let offset = 0; offset <= Array.from(text).length; offset += 1) {
      expect(toCodePointOffset(text, toUtf16Offset(text, offset))).toBe(offset)
    }
    const start = text.indexOf('乙')
    const range = toApiTextRange(text, { start, end: start + 1 })
    expect(Array.from(text).slice(range.start_char, range.end_char).join('')).toBe('乙')
  })
  it('rejects half characters and invalid ranges instead of guessing', () => {
    expect(() => toCodePointOffset('甲😀乙', 2)).toThrow('完整字符')
    expect(() => toUtf16Offset('甲😀乙', 4)).toThrow()
    expect(() => toApiTextRange('甲', { start: 1, end: 0 })).toThrow()
  })
  it('edits full emoji even when their high surrogate is identical', () => {
    expect(changedTextRange('甲😀乙', '甲😁乙')).toEqual({ start: 1, end: 3, replacement: '😁' })
    expect(changedTextRange('甲😀乙', '甲😀新乙')).toEqual({ start: 3, end: 3, replacement: '新' })
    expect(changedTextRange('甲😀乙', '甲😀乙')).toBeNull()
  })
})
