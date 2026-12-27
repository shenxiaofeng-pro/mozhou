import type {
  AiStatus,
  AiTaskDefault,
  AiTaskType,
  CreateModelProfileInput,
  ModelProfile,
  ProviderKind,
} from '@mozhou/contracts'
import { useCallback, useEffect, useEffectEvent, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'

import { aiCredentialStore, api, type AiCredentialStatus } from '../api'
import { useDialogFocus } from '../hooks/useDialogFocus'

interface ModelSettingsPanelProps {
  open: boolean
  status: AiStatus | null
  preferredProfileId?: string | null
  onClose: () => void
  onStatusChanged: (status: AiStatus) => void
  onActivated?: (status: AiStatus) => void
}

const presets = [
  { id: 'openai', label: 'OpenAI', url: 'https://api.openai.com/v1' },
  { id: 'deepseek', label: 'DeepSeek', url: 'https://api.deepseek.com' },
  { id: 'bailian', label: '阿里云百炼', url: 'https://dashscope.aliyuncs.com/compatible-mode/v1' },
  { id: 'kimi', label: '月之暗面 Kimi', url: 'https://api.moonshot.cn/v1' },
  { id: 'zhipu', label: '智谱', url: 'https://open.bigmodel.cn/api/paas/v4' },
  { id: 'siliconflow', label: '硅基流动', url: 'https://api.siliconflow.cn/v1' },
  { id: 'custom', label: '自定义兼容地址', url: '' },
]

interface ProfileForm {
  preset: string
  name: string
  provider: ProviderKind
  baseUrl: string
  model: string
  inputPrice: string
  outputPrice: string
}

const emptyForm: ProfileForm = {
  name: '',
  preset: 'openai',
  provider: 'openai',
  baseUrl: presets[0].url,
  model: '',
  inputPrice: '',
  outputPrice: '',
}

const taskRoutes: Array<{ type: AiTaskType; label: string; detail: string }> = [
  { type: 'chapter_brief', label: '章纲设计', detail: '钩子、冲突和章节回报' },
  { type: 'chapter_draft', label: '正文主笔', detail: '完整章节候选稿' },
  { type: 'reference_analysis', label: '拆书萃取', detail: '分段分析与多书融合' },
  { type: 'review', label: '一致性审校', detail: '事实、人物与伏笔检查' },
  { type: 'sandbox', label: '剧情沙盘', detail: '角色行动建议与候选后果' },
  { type: 'research', label: '资料研究', detail: '带原文范围的证据候选归纳' },
  { type: 'comic_season_plan', label: '漫剧季方案', detail: '季纲与逐集大纲候选' },
  { type: 'comic_episode_script', label: '漫剧单集剧本', detail: '场次、动作与对白完整稿' },
  { type: 'pattern_adaptation', label: '写作模式迁移', detail: '三套整书蓝图候选与结构重构' },
]

function profileForm(profile: ModelProfile): ProfileForm {
  return {
    preset: profile.provider === 'openai' ? 'openai'
      : presets.find((item) => item.id !== 'openai' && item.url === profile.base_url)?.id ?? 'custom',
    name: profile.name,
    provider: profile.provider,
    baseUrl: profile.base_url,
    model: profile.model,
    inputPrice: priceInput(profile.input_cost_microusd_per_million),
    outputPrice: priceInput(profile.output_cost_microusd_per_million),
  }
}

function priceInput(value: number | null): string {
  return value === null ? '' : String(value / 1_000_000)
}

function suggestedName(form: ProfileForm) {
  return presets.find((item) => item.id === form.preset && item.url)?.label ?? '自定义线路'
}

function profileInput(form: ProfileForm): CreateModelProfileInput {
  return {
    name: form.name.trim() || suggestedName(form),
    provider: form.provider,
    base_url: form.baseUrl.trim(),
    model: form.model.trim(),
    input_cost_microusd_per_million: parsePrice(form.inputPrice),
    output_cost_microusd_per_million: parsePrice(form.outputPrice),
  }
}

function profileMatchesInput(
  profile: ModelProfile,
  input: CreateModelProfileInput,
): boolean {
  return profile.name === input.name
    && profile.provider === input.provider
    && profile.base_url === input.base_url
    && profile.model === input.model
    && profile.input_cost_microusd_per_million === input.input_cost_microusd_per_million
    && profile.output_cost_microusd_per_million === input.output_cost_microusd_per_million
}

function parsePrice(value: string): number | null {
  if (!value.trim()) return null
  const parsed = Number(value)
  if (!Number.isFinite(parsed) || parsed < 0) throw new Error('价格请填写零或正数')
  return Math.round(parsed * 1_000_000)
}

export function ModelSettingsPanel({
  open,
  status,
  preferredProfileId = null,
  onClose,
  onStatusChanged,
  onActivated,
}: ModelSettingsPanelProps) {
  const [profiles, setProfiles] = useState<ModelProfile[]>([])
  const [taskDefaults, setTaskDefaults] = useState<AiTaskDefault[]>([])
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [form, setForm] = useState<ProfileForm>(emptyForm)
  const [apiKey, setApiKey] = useState('')
  const [credential, setCredential] = useState<AiCredentialStatus | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [activated, setActivated] = useState(false)
  const dialogRef = useRef<HTMLElement>(null)
  const initialFocusRef = useRef<HTMLElement>(null)
  const focusKeyFirst = status?.needs_key
    || (preferredProfileId && (!status?.configured || preferredProfileId !== status.profile_id))
  // Keep the dialog layer registered when activation changes the status.
  const initialField = useCallback((field: HTMLElement | null) => {
    initialFocusRef.current = field
  }, [])
  const selected = profiles.find((profile) => profile.id === selectedId) ?? null
  const isActive = selected !== null && status?.configured && status.profile_id === selected.id
  const endpointChanged = selected !== null && (
    selected.provider !== form.provider || selected.base_url !== form.baseUrl.trim().replace(/\/+$/, '')
  )
  const stored = credential?.profileId === selectedId && credential.stored
  const canSave = Boolean(form.baseUrl.trim() && form.model.trim())
  const canUseKey = apiKey.trim() || (!endpointChanged && (stored || isActive))
  const initialProfile = useEffectEvent(() => status?.profile_id)
  const capabilityList = useMemo(() => {
    if (!selected) return []
    const labels = [
      ['structured_output', '结构化'],
      ['streaming', '流式'],
      ['server_cancellation', '服务端取消'],
      ['usage', '用量回传'],
    ] as const
    return labels.map(([key, label]) => ({ label, enabled: selected.capabilities[key] }))
  }, [selected])

  function clearResult() {
    setNotice(null)
    setActivated(false)
    setError(null)
  }

  const closePanel = useCallback(() => {
    if (busy) return
    setApiKey('')
    setCredential(null)
    clearResult()
    onClose()
  }, [busy, onClose])

  useEffect(() => {
    if (!open) return undefined
    let stopped = false
    Promise.all([api.listAiProfiles(), api.listAiTaskDefaults()])
      .then(([items, defaults]) => {
        if (stopped) return
        setApiKey('')
        setCredential(null)
        clearResult()
        setProfiles(items)
        setTaskDefaults(defaults)
        const active = initialProfile()
        const initial = items.find((item) => item.id === preferredProfileId)
          ?? items.find((item) => item.id === active)
          ?? items[0]
        if (initial) {
          setSelectedId(initial.id)
          setForm(profileForm(initial))
        } else {
          setSelectedId(null)
          setForm(emptyForm)
          setCredential(null)
        }
      })
      .catch((caught: unknown) => {
        if (!stopped) setError(caught instanceof Error ? caught.message : '读取模型配置失败')
      })
    return () => {
      stopped = true
    }
  }, [open, preferredProfileId])

  useEffect(() => {
    if (!open || !selectedId) return undefined
    let stopped = false
    aiCredentialStore.status(selectedId)
      .then((result) => {
        if (!stopped) setCredential(result)
      })
      .catch((caught: unknown) => {
        if (!stopped) setError(caught instanceof Error ? caught.message : '读取密钥状态失败')
      })
    return () => {
      stopped = true
    }
  }, [open, selectedId])

  useDialogFocus(dialogRef, closePanel, initialFocusRef, open)

  function chooseProfile(profile: ModelProfile) {
    if (profile.id !== selectedId) setCredential(null)
    setSelectedId(profile.id)
    setForm(profileForm(profile))
    setApiKey('')
    clearResult()
  }

  function startNewProfile() {
    setSelectedId(null)
    setForm(emptyForm)
    setCredential(null)
    setApiKey('')
    clearResult()
  }

  async function saveProfile(): Promise<ModelProfile> {
    const input = profileInput(form)
    if (apiKey.trim() && !/^[!-~]+$/.test(apiKey.trim())) throw new Error('密钥格式无效，请重新复制')
    if (profiles.some((profile) => profile.id !== selectedId && profile.name.toLowerCase() === input.name.toLowerCase())) {
      throw new Error('该线路名称已使用，请填写另一个名称')
    }
    // Desktop startup restores keys by profile ID. Remove the old binding
    // before changing its destination, even if the next activation fails.
    if (selected && endpointChanged) {
      const url = new URL(input.base_url)
      const local = ['localhost', 'localhost.localdomain', '[::1]'].includes(url.hostname)
        || /^127(\.\d+){3}$/.test(url.hostname)
      if ((url.protocol !== 'https:' && !(url.protocol === 'http:' && local))
          || url.username || url.password || url.search || url.hash) {
        throw new Error('请核对服务地址，非本机地址需使用安全连接，地址中不能包含密钥或查询参数')
      }
      if (!/^[\p{L}\p{N}_.:/-]+$/u.test(input.model)) throw new Error('请核对模型名')
      const current = (await api.listAiProfiles()).find((item) => item.id === selected.id)
      if (current?.revision !== selected.revision) throw new Error('模型配置已更新，请重新打开设置')
      setCredential(await aiCredentialStore.delete(selected.id))
    }
    const saved = selected && profileMatchesInput(selected, input)
      ? selected
      : selected
      ? await api.updateAiProfile(selected.id, { ...input, expected_revision: selected.revision })
      : await api.createAiProfile(input)
    setProfiles((current) => {
      const exists = current.some((profile) => profile.id === saved.id)
      return exists
        ? current.map((profile) => profile.id === saved.id ? saved : profile)
        : [...current, saved]
    })
    setSelectedId(saved.id)
    setForm(profileForm(saved))
    return saved
  }

  async function testConnection() {
    if (busy || !canSave || !canUseKey) return
    setBusy('test')
    clearResult()
    try {
      const result = await api.testAiConnection({
        provider: form.provider, base_url: form.baseUrl.trim(), model: form.model.trim(),
        ...(apiKey.trim() ? { api_key: apiKey.trim() } : { profile_id: selected?.id }),
      })
      if (result.success) setNotice(`${result.message}，用时 ${result.duration_ms} 毫秒`)
      else setError(result.message)
    } catch {
      setError('无法测试连接，请核对服务地址和模型名。非本机地址需使用安全连接。')
    } finally {
      setBusy(null)
    }
  }

  async function save(activate: boolean) {
    if (!canSave || busy || (activate && !canUseKey) || (endpointChanged && !activate)) return
    setBusy(activate ? 'activate' : 'save')
    clearResult()
    try {
      const saved = await saveProfile()
      if (!activate) {
        onStatusChanged(await api.getAiStatus())
        setNotice('线路已保存')
        return
      }
      if (apiKey.trim()) {
        setCredential(await aiCredentialStore.storeAndActivate(saved.id, apiKey.trim()))
      } else if (!isActive) {
        setCredential(await aiCredentialStore.activateSaved(saved.id))
      }
      const next = await api.getAiStatus()
      if (!next.configured || next.profile_id !== saved.id) throw new Error('线路尚未启用，请重新输入密钥')
      onStatusChanged(next)
      onActivated?.(next)
      setNotice(`当前使用：${saved.name} · ${saved.model}`)
      setActivated(true)
    } catch (caught) {
      const reason = caught instanceof Error ? caught.message : typeof caught === 'string' ? caught : ''
      const safeReason = /[一-龥]/.test(reason) && !(apiKey.trim() && reason.includes(apiKey.trim()))
        ? reason : '请核对服务地址、模型名和密钥后重试'
      setError(`${activate ? '启用' : '保存'}失败，${safeReason}`)
      if (endpointChanged) await api.getAiStatus().then(onStatusChanged).catch(() => undefined)
    } finally {
      if (activate) setApiKey('')
      setBusy(null)
    }
  }

  async function deleteSelected() {
    if (!selected || busy) return
    setBusy('delete')
    clearResult()
    setApiKey('')
    try {
      if (stored || isActive) {
        await aiCredentialStore.delete(selected.id)
      }
      await api.deleteAiProfile(selected.id, selected.revision)
      const remaining = profiles.filter((profile) => profile.id !== selected.id)
      setProfiles(remaining)
      setTaskDefaults((current) => current.filter((item) => item.profile_id !== selected.id))
      const next = remaining[0] ?? null
      setSelectedId(next?.id ?? null)
      setForm(next ? profileForm(next) : emptyForm)
      setCredential(null)
      onStatusChanged(await api.getAiStatus())
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '删除模型配置失败')
    } finally {
      setBusy(null)
    }
  }

  async function changeTaskRoute(taskType: AiTaskType, profileId: string) {
    if (busy) return
    const current = taskDefaults.find((item) => item.task_type === taskType)
    setBusy(`route:${taskType}`)
    clearResult()
    try {
      if (!profileId) {
        if (current) await api.deleteAiTaskDefault(taskType, current.revision)
        setTaskDefaults((items) => items.filter((item) => item.task_type !== taskType))
        return
      }
      const saved = await api.setAiTaskDefault(taskType, {
        profile_id: profileId,
        expected_revision: current?.revision ?? null,
      })
      setTaskDefaults((items) => [
        ...items.filter((item) => item.task_type !== taskType),
        saved,
      ])
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '更新任务线路失败')
    } finally {
      await api.getAiStatus().then(onStatusChanged).catch(() => undefined)
      setBusy(null)
    }
  }

  if (!open) return null

  return createPortal((
    <div className="model-settings-layer">
      <button type="button" tabIndex={-1} data-dialog-backdrop="" className="model-settings-backdrop" aria-label="关闭模型设置" onClick={closePanel} />
      <section ref={dialogRef} className="model-settings" role="dialog" aria-modal="true" aria-labelledby="model-settings-title">
        <header>
          <div><small>模型设置</small><h2 id="model-settings-title">模型线路台</h2></div>
          <button type="button" disabled={Boolean(busy)} aria-label="关闭模型设置" onClick={closePanel}>×</button>
        </header>
        <p className="model-settings-lead">{aiCredentialStore.isSystemStoreAvailable ? '密钥保存在系统钥匙串中。' : '密钥仅在当前页面会话中保留。'}密钥不会写入作品或导出包。</p>
        <div className="model-settings-grid">
          <aside className="model-profile-rail" aria-label="模型配置列表">
            <button type="button" className="model-profile-new" disabled={Boolean(busy)} onClick={startNewProfile}>+ 新建线路</button>
            {profiles.map((profile) => (
              <button
                type="button"
                disabled={Boolean(busy)}
                key={profile.id}
                data-selected={selectedId === profile.id}
                onClick={() => chooseProfile(profile)}
              >
                <span>{profile.name}</span>
                <small>{profile.provider === 'openai' ? 'OpenAI' : '兼容端点'} · {profile.model}</small>
                {status?.profile_id === profile.id ? <em>正在使用</em> : null}
              </button>
            ))}
            {profiles.length === 0 ? <p>选择服务商，填入密钥和模型名就能启用。</p> : null}
          </aside>

          <form className="model-profile-editor" onSubmit={(event) => { event.preventDefault(); void save(true) }}>
            <fieldset className="model-connection-fields" disabled={Boolean(busy)}>
              <div className="model-profile-fields">
                <label>服务商
                  <select ref={focusKeyFirst ? undefined : initialField} value={form.preset} onChange={(event) => {
                    const preset = presets.find((item) => item.id === event.target.value)
                    if (!preset) return
                    setForm({
                      ...form, preset: preset.id, baseUrl: preset.url,
                      provider: preset.id === 'openai' ? 'openai' : 'openai_compatible',
                      model: '',
                    })
                    setApiKey('')
                    clearResult()
                  }}>
                    {presets.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
                  </select>
                </label>
                <label>API 地址
                  <input value={form.baseUrl} maxLength={2048} disabled={form.preset !== 'custom'}
                    placeholder="请填写服务商提供的兼容地址" onChange={(event) => {
                      setForm({ ...form, baseUrl: event.target.value })
                      setApiKey('')
                      clearResult()
                    }} />
                </label>
                <label className="model-base-url">密钥
                  <input ref={focusKeyFirst ? initialField : undefined}
                    type="password" aria-label="模型 API Key" autoComplete="off" spellCheck={false}
                    maxLength={2000} value={apiKey} onChange={(event) => { setApiKey(event.target.value); clearResult() }}
                    placeholder={!endpointChanged && (stored || isActive) ? '留空沿用原密钥' : '在服务商控制台复制密钥'} />
                </label>
                <label>模型名
                  <input value={form.model} maxLength={100} placeholder="在服务商控制台复制模型名"
                    onChange={(event) => { setForm({ ...form, model: event.target.value }); clearResult() }} />
                </label>
                <label>线路名称
                  <input value={form.name} maxLength={80} placeholder={suggestedName(form)}
                    onChange={(event) => { setForm({ ...form, name: event.target.value }); clearResult() }} />
                </label>
              </div>
            </fieldset>
            {endpointChanged ? <p className="model-key-reminder">地址或协议已更改，请重新输入密钥。启用时会移除原密钥。</p>
              : selected && !stored && !isActive && credential?.profileId === selected.id
                ? <p className="model-key-reminder">线路已保存，重新输入密钥即可继续。</p> : null}
            <p className="model-trust-note"><strong>测试连接</strong><span>仅发送一句测试指令，不含作品内容。每次点击可能产生极少量费用。</span></p>
            {error ? <p className="model-settings-error" role="alert">{error}</p> : null}
            {notice ? <div className="model-connection-result" role="status">
              <strong>{notice}</strong>
              {activated ? <button type="button" onClick={closePanel}>返回继续创作</button> : null}
            </div> : null}
            <footer>
              <span className="model-test-wait" aria-live="polite">{busy === 'test' ? '最多等待约 45 秒' : null}</span>
              <button type="button" onClick={() => { void testConnection() }} disabled={!canSave || !canUseKey || Boolean(busy)}>
                {busy === 'test' ? '正在测试…' : '测试连接'}
              </button>
              <button type="submit" className="model-activate" disabled={!canSave || !canUseKey || Boolean(busy)}>
                {busy === 'activate' ? '启用中…' : '保存并启用'}
              </button>
            </footer>
            <details className="model-advanced">
              <summary>高级设置</summary>
              <p>价格只用于预估费用，不填也能使用模型。请按每百万个词元的美元价格填写。</p>
              <div className="model-profile-fields">
                <label>输入价格<input disabled={Boolean(busy)} inputMode="decimal" value={form.inputPrice} onChange={(event) => { setForm({ ...form, inputPrice: event.target.value }); clearResult() }} placeholder="可不填" /></label>
                <label>输出价格<input disabled={Boolean(busy)} inputMode="decimal" value={form.outputPrice} onChange={(event) => { setForm({ ...form, outputPrice: event.target.value }); clearResult() }} placeholder="可不填" /></label>
              </div>
              <div className="model-management">
                <button type="button" onClick={() => { void save(false) }} disabled={!canSave || endpointChanged || Boolean(busy)}>{busy === 'save' ? '保存中…' : '只保存线路'}</button>
                {selected ? <button type="button" className="model-delete" onClick={() => { void deleteSelected() }} disabled={Boolean(busy)}>删除线路</button> : null}
              </div>
              {selected ? (
                <div className="model-capability-board" aria-label="端点能力">
                  {capabilityList.map((capability) => (
                    <span key={capability.label} data-enabled={capability.enabled}>{capability.label}</span>
                  ))}
                </div>
              ) : null}

              <fieldset className="model-task-routes">
                <legend>任务分流</legend>
                <p>不同创作任务可走不同模型；留空时跟随当前启用线路。</p>
                <div>
                  {taskRoutes.map((route) => {
                    const taskDefault = taskDefaults.find((item) => item.task_type === route.type)
                    return (
                      <label key={route.type}>
                        <span><strong>{route.label}</strong><small>{route.detail}</small></span>
                        <select
                          aria-label={`${route.label}模型线路`}
                          value={taskDefault?.profile_id ?? ''}
                          disabled={busy !== null}
                          onChange={(event) => { void changeTaskRoute(route.type, event.target.value) }}
                        >
                          <option value="">跟随当前线路</option>
                          {profiles.map((profile) => (
                            <option key={profile.id} value={profile.id}>{profile.name} · {profile.model}</option>
                          ))}
                        </select>
                      </label>
                    )
                  })}
                </div>
              </fieldset>
            </details>
          </form>
        </div>
      </section>
    </div>
  ), document.body)
}
