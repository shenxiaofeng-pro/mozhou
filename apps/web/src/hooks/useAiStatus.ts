import type { AiStatus, AiTaskType } from '@mozhou/contracts'
import { useSyncExternalStore } from 'react'

import { api } from '../api'

// Share one read between the actions on the current page, including its portals.
const listeners = new Set<() => void>()
let snapshot: AiStatus | null | undefined
let generation = 0

export function publishAiStatus(status: AiStatus | null) {
  generation += 1
  snapshot = status
  listeners.forEach((notify) => notify())
}

function refresh() {
  const request = ++generation
  api.getAiStatus().catch(() => null).then((status) => {
    if (request === generation) publishAiStatus(status)
  })
}

function subscribe(notify: () => void) {
  listeners.add(notify)
  if (listeners.size === 1) {
    refresh()
    window.addEventListener('focus', refresh)
  }
  return () => {
    listeners.delete(notify)
    if (!listeners.size) {
      window.removeEventListener('focus', refresh)
      generation += 1
      snapshot = undefined
    }
  }
}

export function useAiStatus(task?: AiTaskType) {
  const status = useSyncExternalStore(subscribe, () => snapshot)
  return (task && status?.task_routes?.[task]) || status
}
