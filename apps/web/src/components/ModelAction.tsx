import type { AiTaskType } from '@mozhou/contracts'
import { useState, type ComponentProps } from 'react'

import { publishAiStatus, useAiStatus } from '../hooks/useAiStatus'
import { ModelSettingsPanel } from './ModelSettingsPanel'

type ModelActionProps = ComponentProps<'button'> & {
  task: AiTaskType | 'settings' | null
  local?: boolean
}

export function ModelAction({ task, local, children, disabled, onClick, ...props }: ModelActionProps) {
  const [panel, setPanel] = useState<{ profileId?: string | null } | null>(null)
  const [returningFocus, setReturningFocus] = useState(false)
  const status = useAiStatus()
  const route = task && task !== 'settings' ? status?.task_routes?.[task] : undefined
  const needsConnection = !local && task !== null && task !== 'settings' && !(route ?? status)?.configured
  const opensSettings = task === 'settings' || needsConnection
  const needsKey = route ? !route.configured : status?.needs_key
  // A connected action can still be unavailable (e.g. an unsaved topic).
  // Let the dialog restore focus before restoring the native disabled state.
  const focusOnly = !opensSettings && disabled && (panel !== null || returningFocus)

  return (
    <>
      <button
        {...props}
        type="button"
        title={needsKey && opensSettings ? '重新输入密钥即可继续' : props.title}
        disabled={opensSettings ? task !== 'settings' && status === undefined : disabled && !focusOnly}
        aria-disabled={focusOnly || undefined}
        onBlur={() => setReturningFocus(false)}
        onClick={opensSettings ? () => setPanel({ profileId: route?.profile_id }) : disabled ? undefined : onClick}
      >
        {needsConnection && status !== undefined ? '先连接 AI 模型' : children}
      </button>
      {task === 'settings' && needsKey ? <small className="model-key-reminder">重新输入密钥即可继续</small> : null}
      {panel ? (
        <ModelSettingsPanel
          open
          status={status ?? null}
          preferredProfileId={panel.profileId}
          onClose={() => {
            setReturningFocus(Boolean(focusOnly))
            setPanel(null)
          }}
          onStatusChanged={publishAiStatus}
        />
      ) : null}
    </>
  )
}
