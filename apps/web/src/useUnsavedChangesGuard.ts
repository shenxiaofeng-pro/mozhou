import { useCallback, useEffect, useLayoutEffect, useRef } from 'react'

import { cancelUnsavedChangesConfirmation, requestUnsavedChangesConfirmation } from './unsavedChangesConfirmation'

export type NavigationGuard = () => Promise<boolean>

/** Protect transient author input without storing manuscripts in browser storage. */
export function useUnsavedChangesGuard({
  dirty, busy = false, label, onNavigationGuardChanged,
}: {
  dirty: boolean
  busy?: boolean
  label: string
  onNavigationGuardChanged?: (guard: NavigationGuard | null) => void
}): NavigationGuard {
  const owner = useRef({})
  const mounted = useRef(true)
  const latestBusy = useRef(busy)
  useLayoutEffect(() => {
    latestBusy.current = busy
    if (busy) cancelUnsavedChangesConfirmation(owner.current)
  }, [busy])
  useEffect(() => {
    const currentOwner = owner.current
    mounted.current = true
    return () => { mounted.current = false; cancelUnsavedChangesConfirmation(currentOwner) }
  }, [])
  const guard = useCallback(async () => {
    if (busy || !mounted.current) return false
    if (!dirty) return true
    const confirmed = await requestUnsavedChangesConfirmation(owner.current, label)
    return confirmed && mounted.current && !latestBusy.current
  }, [busy, dirty, label])

  useEffect(() => {
    onNavigationGuardChanged?.(guard)
    return () => onNavigationGuardChanged?.(null)
  }, [guard, onNavigationGuardChanged])

  useEffect(() => {
    if (!dirty && !busy) return
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault()
      event.returnValue = true
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [busy, dirty])
  return guard
}
