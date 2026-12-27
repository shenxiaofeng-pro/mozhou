import { useEffectEvent, useLayoutEffect, type RefObject } from 'react'

interface DialogLayer {
  dialog: HTMLElement
  close: () => void
  previous: HTMLElement | null
}

const dialogs: DialogLayer[] = []
const background = new Map<HTMLElement, { inert: boolean; hidden: string | null }>()
const focusableSelector = 'button, a[href], input, select, textarea, summary, [tabindex]'

export function getDialogFocusable(dialog: HTMLElement) {
  return [...dialog.querySelectorAll<HTMLElement>(focusableSelector)].filter((element) => {
    const style = window.getComputedStyle(element)
    for (let ancestor = element.parentElement; ancestor && ancestor !== dialog; ancestor = ancestor.parentElement) {
      if (ancestor.tagName === 'DETAILS' && !ancestor.hasAttribute('open')
        && !ancestor.querySelector(':scope > summary')?.contains(element)) return false
      const ancestorStyle = window.getComputedStyle(ancestor)
      if (ancestorStyle.display === 'none' || ancestorStyle.visibility === 'hidden') return false
    }
    return (element.tabIndex >= 0 || (element.tagName === 'SUMMARY' && !element.hasAttribute('tabindex'))) && !element.matches(':disabled')
      && !element.closest('[inert], [hidden]')
      && style.display !== 'none' && style.visibility !== 'hidden'
  })
}

function focusFirst(dialog: HTMLElement) {
  (getDialogFocusable(dialog)[0] ?? dialog).focus()
}

function onKeyDown(event: KeyboardEvent) {
  const top = dialogs.at(-1)
  if (!top || event.isComposing || event.keyCode === 229) return
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    if (!event.repeat) top.close()
    return
  }
  if (event.key !== 'Tab') return
  const { dialog } = top
  const items = getDialogFocusable(dialog)
  const first = items[0]
  const last = items.at(-1)
  const active = document.activeElement
  if (!first || !last) {
    event.preventDefault()
    dialog.focus()
  } else if (event.shiftKey && (active === first || active === dialog || !dialog.contains(active))) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && (active === last || !dialog.contains(active))) {
    event.preventDefault()
    first.focus()
  }
}

function onFocus(event: FocusEvent) {
  const dialog = dialogs.at(-1)?.dialog
  if (dialog && event.target instanceof Node && !dialog.contains(event.target)) focusFirst(dialog)
}

// Rebuild from the top layer so portals and previously mounted siblings can become active.
function syncBackground() {
  for (const [element, original] of background) {
    element.inert = original.inert
    element.toggleAttribute('inert', original.inert)
    if (original.hidden === null) element.removeAttribute('aria-hidden')
    else element.setAttribute('aria-hidden', original.hidden)
  }
  background.clear()
  const dialog = dialogs.at(-1)?.dialog
  if (!dialog) return
  for (let node: HTMLElement | null = dialog; node?.parentElement && node !== document.body; node = node.parentElement) {
    for (const sibling of node.parentElement.children) {
      if (!(sibling instanceof HTMLElement) || sibling === node) continue
      if (node === dialog && sibling === dialog.previousElementSibling && sibling.hasAttribute('data-dialog-backdrop')) continue
      background.set(sibling, { inert: sibling.hasAttribute('inert'), hidden: sibling.getAttribute('aria-hidden') })
      sibling.inert = true
      sibling.setAttribute('inert', '')
      sibling.setAttribute('aria-hidden', 'true')
    }
  }
}

export function useDialogFocus(
  dialogRef: RefObject<HTMLElement | null>,
  onClose: () => void,
  initialFocusRef?: RefObject<HTMLElement | null>,
  enabled = true,
) {
  const close = useEffectEvent(onClose)
  useLayoutEffect(() => {
    const dialog = dialogRef.current
    if (!enabled || !dialog) return
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const layer = { dialog, close: () => close(), previous }
    if (!dialogs.length) {
      window.addEventListener('keydown', onKeyDown, true)
      document.addEventListener('focusin', onFocus)
    }
    dialogs.push(layer)
    syncBackground()
    if (initialFocusRef?.current && !initialFocusRef.current.matches(':disabled')) initialFocusRef.current.focus()
    else focusFirst(dialog)
    return () => {
      const index = dialogs.indexOf(layer)
      const wasTop = index === dialogs.length - 1
      dialogs.splice(index, 1)
      if (!wasTop) {
        if (dialog.contains(dialogs[index]?.previous ?? null)) dialogs[index].previous = layer.previous
        return
      }
      syncBackground()
      const next = dialogs.at(-1)?.dialog
      if (!next) {
        window.removeEventListener('keydown', onKeyDown, true)
        document.removeEventListener('focusin', onFocus)
      }
      const trigger = layer.previous
      if (trigger?.isConnected && !trigger.closest('[inert]') && (!next || next.contains(trigger))) {
        trigger.focus()
        // React may restore the previously focused child when a persistent drawer is hidden.
        queueMicrotask(() => {
          if (dialogs.at(-1)?.dialog === next && dialog.contains(document.activeElement)) trigger.focus()
        })
      }
      if (next && !next.contains(document.activeElement)) focusFirst(next)
    }
  }, [dialogRef, enabled, initialFocusRef])
}
