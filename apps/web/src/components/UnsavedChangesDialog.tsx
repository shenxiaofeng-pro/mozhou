import { useRef } from 'react'

import { useDialogFocus } from '../hooks/useDialogFocus'
import './UnsavedChangesDialog.css'

export function UnsavedChangesDialog({ label, onDecision }: {
  label: string; onDecision: (discard: boolean) => void
}) {
  const dialog = useRef<HTMLElement>(null)
  const keepEditing = useRef<HTMLButtonElement>(null)
  useDialogFocus(dialog, () => onDecision(false), keepEditing)
  return <div className="unsaved-changes-backdrop">
    <section ref={dialog} className="unsaved-changes-dialog" role="alertdialog" aria-modal="true"
      aria-labelledby="unsaved-changes-title" aria-describedby="unsaved-changes-description" tabIndex={-1}
      onKeyDown={(event) => event.stopPropagation()}>
      <p className="unsaved-changes-kicker">作者修改 · 尚未保存</p>
      <h2 id="unsaved-changes-title">是否放弃未保存的修改？</h2>
      <p id="unsaved-changes-description">{label}还有未保存的修改。继续编辑可以保留当前输入；丢弃后，这些修改不会保存。</p>
      <footer>
        <button ref={keepEditing} className="unsaved-changes-keep" type="button" onClick={() => onDecision(false)}>继续编辑</button>
        <button className="unsaved-changes-discard" type="button" onClick={() => onDecision(true)}>丢弃并离开</button>
      </footer>
    </section>
  </div>
}
