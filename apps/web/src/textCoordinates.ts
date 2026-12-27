/** DOM selections use UTF-16 units; all API *_char offsets use Unicode code points. */
export function toCodePointOffset(text: string, offset: number): number {
  if (!Number.isInteger(offset) || offset < 0 || offset > text.length) throw new Error('选区范围无效。')
  const before = text.charCodeAt(offset - 1)
  const after = text.charCodeAt(offset)
  if (before >= 0xd800 && before <= 0xdbff && after >= 0xdc00 && after <= 0xdfff) {
    throw new Error('选区不能截断一个完整字符，请重新选择。')
  }
  return Array.from(text.slice(0, offset)).length
}

export function toUtf16Offset(text: string, offset: number): number {
  const characters = Array.from(text)
  if (!Number.isInteger(offset) || offset < 0 || offset > characters.length) throw new Error('选区范围无效。')
  return characters.slice(0, offset).join('').length
}

export function toApiTextRange(text: string, range: { start: number; end: number }) {
  if (range.end < range.start) throw new Error('选区范围无效。')
  return { start_char: toCodePointOffset(text, range.start), end_char: toCodePointOffset(text, range.end) }
}

/** Compute a minimal edit without splitting surrogate pairs shared by different emoji. */
export function changedTextRange(before: string, after: string) {
  if (before === after) return null
  const left = Array.from(before)
  const right = Array.from(after)
  let start = 0
  while (start < left.length && start < right.length && left[start] === right[start]) start += 1
  let leftEnd = left.length
  let rightEnd = right.length
  while (leftEnd > start && rightEnd > start && left[leftEnd - 1] === right[rightEnd - 1]) {
    leftEnd -= 1
    rightEnd -= 1
  }
  return { start: toUtf16Offset(before, start), end: toUtf16Offset(before, leftEnd), replacement: right.slice(start, rightEnd).join('') }
}
