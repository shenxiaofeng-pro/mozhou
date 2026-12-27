export function focusCandidateHeading(target: HTMLElement | null) {
  const active = document.activeElement
  if (!target || target.closest('[inert], [hidden], details:not([open]), .director-surface[data-open="false"]')) return
  if (active?.matches('textarea, input, select, [contenteditable="true"]')) return
  if (target.tabIndex < 0) target.tabIndex = -1
  target.focus({ preventScroll: true })
  target.scrollIntoView?.({
    block: target.closest('.book-director') ? 'center' : 'start',
    behavior: window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth',
  })
}
