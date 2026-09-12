import { createElement } from 'react'
import { createRoot } from 'react-dom/client'

import { UnsavedChangesDialog } from './components/UnsavedChangesDialog'

let pending: { owner: object; cancel: () => void } | null = null

/** A confirmation applies to one caller only, never to two competing navigations. */
export function requestUnsavedChangesConfirmation(owner: object, label: string): Promise<boolean> {
  if (pending !== null) return Promise.resolve(false)
  const container = document.createElement('div')
  container.dataset.unsavedConfirmationRoot = ''
  document.body.append(container)
  const root = createRoot(container)
  return new Promise((resolve) => {
    let settled = false
    const finish = (discard: boolean) => {
      if (settled) return
      settled = true
      // A caller may unmount during another React commit. Dispose outside that commit.
      queueMicrotask(() => {
        root.unmount()
        container.remove()
        pending = null
        resolve(discard)
      })
    }
    pending = { owner, cancel: () => finish(false) }
    root.render(createElement(UnsavedChangesDialog, { label, onDecision: finish }))
  })
}

export function cancelUnsavedChangesConfirmation(owner: object): void {
  if (pending?.owner === owner) pending.cancel()
}
