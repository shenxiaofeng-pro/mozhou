import { authorLabel, formatCost } from './authorLabels'
import type {
  ChapterSummary,
  ComicAiPreview,
  ComicAsset,
  ComicAuditIssue,
  ComicEpisodeOutlineDraft,
  ComicEpisodeScriptDraft,
  ComicProject,
  ComicSeasonDraft,
  ComicVersion,
  ComicWorkspace,
  Project,
} from '@mozhou/contracts'
import { useEffect, useMemo, useState } from 'react'

import { ModelAction } from './ModelAction'
import { api } from '../api'
import { useUnsavedChangesGuard } from '../useUnsavedChangesGuard'
import './ComicDramaWorkbenchPage.css'

interface Props {
  project: Project
  chapters: ChapterSummary[]
  onBack: () => void
  onOpenTaskCenter: () => void
  onNavigationGuardChanged?: (guard: (() => Promise<boolean>) | null) => void
}

const DEFAULT_DIRECTION = '开场尽快见冲突，保留原作核心情绪'
const projectStateLabels = { draft: '待规划', planning: '规划中', outlined: '已建立分集', producing: '制作中', completed: '已完成' } as const

// Session-only navigation IDs; no manuscript or author input is persisted here.
function readSelection(key: string): string | null {
  try { return window.sessionStorage.getItem(`mozhou:comic-selection:${key}`) } catch { return null }
}

function rememberSelection(key: string, id: string) {
  try { window.sessionStorage.setItem(`mozhou:comic-selection:${key}`, id) } catch { /* Navigation remains available without storage. */ }
}

const approvalLabels = {
  candidate: '待确认',
  approved: '已批准',
  rejected: '已退回',
  empty: '未生成',
} as const

function latestVersion(
  workspace: ComicWorkspace,
  kind: ComicVersion['target_kind'],
  targetId: string,
): ComicVersion | null {
  return workspace.versions
    .filter((item) => item.target_kind === kind && item.target_id === targetId)
    .sort((left, right) => right.version_number - left.version_number)[0] ?? null
}

function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  anchor.click()
  URL.revokeObjectURL(url)
}

function lastAvailable(chapters: ChapterSummary[], start: number) {
  let end = start
  while (chapters[end + 1]?.has_content) end++
  return end
}

export function ComicDramaWorkbenchPage({ project, chapters, onBack, onOpenTaskCenter, onNavigationGuardChanged }: Props) {
  const [projects, setProjects] = useState<ComicProject[]>([])
  const [workspace, setWorkspace] = useState<ComicWorkspace | null>(null)
  const [selectedEpisodeIds, setSelectedEpisodeIds] = useState<Record<string, string>>({})
  const [preview, setPreview] = useState<ComicAiPreview | null>(null)
  const [previewKind, setPreviewKind] = useState<'season' | 'episode' | null>(null)
  const [externalConfirmed, setExternalConfirmed] = useState(false)
  const [authorDirection, setAuthorDirection] = useState(DEFAULT_DIRECTION)
  const [submittedDirection, setSubmittedDirection] = useState(DEFAULT_DIRECTION)
  const [seasonJobs, setSeasonJobs] = useState<Record<string, string | null>>({})
  const jobId = workspace ? seasonJobs[workspace.project.id] ?? null : null
  const [audit, setAudit] = useState<ComicAuditIssue[]>([])
  const [assets, setAssets] = useState<ComicAsset[]>([])
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [outlineDraft, setOutlineDraft] = useState<ComicEpisodeOutlineDraft | null>(null)
  const [formDirty, setFormDirty] = useState(false)
  const firstChapter = chapters.findIndex((chapter) => chapter.has_content)
  const [form, setForm] = useState({
    title: `${project.title}·漫剧第一季`,
    startIndex: firstChapter,
    endIndex: Math.min(lastAvailable(chapters, firstChapter), firstChapter + 9),
    episodeCount: 8,
    duration: 90,
    aspectRatio: '9:16' as '9:16' | '16:9' | '1:1',
    artStyle: '写实国漫，电影感光影，人物造型稳定',
    adaptationMode: 'balanced' as 'faithful' | 'balanced' | 'dramatic',
    narration: '少量旁白，仅用于时空跳转和信息压缩',
    requirements: '',
  })

  useEffect(() => {
    let active = true
    api.listComicProjects(project.id).then(async (items) => {
      if (!active) return
      setProjects(items)
      const selected = items.find((item) => item.id === readSelection(project.id)) ?? items[0]
      if (selected) {
        const loaded = await api.getComicProject(selected.id)
        if (active) {
          setWorkspace(loaded)
          const episodeId = readSelection(selected.id)
          if (episodeId) setSelectedEpisodeIds((current) => ({ ...current, [selected.id]: episodeId }))
        }
      }
    }).catch((caught: unknown) => {
      if (active) setError(caught instanceof Error ? caught.message : '无法读取漫剧项目')
    }).finally(() => {
      if (active) setBusy(false)
    })
    return () => { active = false }
  }, [project.id])

  useEffect(() => {
    if (!workspace) return
    let active = true
    void Promise.all([
      api.getComicAudit(workspace.project.id),
      api.getComicAssets(workspace.project.id),
    ]).then(([nextAudit, nextAssets]) => {
      if (!active) return
      setAudit(nextAudit)
      setAssets(nextAssets)
    }).catch(() => {
      if (active) setError('当前季审校或资产暂时无法读取，请重新读取当前季')
    })
    return () => { active = false }
  }, [workspace])

  useEffect(() => {
    if (!jobId || !workspace) return
    let active = true
    let pending = false
    const timer = window.setInterval(() => {
      if (pending) return
      pending = true
      void api.getJob(jobId).then(async (job) => {
        if (!active) return
        if (job.state === 'succeeded') {
          window.clearInterval(timer)
          const loaded = await api.getComicProject(workspace.project.id)
          if (!active) return
          setWorkspace(loaded)
          setSeasonJobs((current) => ({ ...current, [workspace.project.id]: null }))
          setPreview(null)
          setPreviewKind(null)
          setExternalConfirmed(false)
        } else if (['failed', 'cancelled', 'interrupted'].includes(job.state)) {
          window.clearInterval(timer)
          setSeasonJobs((current) => ({ ...current, [workspace.project.id]: null }))
          setError(job.error_message ?? '漫剧生成任务未完成，可在任务中心重试')
        }
      }).catch(() => {
        if (active) setError('任务状态暂时无法读取，可稍后重新读取当前季或到任务中心检查')
      }).finally(() => { pending = false })
    }, 900)
    return () => { active = false; window.clearInterval(timer) }
  }, [jobId, workspace])

  const selectedEpisode = workspace?.episodes.find((item) => item.id === selectedEpisodeIds[workspace.project.id])
    ?? workspace?.episodes[0]
    ?? null
  const seasonVersion = workspace
    ? latestVersion(workspace, 'season', workspace.project.id)
    : null
  const outlineVersion = workspace && selectedEpisode
    ? latestVersion(workspace, 'episode_outline', selectedEpisode.id)
    : null
  const scriptVersion = workspace && selectedEpisode
    ? latestVersion(workspace, 'episode_script', selectedEpisode.id)
    : null
  const outlineDirty = outlineDraft !== null && JSON.stringify(outlineDraft) !== JSON.stringify(outlineVersion?.content)
  const dirty = formDirty || authorDirection !== submittedDirection || outlineDirty
  const confirmDiscard = useUnsavedChangesGuard({
    dirty, busy, label: '漫剧修改与导演要求', onNavigationGuardChanged,
  })
  const confirmOutlineDiscard = useUnsavedChangesGuard({ dirty: outlineDirty, busy, label: '漫剧大纲' })
  const approvedCount = workspace?.episodes.filter((item) => item.script_state === 'approved').length ?? 0
  const lastChapter = lastAvailable(chapters, form.startIndex)
  const selectedSourceCount = form.startIndex < 0 || form.endIndex > lastChapter
    ? 0 : Math.max(0, form.endIndex - form.startIndex + 1)
  const selectedAudit = useMemo(
    () => audit.filter((item) => !selectedEpisode || item.episode_id === selectedEpisode.id),
    [audit, selectedEpisode],
  )

  async function openProject(comicProject: ComicProject) {
    if (!await confirmDiscard()) return
    setBusy(true)
    setError(null)
    try {
      setWorkspace(await api.getComicProject(comicProject.id))
      rememberSelection(project.id, comicProject.id)
      const episodeId = readSelection(comicProject.id)
      if (episodeId) setSelectedEpisodeIds((current) => ({ ...current, [comicProject.id]: episodeId }))
      clearEditingState()
      setAudit([])
      setAssets([])
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '无法打开漫剧项目')
    } finally {
      setBusy(false)
    }
  }

  function clearEditingState() {
    setOutlineDraft(null)
    setPreview(null)
    setPreviewKind(null)
    setExternalConfirmed(false)
    setAuthorDirection(DEFAULT_DIRECTION)
    setSubmittedDirection(DEFAULT_DIRECTION)
    setFormDirty(false)
  }

  async function startNextSeason() {
    if (!await confirmDiscard()) return
    clearEditingState()
    setWorkspace(null)
    setError(null)
    setForm({ ...form, title: `${project.title}·漫剧第 ${projects.length + 1} 季`, requirements: '' })
  }

  async function leave(action: () => void) {
    if (!await confirmDiscard()) return
    action()
  }

  async function createProject() {
    setBusy(true)
    setError(null)
    try {
      if (!selectedSourceCount) return
      const sourceChapters = chapters.slice(form.startIndex, form.endIndex + 1)
      const created = await api.createComicProject(project.id, {
        title: form.title,
        source_chapter_ids: sourceChapters.map((item) => item.id),
        episode_target_count: form.episodeCount,
        episode_duration_seconds: form.duration,
        aspect_ratio: form.aspectRatio,
        art_style: form.artStyle,
        adaptation_mode: form.adaptationMode,
        narration_preference: form.narration,
        author_requirements: form.requirements,
      })
      setWorkspace(created)
      rememberSelection(project.id, created.project.id)
      setProjects((current) => [created.project, ...current])
      clearEditingState()
      setAudit([])
      setAssets([])
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '无法创建漫剧项目')
    } finally {
      setBusy(false)
    }
  }

  async function inspectSeason() {
    if (!workspace) return
    setBusy(true)
    setError(null)
    try {
      setPreview(await api.previewComicSeason(workspace.project.id, authorDirection))
      setPreviewKind('season')
      setExternalConfirmed(false)
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '无法预览季方案范围')
    } finally {
      setBusy(false)
    }
  }

  async function submitSeason() {
    if (!workspace || !preview || previewKind !== 'season') return
    setBusy(true)
    setError(null)
    try {
      const result = await api.submitComicSeason(workspace.project.id, {
        author_direction: authorDirection,
        expected_source_snapshot_sha256: preview.source_snapshot_sha256,
        confirm_external_processing: externalConfirmed,
        ...(preview.estimated_cost_microusd === null
          ? {}
          : { max_estimated_cost_microusd: preview.estimated_cost_microusd }),
      })
      setSeasonJobs((current) => ({ ...current, [workspace.project.id]: result.job.id }))
      setSubmittedDirection(authorDirection)
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '季方案任务提交失败')
    } finally {
      setBusy(false)
    }
  }

  async function adoptSeason() {
    if (!workspace || !seasonVersion) return
    setBusy(true)
    try {
      setWorkspace(await api.adoptComicSeason(
        workspace.project.id,
        seasonVersion.id,
        workspace.project.season_revision,
      ))
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '无法采用季方案')
    } finally {
      setBusy(false)
    }
  }

  async function reviewOutline(action: 'approve' | 'reject') {
    if (!selectedEpisode || !outlineVersion) return
    setBusy(true)
    try {
      setWorkspace(await api.reviewComicOutline(
        selectedEpisode.id,
        action,
        selectedEpisode.outline_revision,
        outlineVersion.id,
      ))
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '分集大纲确认失败')
    } finally {
      setBusy(false)
    }
  }

  async function reviseOutline() {
    if (!selectedEpisode || !outlineVersion || !outlineDraft) return
    setBusy(true)
    setError(null)
    try {
      setWorkspace(await api.reviseComicOutline(selectedEpisode.id, {
        expected_revision: selectedEpisode.outline_revision,
        version_id: outlineVersion.id,
        content: {
          ...outlineDraft,
          cast: outlineDraft.cast.map((item) => item.trim()).filter(Boolean),
          locations: outlineDraft.locations.map((item) => item.trim()).filter(Boolean),
          key_props: outlineDraft.key_props.map((item) => item.trim()).filter(Boolean),
        },
      }))
      setOutlineDraft(null)
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '重提失败，编辑内容仍保留，请重试')
    } finally {
      setBusy(false)
    }
  }

  async function inspectEpisode() {
    if (!selectedEpisode) return
    setBusy(true)
    setError(null)
    try {
      setPreview(await api.previewComicEpisode(selectedEpisode.id, authorDirection))
      setPreviewKind('episode')
      setExternalConfirmed(false)
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '无法预览单集生成范围')
    } finally {
      setBusy(false)
    }
  }

  async function submitEpisode() {
    if (!selectedEpisode || !preview || previewKind !== 'episode') return
    setBusy(true)
    try {
      const result = await api.submitComicEpisode(selectedEpisode.id, {
        author_direction: authorDirection,
        expected_source_snapshot_sha256: preview.source_snapshot_sha256,
        expected_outline_revision: selectedEpisode.outline_revision,
        confirm_external_processing: externalConfirmed,
        ...(preview.estimated_cost_microusd === null
          ? {}
          : { max_estimated_cost_microusd: preview.estimated_cost_microusd }),
      })
      setSeasonJobs((current) => ({ ...current, [result.comic_project_id]: result.job.id }))
      setSubmittedDirection(authorDirection)
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '单集剧本任务提交失败')
    } finally {
      setBusy(false)
    }
  }

  async function reviewScript(action: 'approve' | 'reject') {
    if (!selectedEpisode || !scriptVersion) return
    setBusy(true)
    try {
      setWorkspace(await api.reviewComicScript(
        selectedEpisode.id,
        action,
        selectedEpisode.script_revision,
        scriptVersion.id,
      ))
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '单集剧本确认失败')
    } finally {
      setBusy(false)
    }
  }

  async function exportPackage(format: 'json' | 'markdown' | 'docx') {
    if (!workspace) return
    setBusy(true)
    try {
      const result = await api.exportComicProductionPackage(workspace.project.id, format)
      downloadBlob(result.blob, result.filename)
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '制作包导出失败')
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="comic-workbench">
      <header className="comic-topbar">
        <div>
          <small>墨舟 · 剧本创作</small>
          <h1>AI 漫剧改编</h1>
          <p>《{project.title}》 · 文字剧本与制作包，不修改小说原稿</p>
        </div>
        <div className="comic-top-actions">
          {workspace && approvedCount > 0 ? (
            <>
              <button type="button" onClick={() => { void exportPackage('markdown') }}>导出 MD</button>
              <button type="button" onClick={() => { void exportPackage('json') }}>导出 JSON</button>
              <button type="button" onClick={() => { void exportPackage('docx') }}>导出 DOCX</button>
            </>
          ) : null}
          <button type="button" disabled={busy} onClick={() => leave(onOpenTaskCenter)}>任务中心</button>
          <button type="button" disabled={busy} onClick={() => leave(onBack)}>返回写作</button>
        </div>
      </header>

      {projects.length > 0 ? (
        <nav className="comic-season-switcher" aria-label="改编季管理">
          <label>当前改编季<select disabled={busy} value={workspace?.project.id ?? ''} onChange={(event) => {
            const target = projects.find((item) => item.id === event.target.value)
            if (target) void openProject(target)
          }}>
            <option value="" disabled>新建改编季</option>
            {projects.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}
          </select></label>
          <button type="button" disabled={busy} onClick={startNextSeason}>新建下一季</button>
          {workspace ? <button type="button" disabled={busy} onClick={() => { void openProject(workspace.project) }}>重新读取当前季</button> : null}
        </nav>
      ) : null}

      {error ? <div className="comic-error" role="alert">{error}{/来源|源章节/.test(error) ? <p>小说正文已变化时，请新建改编季以冻结新的来源；当前季的历史版本仍保留。</p> : null}</div> : null}
      {busy ? <p className="comic-working" role="status">正在整理分镜稿纸…</p> : null}

      {!workspace ? (
        <section className="comic-create-sheet">
          <div className="comic-slate-heading">
            <span>改编范围</span>
            <div><small>新建改编季</small><h2>先圈定一段连续小说剧情</h2></div>
          </div>
          {projects.length ? (
            <div className="comic-existing-projects">
              <h3>继续已有漫剧</h3>
              {projects.map((item) => (
                <button type="button" key={item.id} disabled={busy} onClick={() => { void openProject(item) }}>
                  <strong>{item.title}</strong><span>{item.episode_target_count} 集 · {projectStateLabels[item.state]}</span>
                </button>
              ))}
            </div>
          ) : null}
          <fieldset className="comic-create-grid" disabled={busy} onChange={() => setFormDirty(true)}>
            <label>季名<input value={form.title} onChange={(event) => setForm({ ...form, title: event.target.value })} /></label>
            <label>起始章<select value={form.startIndex} onChange={(event) => setForm({ ...form, startIndex: Number(event.target.value), endIndex: Math.min(lastAvailable(chapters, Number(event.target.value)), Math.max(Number(event.target.value), form.endIndex)) })}>{chapters.map((chapter, index) => <option key={chapter.id} value={index} disabled={!chapter.has_content}>{chapter.chapter_number}. {chapter.title}{!chapter.has_content && '（无正文）'}</option>)}</select></label>
            <label>结束章<select value={form.endIndex} onChange={(event) => setForm({ ...form, endIndex: Number(event.target.value) })}>{chapters.map((chapter, index) => <option key={chapter.id} value={index} disabled={!chapter.has_content || index < form.startIndex || index > lastChapter}>{chapter.chapter_number}. {chapter.title}{!chapter.has_content && '（无正文）'}</option>)}</select></label>
            <label>目标集数<input type="number" min={1} max={100} value={form.episodeCount} onChange={(event) => setForm({ ...form, episodeCount: Number(event.target.value) })} /></label>
            <label>单集秒数<input type="number" min={30} max={300} value={form.duration} onChange={(event) => setForm({ ...form, duration: Number(event.target.value) })} /></label>
            <label>画幅<select value={form.aspectRatio} onChange={(event) => setForm({ ...form, aspectRatio: event.target.value as typeof form.aspectRatio })}><option value="9:16">9:16 竖屏</option><option value="16:9">16:9 横屏</option><option value="1:1">1:1 方屏</option></select></label>
            <label>改编强度<select value={form.adaptationMode} onChange={(event) => setForm({ ...form, adaptationMode: event.target.value as typeof form.adaptationMode })}><option value="faithful">忠实原作</option><option value="balanced">平衡改编</option><option value="dramatic">强节奏</option></select></label>
            <label className="comic-wide">画风说明<textarea value={form.artStyle} onChange={(event) => setForm({ ...form, artStyle: event.target.value })} /></label>
            <label className="comic-wide">旁白倾向<textarea value={form.narration} onChange={(event) => setForm({ ...form, narration: event.target.value })} /></label>
            <label className="comic-wide">作者要求<textarea value={form.requirements} onChange={(event) => setForm({ ...form, requirements: event.target.value })} /></label>
          </fieldset>
          <footer>
            <p>{selectedSourceCount ? `已选连续 ${selectedSourceCount} 章，创建时保留当前正文版本。无正文的章节不能改编。` : '请先写好至少一章正文，再建立改编季。'}</p>
            <button type="button" disabled={busy || !form.title.trim() || selectedSourceCount < 1} onClick={() => { void createProject() }}>建立漫剧改编季</button>
          </footer>
        </section>
      ) : (
        <div className="comic-layout">
          <aside className="comic-reel" aria-label="漫剧剧集轨">
            <header><small>分集目录</small><h2>{workspace.project.title}</h2><p>{approvedCount} / {workspace.episodes.length || workspace.project.episode_target_count} 集剧本已批准</p></header>
            {workspace.episodes.length ? workspace.episodes.map((episode) => (
              <button
                type="button"
                key={episode.id}
                data-active={episode.id === selectedEpisode?.id}
                disabled={busy}
                onClick={async () => {
                  if (episode.id === selectedEpisode?.id || !await confirmDiscard()) return
                  clearEditingState()
                  setSelectedEpisodeIds((current) => ({ ...current, [workspace.project.id]: episode.id }))
                  rememberSelection(workspace.project.id, episode.id)
                }}
              >
                <span>{String(episode.episode_number).padStart(2, '0')}</span>
                <strong>{episode.title}</strong>
                <small data-state={episode.outline_state}>纲 {approvalLabels[episode.outline_state]}</small>
                <small data-state={episode.script_state}>稿 {approvalLabels[episode.script_state]}</small>
              </button>
            )) : <p className="comic-reel-empty">季方案采用后，这里会出现逐集胶片。</p>}
          </aside>

          <section className="comic-stage">
            <header className="comic-stage-meta">
              <div><small>{workspace.project.aspect_ratio} · {workspace.project.episode_duration_seconds}s</small><h2>{selectedEpisode ? `第 ${selectedEpisode.episode_number} 集 · ${selectedEpisode.title}` : '季方案'}</h2></div>
              <span data-state={workspace.project.state}>{projectStateLabels[workspace.project.state]}</span>
            </header>
            <label className="comic-direction">本轮导演要求<textarea disabled={busy} maxLength={1000} value={authorDirection} onChange={(event) => { setAuthorDirection(event.target.value); setPreview(null) }} /></label>

            {!seasonVersion ? (
              <section className="comic-empty-stage"><span>01</span><h3>把小说剧情压成一季可拍的节奏</h3><p>模型会生成季纲和完整分集候选，但不会自动批准任何一集。</p><ModelAction task="comic_season_plan" type="button" disabled={busy || Boolean(jobId)} onClick={() => { void inspectSeason() }}>预览季方案范围与费用</ModelAction></section>
            ) : !workspace.episodes.length ? (
              <SeasonCard version={seasonVersion} onAdopt={() => { void adoptSeason() }} busy={busy} />
            ) : selectedEpisode && outlineVersion ? (
              <>
                <OutlineCard version={outlineVersion} />
                {selectedEpisode.outline_state === 'rejected' ? (
                  outlineDraft ? (
                    <OutlineEditor
                      draft={outlineDraft}
                      onChange={setOutlineDraft}
                      busy={busy}
                      changed={JSON.stringify(outlineDraft) !== JSON.stringify(outlineVersion.content)}
                      onSave={() => { void reviseOutline() }}
                      onCancel={async () => {
                        if (await confirmOutlineDiscard()) setOutlineDraft(null)
                      }}
                    />
                  ) : (
                    <section className="comic-empty-stage compact">
                      <h3>大纲已退回，可调整后重新确认</h3>
                      <p>修改会保存为新的候选版本，不覆盖退回历史，不调用模型。</p>
                      <button type="button" disabled={busy} onClick={() => setOutlineDraft(outlineVersion.content as ComicEpisodeOutlineDraft)}>调整并重提大纲</button>
                    </section>
                  )
                ) : null}
                {selectedEpisode.outline_state === 'candidate' ? <div className="comic-approval-bar"><span>第一道批准门 · 仅确认本集大纲</span><button type="button" disabled={busy} onClick={() => { void reviewOutline('reject') }}>退回大纲</button><button type="button" disabled={busy} className="approve" onClick={() => { void reviewOutline('approve') }}>批准大纲</button></div> : null}
                {selectedEpisode.outline_state === 'approved' && (!scriptVersion || selectedEpisode.script_state === 'rejected') ? <section className="comic-empty-stage compact"><span>02</span><h3>{selectedEpisode.script_state === 'rejected' ? '剧本已退回，重新生成候选' : '大纲已锁定，生成完整单集剧本'}</h3><p>输出场次、可见动作、结构化对白、旁白、画面重点和资产需求。</p><ModelAction task="comic_episode_script" type="button" disabled={busy || Boolean(jobId)} onClick={() => { void inspectEpisode() }}>预览本集剧本范围与费用</ModelAction></section> : null}
                {scriptVersion ? <ScriptCard version={scriptVersion} /> : null}
                {selectedEpisode.script_state === 'candidate' && scriptVersion ? <div className="comic-approval-bar second"><span>第二道批准门 · 批准后才物化正式场次</span><button type="button" disabled={busy} onClick={() => { void reviewScript('reject') }}>退回剧本</button><button type="button" disabled={busy} className="approve" onClick={() => { void reviewScript('approve') }}>批准完整剧本</button></div> : null}
              </>
            ) : null}

            {preview ? <div className="comic-cost-card"><header><strong>{previewKind === 'season' ? '季方案外发确认' : '单集剧本外发确认'}</strong><span>{preview.profile_name} · {preview.model}</span></header><p>{preview.content_scope}</p><ul>{preview.data_types.map((item) => <li key={item}>{item}</li>)}</ul><label><input type="checkbox" checked={externalConfirmed} onChange={(event) => setExternalConfirmed(event.target.checked)} />确认向当前模型线路发送上述内容；预估费用上限 {formatCost(preview.estimated_cost_microusd)}</label><ModelAction task={previewKind === 'season' ? 'comic_season_plan' : 'comic_episode_script'} type="button" disabled={!externalConfirmed || busy || Boolean(jobId)} onClick={() => { void (previewKind === 'season' ? submitSeason() : submitEpisode()) }}>{jobId ? '任务运行中…' : '确认并创建可恢复任务'}</ModelAction></div> : null}
          </section>

          <aside className="comic-inspector">
            <section><header><small>剧本检查</small><h2>审校提示</h2></header>{selectedAudit.length ? selectedAudit.map((item) => <article key={`${item.code}-${item.episode_id}-${item.scene_number ?? 0}`} data-severity={item.severity}><strong>{item.scene_number ? `场 ${item.scene_number}` : `第 ${item.episode_number} 集`}</strong><p>{item.message}</p></article>) : <p className="comic-clear">当前没有结构性提示。</p>}</section>
            <section><header><small>拍摄准备</small><h2>制作资产</h2></header>{assets.length ? assets.map((asset) => <article key={`${asset.kind}-${asset.name}`}><strong>{asset.name}</strong><span>{authorLabel(asset.kind)} · 首见第 {asset.first_episode} 集</span><p>{asset.description}</p></article>) : <p className="comic-clear">批准一集剧本后生成资产清单。</p>}</section>
            <footer><strong>AI 生成内容</strong><p>制作包内含显式 AIGC 提示和发布前检查清单，不代替平台审核。</p></footer>
          </aside>
        </div>
      )}
    </main>
  )
}

function SeasonCard({ version, onAdopt, busy }: { version: ComicVersion; onAdopt: () => void; busy: boolean }) {
  const season = version.content as ComicSeasonDraft
  return <article className="comic-season-card"><header><span>季方案 · 版本 {version.version_number}</span><strong data-state={version.state}>{approvalLabels[version.state]}</strong></header><h3>{season.logline}</h3><dl><div><dt>主题</dt><dd>{season.theme}</dd></div><div><dt>核心欲望</dt><dd>{season.core_desire}</dd></div><div><dt>主冲突</dt><dd>{season.main_conflict}</dd></div><div><dt>改编策略</dt><dd>{season.adaptation_strategy}</dd></div></dl><ol>{season.episode_outlines.map((episode) => <li key={episode.episode_number}><span>{String(episode.episode_number).padStart(2, '0')}</span><div><strong>{episode.title}</strong><p>{episode.opening_hook} → {episode.ending_cliffhanger}</p></div></li>)}</ol>{version.state === 'candidate' ? <button type="button" disabled={busy} onClick={onAdopt}>采用季方案，建立逐集候选</button> : null}</article>
}

function OutlineCard({ version }: { version: ComicVersion }) {
  const outline = version.content as ComicEpisodeOutlineDraft
  return <article className="comic-outline-card"><header><span>分集大纲 · 版本 {version.version_number}</span><strong data-state={version.state}>{approvalLabels[version.state]}</strong></header><h3>{outline.opening_hook}</h3><div className="comic-beat-line"><p><small>目标</small>{outline.episode_goal}</p><p><small>冲突</small>{outline.core_conflict}</p><p><small>反转</small>{outline.reversal}</p><p><small>兑现</small>{outline.emotional_payoff}</p><p><small>卡点</small>{outline.ending_cliffhanger}</p></div><footer><span>人物：{outline.cast.join('、') || '待定'}</span><span>地点：{outline.locations.join('、') || '待定'}</span></footer></article>
}

function OutlineEditor({ draft, onChange, busy, changed, onSave, onCancel }: {
  draft: ComicEpisodeOutlineDraft
  onChange: (draft: ComicEpisodeOutlineDraft) => void
  busy: boolean
  changed: boolean
  onSave: () => void
  onCancel: () => void
}) {
  const fields = [
    ['title', '本集标题', 120], ['opening_hook', '开场钩子', 1000],
    ['episode_goal', '本集目标', 1000], ['core_conflict', '核心冲突', 1200],
    ['reversal', '剧情反转', 1000], ['emotional_payoff', '情绪回报', 1000],
    ['ending_cliffhanger', '结尾卡点', 1000], ['next_episode_promise', '下集承诺', 1000],
  ] as const
  return (
    <form className="comic-outline-editor" onSubmit={(event) => { event.preventDefault(); onSave() }}>
      <fieldset disabled={busy}>
        <legend>调整第 {draft.episode_number} 集大纲</legend>
        <p>来源章节与集号保持不变。保存后仍需单独批准大纲。</p>
        {fields.map(([key, label, maxLength]) => (
          <label key={key}>{label}<textarea required={key !== 'next_episode_promise'} maxLength={maxLength} value={draft[key]} onChange={(event) => onChange({ ...draft, [key]: event.target.value })} /></label>
        ))}
        {([['cast', '出场人物'], ['locations', '地点'], ['key_props', '关键道具']] as const).map(([key, label]) => (
          <label key={key}>{label}（每行一项）<textarea value={draft[key].join('\n')} onChange={(event) => onChange({ ...draft, [key]: event.target.value.split('\n') })} /></label>
        ))}
        <div className="comic-approval-bar">
          <button className="secondary-control" type="button" onClick={onCancel}>取消调整</button>
          <button type="submit" disabled={!changed}>保存为新候选</button>
        </div>
      </fieldset>
    </form>
  )
}

function ScriptCard({ version }: { version: ComicVersion }) {
  const script = version.content as ComicEpisodeScriptDraft
  return <section className="comic-script-card"><header><div><span>分场剧本 · 版本 {version.version_number}</span><h3>{script.title}</h3></div><strong data-state={version.state}>{approvalLabels[version.state]} · {script.estimated_seconds} 秒</strong></header>{script.scenes.map((scene) => <article key={scene.scene_number}><header><span>分场 {String(scene.scene_number).padStart(2, '0')}</span><strong>{authorLabel(scene.interior_exterior)} · {scene.location} · {scene.time_of_day}</strong><small>{scene.cast.join(' / ')}</small></header><p className="comic-action">{scene.action}</p><div className="comic-dialogue">{scene.dialogue.map((line, index) => <p key={`${line.character}-${index}`}><strong>{line.character}</strong>{line.emotion ? <em>{line.emotion}</em> : null}<span>{line.line}</span></p>)}</div>{scene.narration ? <blockquote>旁白：{scene.narration}</blockquote> : null}<footer><span>画面：{scene.visual_focus}</span><strong>场尾：{scene.ending_beat}</strong></footer></article>)}</section>
}
