import type { AiStatus } from '@mozhou/contracts'
import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, vi } from 'vitest'

import { api } from './api'

export const connected: AiStatus = {
  configured: true, provider: 'openai_compatible', model: 'fixture-model', key_source: 'session',
  profile_id: 'fixture-profile', profile_name: '主笔',
}

export const disconnected: AiStatus = {
  configured: false, provider: 'unavailable', model: '', key_source: null, profile_id: null, profile_name: null,
}

export function mockConnected() {
  vi.spyOn(api, 'getAiStatus').mockResolvedValue(connected)
}

export function mockDisconnected() {
  vi.spyOn(api, 'getAiStatus').mockResolvedValue(disconnected)
  vi.spyOn(api, 'listAiProfiles').mockResolvedValue([])
  vi.spyOn(api, 'listAiTaskDefaults').mockResolvedValue([])
}

export async function checkModelSetup(index = 0) {
  const user = userEvent.setup()
  const trigger = (await screen.findAllByRole('button', { name: '先连接 AI 模型' }))[index]
  await waitFor(() => expect(trigger).toBeEnabled())
  await user.click(trigger)
  const dialog = await screen.findByRole('dialog', { name: '模型线路台' })
  expect(dialog).toBeVisible()
  expect(trigger.closest('[inert]')).not.toBeNull()
  await user.keyboard('{Escape}')
  expect(dialog).not.toBeInTheDocument()
  expect(trigger).toHaveFocus()
}
