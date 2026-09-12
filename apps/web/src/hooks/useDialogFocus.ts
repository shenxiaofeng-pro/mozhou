import { useEffectEvent, useLayoutEffect, type RefObject } from 'react'

const dialogs: HTMLElement[] = []
const inertOwners = new Map<HTMLElement, { count: number; original: boolean }>()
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

/** Keeps nested modal focus and inert ownership balanced, including whole-tree unmounts. */
export function useDialogFocus(
  dialogRef: RefObject<HTMLElement | null>,
  onClose: () => void,
  initialFocusRef?: RefObject<HTMLElement | null>,
) {
  const close = useEffectEvent(onClose)
  useLayoutEffect(() => {
    const dialog = dialogRef.current
    if (!dialog) return
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const blocked: HTMLElement[] = []
    for (let node: HTMLElement | null = dialog; node?.parentElement; node = node.parentElement) {
      for (const sibling of node.parentElement.children) {
        if (!(sibling instanceof HTMLElement) || sibling === node) continue
        const owner = inertOwners.get(sibling) ?? { count: 0, original: sibling.hasAttribute('inert') }
        owner.count += 1
        inertOwners.set(sibling, owner)
        sibling.setAttribute('inert', '')
        blocked.push(sibling)
      }
    }
    dialogs.push(dialog)
    const focusFirst = () => (getDialogFocusable(dialog)[0] ?? dialog).focus()
    if (initialFocusRef?.current && !initialFocusRef.current.matches(':disabled')) initialFocusRef.current.focus()
    else focusFirst()
    const onKeyDown = (event: KeyboardEvent) => {
      if (dialogs.at(-1) !== dialog) return
      if (event.key === 'Escape') {
        event.preventDefault()
        event.stopPropagation()
        close()
      } else if (event.key === 'Tab') {
        const items = getDialogFocusable(dialog)
        const first = items[0]
        const last = items.at(-1)
        if (!first || !last) { event.preventDefault(); dialog.focus(); return }
        if (event.shiftKey && (document.activeElement === first || document.activeElement === dialog || !dialog.contains(document.activeElement))) {
          event.preventDefault(); last.focus()
        } else if (!event.shiftKey && (document.activeElement === last || !dialog.contains(document.activeElement))) {
          event.preventDefault(); first.focus()
        }
      }
    }
    const onFocus = (event: FocusEvent) => {
      if (dialogs.at(-1) === dialog && event.target instanceof Node && !dialog.contains(event.target)) focusFirst()
    }
    document.addEventListener('keydown', onKeyDown, true)
    document.addEventListener('focusin', onFocus)
    return () => {
      document.removeEventListener('keydown', onKeyDown, true)
      document.removeEventListener('focusin', onFocus)
      dialogs.splice(dialogs.indexOf(dialog), 1)
      for (const element of blocked) {
        const owner = inertOwners.get(element)
        if (!owner || --owner.count > 0) continue
        if (!owner.original) element.removeAttribute('inert')
        inertOwners.delete(element)
      }
      if (previous?.isConnected && !previous.closest('[inert]')) previous.focus()
    }
  }, [dialogRef, initialFocusRef])
}
