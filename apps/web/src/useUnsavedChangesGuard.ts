import { useCallback, useEffect } from 'react'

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
  const guard = useCallback(async () => {
    if (busy) return false
    return !dirty || window.confirm(`${label}还有未保存的修改。确定放弃这些修改并离开？取消可继续编辑或先保存。`)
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
