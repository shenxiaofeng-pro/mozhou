import type { AiStatus, ModelProfile } from '@mozhou/contracts'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { aiCredentialStore, api } from '../api'
import { ModelAction } from './ModelAction'
import { ModelSettingsPanel } from './ModelSettingsPanel'

const profile: ModelProfile = {
  id: '0b4872a9-cba5-45e7-8549-fc31c779e46a',
  name: 'DeepSeek 拆书',
  provider: 'openai_compatible',
  base_url: 'https://api.deepseek.com/v1',
  model: 'deepseek-v4-pro',
  capabilities: {
    structured_output: false,
    streaming: false,
    server_cancellation: false,
    usage: false,
  },
  input_cost_microusd_per_million: null,
  output_cost_microusd_per_million: null,
  revision: 2,
  created_at: '2026-09-11T00:00:00Z',
  updated_at: '2026-09-11T00:00:00Z',
}

const activeStatus: AiStatus = {
  configured: true,
  provider: profile.provider,
  model: profile.model,
  key_source: 'session',
  profile_id: profile.id,
  profile_name: profile.name,
}

const secondProfile: ModelProfile = {
  ...profile,
  id: '444cc431-813f-4b24-b50e-f93b266209b0',
  name: '正文主笔',
  model: 'deepseek-chat',
  revision: 1,
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('ModelSettingsPanel', () => {
  it('keeps the first connection short and tests the unsaved form only on request', async () => {
    vi.spyOn(api, 'listAiProfiles').mockResolvedValue([])
    vi.spyOn(api, 'listAiTaskDefaults').mockResolvedValue([])
    const test = vi.spyOn(api, 'testAiConnection')
      .mockResolvedValueOnce({ success: true, duration_ms: 46, message: '连接成功' })
      .mockResolvedValueOnce({ success: false, duration_ms: 8, message: '密钥无效，请重新输入' })
    const create = vi.spyOn(api, 'createAiProfile')
    const store = vi.spyOn(aiCredentialStore, 'storeAndActivate')
    const user = userEvent.setup()
    render(<ModelSettingsPanel open status={null} onClose={vi.fn()} onStatusChanged={vi.fn()} />)
    const provider = screen.getByLabelText('服务商')
    const address = screen.getByLabelText('API 地址')
    const model = screen.getByLabelText('模型名')
    const key = screen.getByLabelText('模型 API Key')
    const advanced = screen.getByText('高级设置').closest('details')!
    expect(advanced.open).toBe(false)
    expect(advanced).toContainElement(screen.getByLabelText('输入价格'))
    expect(advanced).toHaveTextContent(/预估费用，不填也能使用/)
    expect(advanced.querySelectorAll('select')).toHaveLength(9)
    expect(model).toHaveValue('')
    expect(screen.getByText(/极少量费用/)).toBeVisible()
    const controls = [provider, key, model, screen.getByRole('button', { name: '测试连接' }),
      screen.getByRole('button', { name: '保存并启用' }), advanced]
    for (let index = 1; index < controls.length; index++) {
      expect(controls[index - 1].compareDocumentPosition(controls[index]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    }
    await user.type(key, 'not-for-another-endpoint')
    await user.selectOptions(provider, '自定义兼容地址')
    expect(address).toHaveValue('')
    expect(address).toBeEnabled()
    expect(key).toHaveValue('')
    for (const [label, url] of [
      ['OpenAI', 'https://api.openai.com/v1'],
      ['阿里云百炼', 'https://dashscope.aliyuncs.com/compatible-mode/v1'],
      ['月之暗面 Kimi', 'https://api.moonshot.cn/v1'],
      ['智谱', 'https://open.bigmodel.cn/api/paas/v4'],
      ['硅基流动', 'https://api.siliconflow.cn/v1'],
      ['DeepSeek', 'https://api.deepseek.com'],
    ]) {
      await user.selectOptions(provider, label)
      expect(address).toHaveValue(url)
      expect(model).toHaveValue('')
    }
    await user.type(key, 'temporary-test-key')
    await user.type(model, 'my-model')
    expect(test).not.toHaveBeenCalled()
    await user.click(controls[3])
    expect(test).toHaveBeenCalledExactlyOnceWith({
      provider: 'openai_compatible', base_url: 'https://api.deepseek.com', model: 'my-model',
      api_key: 'temporary-test-key',
    })
    expect(await screen.findByRole('status')).toHaveTextContent('连接成功，用时 46 毫秒')
    await user.click(controls[3])
    expect(await screen.findByRole('alert')).toHaveTextContent('密钥无效')
    expect(create).not.toHaveBeenCalled()
    expect(store).not.toHaveBeenCalled()
  })

  it('shows the wait limit while testing and keeps the explanation for a truncated reply', async () => {
    vi.spyOn(api, 'listAiProfiles').mockResolvedValue([profile])
    vi.spyOn(api, 'listAiTaskDefaults').mockResolvedValue([])
    vi.spyOn(aiCredentialStore, 'status').mockResolvedValue({ profileId: profile.id, stored: true, active: true })
    let finish!: () => void
    const message = '连接成功，该模型思考较长，本次试连未等到完整回答'
    const test = vi.spyOn(api, 'testAiConnection').mockImplementation(() => new Promise((resolve) => {
      finish = () => resolve({ success: true, duration_ms: 1234, message })
    }))
    const user = userEvent.setup()
    render(<ModelSettingsPanel open status={activeStatus} onClose={vi.fn()} onStatusChanged={vi.fn()} />)
    await screen.findByDisplayValue(profile.name)
    expect(screen.queryByText('最多等待约 45 秒')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: '测试连接' }))
    const testing = screen.getByRole('button', { name: '正在测试…' })
    expect(testing).toBeDisabled()
    expect(testing.parentElement).toHaveTextContent('最多等待约 45 秒')
    finish()
    expect(await screen.findByText(`${message}，用时 1234 毫秒`)).toBeVisible()
    expect(screen.queryByText('最多等待约 45 秒')).not.toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(test).toHaveBeenCalledOnce()
  })

  it('preserves non-secret fields when activation fails and retries the saved profile without editing it', async () => {
    vi.spyOn(api, 'listAiProfiles').mockResolvedValue([])
    vi.spyOn(api, 'listAiTaskDefaults').mockResolvedValue([])
    const saved = { ...profile, base_url: 'https://api.deepseek.com', name: 'DeepSeek', model: 'my-model' }
    const create = vi.spyOn(api, 'createAiProfile').mockResolvedValue(saved)
    vi.spyOn(aiCredentialStore, 'status').mockResolvedValue({ profileId: saved.id, stored: false, active: false })
    vi.spyOn(aiCredentialStore, 'storeAndActivate')
      .mockRejectedValueOnce('系统钥匙串不可用')
      .mockResolvedValue({ profileId: saved.id, stored: true, active: true })
    vi.spyOn(api, 'getAiStatus').mockResolvedValue({ ...activeStatus, profile_name: saved.name, model: saved.model })
    const close = vi.fn()
    const user = userEvent.setup()
    render(<ModelSettingsPanel open status={null} onClose={close} onStatusChanged={vi.fn()} />)
    await user.selectOptions(screen.getByLabelText('服务商'), 'DeepSeek')
    const key = screen.getByLabelText('模型 API Key')
    await user.type(key, 'test-only')
    await user.type(screen.getByLabelText('模型名'), saved.model)
    await user.click(screen.getByRole('button', { name: '保存并启用' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('系统钥匙串不可用')
    expect(key).toHaveValue('')
    expect(screen.getByLabelText('模型名')).toHaveValue(saved.model)
    expect(screen.getByLabelText('API 地址')).toHaveValue(saved.base_url)
    expect(close).not.toHaveBeenCalled()
    await user.type(key, 'retry-key')
    await user.click(screen.getByRole('button', { name: '保存并启用' }))
    expect(create).toHaveBeenCalledExactlyOnceWith({
      name: saved.name, provider: saved.provider, model: saved.model, base_url: saved.base_url,
      input_cost_microusd_per_million: null, output_cost_microusd_per_million: null,
    })
    expect(await screen.findByRole('status')).toHaveTextContent('当前使用：DeepSeek · my-model')
    await user.click(screen.getByRole('button', { name: '返回继续创作' }))
    expect(close).toHaveBeenCalledOnce()
  })

  it('keeps the current key for a price edit but removes its binding before a new destination is saved', async () => {
    let current = profile
    vi.spyOn(api, 'listAiProfiles').mockImplementation(async () => [current])
    vi.spyOn(api, 'listAiTaskDefaults').mockResolvedValue([])
    vi.spyOn(aiCredentialStore, 'status').mockResolvedValue({ profileId: profile.id, stored: true, active: true })
    const remove = vi.spyOn(aiCredentialStore, 'delete').mockResolvedValue({
      profileId: profile.id, stored: false, active: false,
    })
    const update = vi.spyOn(api, 'updateAiProfile').mockImplementation(async (_id, input) => {
      current = { ...current, ...input, revision: current.revision + 1 }
      return current
    })
    const activate = vi.spyOn(aiCredentialStore, 'storeAndActivate').mockResolvedValue({
      profileId: profile.id, stored: true, active: true,
    })
    const reuse = vi.spyOn(aiCredentialStore, 'activateSaved')
    vi.spyOn(api, 'getAiStatus').mockResolvedValue(activeStatus)
    const user = userEvent.setup()
    render(<ModelSettingsPanel open status={activeStatus} onClose={vi.fn()} onStatusChanged={vi.fn()} />)
    await screen.findByDisplayValue(profile.name)
    await user.click(screen.getByText('高级设置'))
    await user.type(screen.getByLabelText('输入价格'), '2')
    await user.click(screen.getByRole('button', { name: '只保存线路' }))
    expect(update).toHaveBeenCalledWith(profile.id, expect.objectContaining({
      expected_revision: 2, input_cost_microusd_per_million: 2_000_000,
    }))
    expect(remove).not.toHaveBeenCalled()
    await user.selectOptions(screen.getByLabelText('服务商'), 'OpenAI')
    await user.type(screen.getByLabelText('模型名'), 'new-model')
    expect(screen.getByText(/地址或协议已更改，请重新输入密钥/)).toBeVisible()
    expect(screen.getByRole('button', { name: '保存并启用' })).toBeDisabled()
    expect(screen.getByRole('button', { name: '只保存线路' })).toBeDisabled()
    expect(screen.getByRole('button', { name: '测试连接' })).toBeDisabled()
    await user.type(screen.getByLabelText('模型 API Key'), 'new-test-key')
    await user.click(screen.getByRole('button', { name: '保存并启用' }))
    expect(remove).toHaveBeenCalledExactlyOnceWith(profile.id)
    expect(remove.mock.invocationCallOrder[0]).toBeLessThan(update.mock.invocationCallOrder[1])
    expect(activate).toHaveBeenCalledExactlyOnceWith(profile.id, 'new-test-key')
    expect(reuse).not.toHaveBeenCalled()
  })

  it('reactivates an unchanged saved profile without incrementing its revision', async () => {
    vi.spyOn(api, 'listAiProfiles').mockResolvedValue([profile])
    vi.spyOn(api, 'listAiTaskDefaults').mockResolvedValue([])
    vi.spyOn(aiCredentialStore, 'status').mockResolvedValue({
      profileId: profile.id,
      stored: false,
      active: false,
    })
    const activate = vi.spyOn(aiCredentialStore, 'storeAndActivate').mockResolvedValue({
      profileId: profile.id,
      stored: true,
      active: true,
    })
    const update = vi.spyOn(api, 'updateAiProfile')
    vi.spyOn(api, 'getAiStatus').mockResolvedValue(activeStatus)
    const onStatusChanged = vi.fn()
    const user = userEvent.setup()

    render(
      <ModelSettingsPanel
        open
        status={null}
        preferredProfileId={profile.id}
        onClose={vi.fn()}
        onStatusChanged={onStatusChanged}
      />,
    )

    const dialog = await screen.findByRole('dialog', { name: '模型线路台' })
    await waitFor(() => expect(within(dialog).getByLabelText('线路名称')).toHaveValue(profile.name))
    await user.type(within(dialog).getByLabelText('模型 API Key'), 'session-key-for-reactivation')
    await user.click(within(dialog).getByRole('button', { name: '保存并启用' }))

    await waitFor(() => {
      expect(activate).toHaveBeenCalledWith(profile.id, 'session-key-for-reactivation')
      expect(onStatusChanged).toHaveBeenCalledWith(activeStatus)
    })
    expect(update).not.toHaveBeenCalled()
    expect(profile.revision).toBe(2)
  })

  it('clears an unsaved API key when closed and when the preferred profile changes', async () => {
    vi.spyOn(api, 'listAiProfiles').mockResolvedValue([profile, secondProfile])
    vi.spyOn(api, 'listAiTaskDefaults').mockResolvedValue([])
    vi.spyOn(aiCredentialStore, 'status').mockImplementation(async (profileId) => ({
      profileId,
      stored: false,
      active: false,
    }))
    const user = userEvent.setup()
    const props = {
      status: activeStatus,
      onClose: vi.fn(),
      onStatusChanged: vi.fn(),
    }
    const { rerender } = render(
      <ModelSettingsPanel
        {...props}
        open
        preferredProfileId={profile.id}
      />,
    )

    let dialog = await screen.findByRole('dialog', { name: '模型线路台' })
    const firstKeyInput = within(dialog).getByLabelText('模型 API Key')
    await user.type(firstKeyInput, 'must-not-survive-close')
    await user.click(within(dialog).getByRole('button', { name: '关闭模型设置' }))
    expect(props.onClose).toHaveBeenCalledTimes(1)
    rerender(<ModelSettingsPanel {...props} open={false} preferredProfileId={profile.id} />)
    rerender(<ModelSettingsPanel {...props} open preferredProfileId={profile.id} />)

    dialog = await screen.findByRole('dialog', { name: '模型线路台' })
    await waitFor(() => expect(within(dialog).getByLabelText('模型 API Key')).toHaveValue(''))
    await user.type(within(dialog).getByLabelText('模型 API Key'), 'must-not-cross-profile')
    rerender(<ModelSettingsPanel {...props} open preferredProfileId={secondProfile.id} />)

    await waitFor(() => {
      expect(within(dialog).getByLabelText('线路名称')).toHaveValue(secondProfile.name)
      expect(within(dialog).getByLabelText('模型 API Key')).toHaveValue('')
    })
  })
})

describe('task-specific connection', () => {
  it('focuses the missing key after a restart and returns focus on Escape', async () => {
    vi.spyOn(api, 'getAiStatus').mockResolvedValue({
      configured: false, provider: 'unavailable', model: '', key_source: null,
      profile_id: null, profile_name: null, needs_key: true,
    })
    vi.spyOn(api, 'listAiProfiles').mockResolvedValue([profile])
    vi.spyOn(api, 'listAiTaskDefaults').mockResolvedValue([])
    vi.spyOn(aiCredentialStore, 'status').mockResolvedValue({ profileId: profile.id, stored: false, active: false })
    const user = userEvent.setup()
    render(<ModelAction task="review">开始审校</ModelAction>)
    const trigger = await screen.findByRole('button', { name: '先连接 AI 模型' })
    await user.click(trigger)
    await screen.findByDisplayValue(profile.name)
    const key = screen.getByLabelText('模型 API Key')
    expect(key).toHaveFocus()
    await user.keyboard('fixture-key')
    expect(key).toHaveValue('fixture-key')
    await user.keyboard('{Escape}')
    expect(trigger).toHaveFocus()
  })

  it('reactivates the missing task route without dispatching the underlying action or losing focus', async () => {
    const otherStatus = { ...activeStatus, profile_id: secondProfile.id, profile_name: secondProfile.name }
    const missing = { ...activeStatus, configured: false }
    vi.spyOn(api, 'getAiStatus')
      .mockResolvedValueOnce({ ...otherStatus, task_routes: { chapter_brief: missing } })
      .mockResolvedValue({ ...activeStatus, task_routes: { chapter_brief: activeStatus } })
    vi.spyOn(api, 'listAiProfiles').mockResolvedValue([secondProfile, profile])
    vi.spyOn(api, 'listAiTaskDefaults').mockResolvedValue([])
    vi.spyOn(aiCredentialStore, 'status').mockResolvedValue({ profileId: profile.id, stored: false, active: false })
    const activate = vi.spyOn(aiCredentialStore, 'storeAndActivate').mockResolvedValue({
      profileId: profile.id, stored: true, active: true,
    })
    const preview = vi.fn()
    const user = userEvent.setup()
    render(<>
      <ModelAction task="chapter_brief" disabled onClick={preview}>拟章纲</ModelAction>
      <ModelAction task="chapter_draft" onClick={preview}>写正文</ModelAction>
    </>)
    const trigger = await screen.findByRole('button', { name: '先连接 AI 模型' })
    expect(screen.getByRole('button', { name: '写正文' })).toBeEnabled()
    expect(trigger).toHaveAttribute('title', '重新输入密钥即可继续')
    await user.click(trigger)
    expect(await screen.findByDisplayValue(profile.name)).toBeVisible()
    expect(screen.getByLabelText('模型 API Key')).toHaveFocus()
    await user.keyboard('fixture-key')
    await user.click(screen.getByRole('button', { name: '保存并启用' }))
    expect(activate).toHaveBeenCalledExactlyOnceWith(profile.id, 'fixture-key')
    await user.click(await screen.findByRole('button', { name: '返回继续创作' }))
    expect(trigger).toHaveFocus()
    expect(trigger).toHaveAccessibleName('拟章纲')
    await user.keyboard('{Enter}')
    expect(preview).not.toHaveBeenCalled()
    await user.tab()
    expect(trigger).toBeDisabled()
  })
})
