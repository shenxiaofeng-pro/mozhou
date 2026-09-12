import type { AuthorIdea, Chapter, ChapterAnnotation, Project, StoryGraphEdge, StoryGraphNode, StoryGraphs, WritingCalendar } from '@mozhou/contracts'
import { useEffect, useMemo, useRef, useState } from 'react'

import { api } from '../api'
import { toApiTextRange } from '../textCoordinates'

type Tab = 'calendar' | 'annotations' | 'ideas' | 'graphs'
const AUTHOR_TOOL_TABS = [['calendar', '码字日历'], ['annotations', '章节批注'], ['ideas', '灵感箱'], ['graphs', '关系 / 伏笔图谱']] as const
const AUTHOR_TOOL_LOADING: Record<Tab, string> = { calendar: '正在读取码字日历…', annotations: '正在读取章节批注…', ideas: '正在读取灵感箱…', graphs: '正在读取关系图谱…' }
const IDEA_STATUS_LABELS: Record<AuthorIdea['status'], string> = { inbox: '待整理', planned: '已准备', applied: '已采用', archived: '已归档' }
const IDEA_TARGET_LABELS = { chapter_brief: '章纲候选', source_card: '资料候选', character: '人物候选' }
interface Props { project: Project; chapter: Chapter; initialTab: Tab; selection: { start: number; end: number } | null; onClose: () => void; onAdjustGoal?: () => void }

export function AuthorToolsDialog({ project, chapter, initialTab, selection, onClose, onAdjustGoal = () => undefined }: Props) {
  const dialogRef = useRef<HTMLElement>(null)
  const closeRef = useRef<HTMLButtonElement>(null)
  const onCloseRef = useRef(onClose)
  const [tab, setTab] = useState<Tab>(initialTab)
  const [calendar, setCalendar] = useState<WritingCalendar | null>(null)
  const [annotations, setAnnotations] = useState<ChapterAnnotation[]>([])
  const [ideas, setIdeas] = useState<AuthorIdea[]>([])
  const [graphs, setGraphs] = useState<StoryGraphs | null>(null)
  const [ideaTitle, setIdeaTitle] = useState('')
  const [ideaContent, setIdeaContent] = useState('')
  const [ideaTags, setIdeaTags] = useState('')
  const [comment, setComment] = useState('')
  const [relationSource, setRelationSource] = useState('')
  const [relationTarget, setRelationTarget] = useState('')
  const [relationType, setRelationType] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [loadingTab, setLoadingTab] = useState<Tab | null>(initialTab)
  const loading = loadingTab === tab

  useEffect(() => { onCloseRef.current = onClose }, [onClose])

  useEffect(() => {
    const returnFocus = document.activeElement instanceof HTMLElement && document.activeElement !== document.body ? document.activeElement : null
    closeRef.current?.focus()
    function handleDialogKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        event.preventDefault()
        onCloseRef.current()
        return
      }
      if (event.key !== 'Tab' || !dialogRef.current) return
      const focusable = [...dialogRef.current.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [href], [tabindex]:not([tabindex="-1"])')]
      if (!focusable.length) return
      const first = focusable[0]
      const last = focusable.at(-1)!
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault(); last.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault(); first.focus()
      }
    }
    window.addEventListener('keydown', handleDialogKeyDown)
    return () => {
      window.removeEventListener('keydown', handleDialogKeyDown)
      returnFocus?.focus()
    }
  }, [])

  useEffect(() => {
    let active = true
    async function loadTool() {
      try {
        if (tab === 'calendar') {
          const next = await api.getWritingCalendar(project.id); if (active) setCalendar(next)
        } else if (tab === 'annotations') {
          const next = await api.listChapterAnnotations(chapter.id); if (active) setAnnotations(next)
        } else if (tab === 'ideas') {
          const next = await api.listAuthorIdeas(project.id); if (active) setIdeas(next)
        } else {
          const next = await api.getStoryGraphs(project.id); if (active) setGraphs(next)
        }
      } catch (caught) {
        if (active) setError(caught instanceof Error ? caught.message : '作者工具读取失败')
      } finally {
        if (active) setLoadingTab((current) => current === tab ? null : current)
      }
    }
    void loadTool()
    return () => { active = false }
  }, [chapter.id, project.id, tab])

  function selectTab(next: Tab) {
    setError(null); setLoadingTab(next); setTab(next)
  }

  async function addAnnotation() {
    if (!selection || selection.end <= selection.start || !comment.trim()) return
    setBusy(true); setError(null)
    try {
      const created = await api.createChapterAnnotation(chapter.id, {
        comment: comment.trim(), ...toApiTextRange(chapter.content, selection),
        selected_text: chapter.content.slice(selection.start, selection.end),
        expected_chapter_revision: chapter.revision,
      })
      setAnnotations((current) => [...current, created]); setComment('')
    } catch (caught) { setError(caught instanceof Error ? caught.message : '批注创建失败') }
    finally { setBusy(false) }
  }

  async function resolveAnnotation(annotation: ChapterAnnotation) {
    setBusy(true)
    try { const updated = await api.resolveChapterAnnotation(annotation.id, annotation.revision); setAnnotations((current) => current.map((item) => item.id === updated.id ? updated : item)) }
    catch (caught) { setError(caught instanceof Error ? caught.message : '批注更新失败') }
    finally { setBusy(false) }
  }

  async function addIdea() {
    if (!ideaTitle.trim() || !ideaContent.trim()) return
    setBusy(true); setError(null)
    try {
      const created = await api.createAuthorIdea({ project_id: project.id, title: ideaTitle.trim(), content: ideaContent.trim(), tags: ideaTags.split(/[,，]/).map((item) => item.trim()).filter(Boolean) })
      setIdeas((current) => [created, ...current]); setIdeaTitle(''); setIdeaContent(''); setIdeaTags('')
    } catch (caught) { setError(caught instanceof Error ? caught.message : '灵感保存失败') }
    finally { setBusy(false) }
  }

  async function prepareIdea(idea: AuthorIdea, target: NonNullable<AuthorIdea['target_kind']>) {
    setBusy(true)
    try { const updated = await api.prepareAuthorIdea(idea.id, target, idea.revision); setIdeas((current) => current.map((item) => item.id === updated.id ? updated : item)) }
    catch (caught) { setError(caught instanceof Error ? caught.message : '灵感候选转换失败') }
    finally { setBusy(false) }
  }

  async function addRelationship() {
    if (!relationSource || !relationTarget || !relationType.trim() || relationSource === relationTarget) return
    setBusy(true); setError(null)
    try {
      await api.createStoryRelationship(project.id, { source_entity_id: relationSource, target_entity_id: relationTarget, relation_type: relationType.trim(), summary: '', source_chapter_id: chapter.id })
      setGraphs(await api.getStoryGraphs(project.id)); setRelationType('')
    } catch (caught) { setError(caught instanceof Error ? caught.message : '人物关系保存失败') }
    finally { setBusy(false) }
  }

  return <div className="author-tools-backdrop" role="presentation"><section ref={dialogRef} className="author-tools-dialog" role="dialog" aria-modal="true" aria-label="作者效率工具">
    <header><div><small>AUTHOR DESK</small><h2>作者工具台</h2></div><button ref={closeRef} type="button" onClick={onClose}>关闭</button></header>
    <nav role="tablist" aria-label="作者工具分类">{AUTHOR_TOOL_TABS.map(([value, label], index) => <button type="button" role="tab" id={`author-tool-tab-${value}`} aria-controls={`author-tool-panel-${value}`} aria-selected={tab === value} tabIndex={tab === value ? 0 : -1} key={value} data-active={tab === value} onClick={() => selectTab(value)} onKeyDown={(event) => {
      if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return
      event.preventDefault()
      const offset = event.key === 'ArrowRight' ? 1 : -1
      const next = AUTHOR_TOOL_TABS[(index + offset + AUTHOR_TOOL_TABS.length) % AUTHOR_TOOL_TABS.length][0]
      selectTab(next)
      document.getElementById(`author-tool-tab-${next}`)?.focus()
    }}>{label}</button>)}</nav>
    <div className="author-tools-content" role="tabpanel" id={`author-tool-panel-${tab}`} aria-labelledby={`author-tool-tab-${tab}`} tabIndex={0} aria-busy={loading}>
      {loading ? <p className="author-tools-loading" role="status">{AUTHOR_TOOL_LOADING[tab]}</p> : null}
      {error ? <p className="agent-error" role="alert">{error}</p> : null}
      {tab === 'calendar' && calendar ? <CalendarView calendar={calendar} onReturnToWriting={onClose} onAdjustGoal={onAdjustGoal} /> : null}
      {tab === 'annotations' ? <section className="annotation-tools"><header><div><h3>{chapter.title}</h3><p>批注锁定当前 revision 和原文选区；改稿后无法唯一定位会标记待定位。</p></div></header>{selection && selection.end > selection.start ? <div className="annotation-compose"><blockquote>{chapter.content.slice(selection.start, selection.end)}</blockquote><input value={comment} placeholder="这段需要处理什么？" onChange={(event) => setComment(event.target.value)} /><button type="button" disabled={busy || !comment.trim()} onClick={() => { void addAnnotation() }}>添加批注</button></div> : <p>请先在正文编辑器选中文字，再点击“批注选中文字”。</p>}<div className="annotation-list">{annotations.map((annotation) => <article key={annotation.id} data-status={annotation.status}><blockquote>{annotation.selected_text}</blockquote><p>{annotation.comment}</p><footer><span>{annotation.status === 'stale' ? '待定位' : annotation.status === 'resolved' ? '已解决' : `字符 ${annotation.start_char}–${annotation.end_char}`}</span>{annotation.status === 'open' ? <button disabled={busy} type="button" onClick={() => { void resolveAnnotation(annotation) }}>标记已解决</button> : null}</footer></article>)}</div></section> : null}
      {tab === 'ideas' ? <section className="idea-box"><div className="idea-compose"><input value={ideaTitle} placeholder="一句话标题" onChange={(event) => setIdeaTitle(event.target.value)} /><textarea value={ideaContent} placeholder="人物、桥段、资料线索……" onChange={(event) => setIdeaContent(event.target.value)} /><input value={ideaTags} placeholder="标签，用逗号分隔" onChange={(event) => setIdeaTags(event.target.value)} /><button type="button" disabled={busy || !ideaTitle.trim() || !ideaContent.trim()} onClick={() => { void addIdea() }}>收进灵感箱</button></div><p className="isolation-note">“准备为候选”只标记用途，不会直接改章纲、资料卡或人物账本。</p><div className="idea-list">{ideas.map((idea) => <article key={idea.id} data-status={idea.status}><header><h3>{idea.title}</h3><span>{IDEA_STATUS_LABELS[idea.status]}</span></header><p>{idea.content}</p><small>{idea.tags.join(' · ') || '无标签'}</small>{idea.status === 'inbox' ? <footer><button disabled={busy} type="button" onClick={() => { void prepareIdea(idea, 'chapter_brief') }}>准备为章纲候选</button><button disabled={busy} type="button" onClick={() => { void prepareIdea(idea, 'source_card') }}>准备为资料候选</button><button disabled={busy} type="button" onClick={() => { void prepareIdea(idea, 'character') }}>准备为人物候选</button></footer> : <strong>已准备：{idea.target_kind ? IDEA_TARGET_LABELS[idea.target_kind] : '未指定用途'}</strong>}</article>)}</div></section> : null}
      {tab === 'graphs' && graphs ? <section className="story-graphs"><h3>正式人物关系</h3><div className="relationship-compose"><select aria-label="关系起点" value={relationSource} onChange={(event) => setRelationSource(event.target.value)}><option value="">选择人物</option>{graphs.relationship_nodes.filter((node) => node.kind === 'character').map((node) => <option key={node.id} value={node.id}>{node.label}</option>)}</select><input value={relationType} placeholder="例：师徒、竞争对手" onChange={(event) => setRelationType(event.target.value)} /><select aria-label="关系终点" value={relationTarget} onChange={(event) => setRelationTarget(event.target.value)}><option value="">选择人物</option>{graphs.relationship_nodes.filter((node) => node.kind === 'character').map((node) => <option key={node.id} value={node.id}>{node.label}</option>)}</select><button type="button" disabled={busy || !relationSource || !relationTarget || relationSource === relationTarget || !relationType.trim()} onClick={() => { void addRelationship() }}>记入正式关系</button></div><GraphView nodes={graphs.relationship_nodes} edges={graphs.relationship_edges} /><GraphList nodes={graphs.relationship_nodes} edges={graphs.relationship_edges} /><h3>伏笔埋设与回收</h3><GraphView nodes={graphs.thread_nodes} edges={graphs.thread_edges} /><GraphList nodes={graphs.thread_nodes} edges={graphs.thread_edges} /></section> : null}
    </div>
  </section></div>
}

function CalendarView({ calendar, onReturnToWriting, onAdjustGoal }: { calendar: WritingCalendar; onReturnToWriting: () => void; onAdjustGoal: () => void }) {
  const weeks = Array.from({ length: Math.ceil(calendar.days.length / 7) }, (_, index) => calendar.days.slice(index * 7, index * 7 + 7))
  const currentWeek = weeks.at(-1) ?? []
  const historyWeeks = weeks.slice(0, -1).reverse()
  const today = calendar.days.at(-1)
  const goalDays = calendar.days.filter((day) => day.met_goal).length
  const activeDays = calendar.days.filter((day) => day.net_characters !== 0).length
  const formatCharacters = (value: number) => `${value > 0 ? '+' : ''}${value.toLocaleString('zh-CN')}`
  const asUtcDate = (date: string) => new Date(`${date}T00:00:00Z`)
  const formatDate = (date: string) => new Intl.DateTimeFormat('zh-CN', { month: 'long', day: 'numeric', timeZone: 'UTC' }).format(asUtcDate(date))
  const formatCompactDate = (date: string) => new Intl.DateTimeFormat('zh-CN', { month: 'numeric', day: 'numeric', timeZone: 'UTC' }).format(asUtcDate(date))
  const weekday = (date: string) => new Intl.DateTimeFormat('zh-CN', { weekday: 'short', timeZone: 'UTC' }).format(asUtcDate(date))
  const dayStatus = (day: WritingCalendar['days'][number]) => day.met_goal ? '已达目标' : day.net_characters < 0 ? '以修改为主' : day.net_characters > 0 ? '写作中' : '未写作'
  const timezone = /(?:CST|Shanghai|China)/i.test(calendar.timezone) ? '北京时间' : calendar.timezone
  const range = calendar.days.length ? `${formatDate(calendar.days[0].date)}—${formatDate(calendar.days.at(-1)!.date)}` : '尚无记录'
  const todayMessage = !today || today.net_characters === 0 ? '今天还没有落笔，先写下第一段。'
    : today.net_characters < 0 ? `今天以修改为主，正文减少 ${Math.abs(today.net_characters).toLocaleString('zh-CN')} 字。`
    : `今天已完成 ${formatCharacters(today.net_characters)} 字，${today.met_goal ? '目标达成。' : '继续保持手感。'}`

  return <section className="writing-calendar">
    <header className="calendar-hero">
      <div className="calendar-heading">
        <small>近 42 天 · {range}</small>
        <h3>码字节奏</h3>
        <p>{todayMessage}</p>
        <div className="calendar-actions"><button type="button" onClick={onReturnToWriting}>回到正文写作</button><button type="button" onClick={onAdjustGoal}>调整日目标</button></div>
      </div>
      <div className="calendar-today" data-state={today?.met_goal ? 'met' : today && today.net_characters < 0 ? 'negative' : 'open'}>
        <span>今日字数变化</span>
        <strong>{today ? formatCharacters(today.net_characters) : '—'}<small>字</small></strong>
        <small>{today?.met_goal ? `已完成 ${Math.round(today.net_characters / Math.max(1, today.target_characters) * 100)}% 日目标` : `日目标 ${today?.target_characters.toLocaleString('zh-CN') ?? '—'} 字`}</small>
      </div>
    </header>

    <dl className="calendar-metrics">
      <div><dt>近42天变化</dt><dd>{calendar.total_net_characters.toLocaleString('zh-CN')}<small>字</small></dd></div>
      <div><dt>连续创作</dt><dd>{calendar.streak_days}<small>天</small></dd></div>
      <div><dt>达标天数</dt><dd>{goalDays}<small>天</small></dd></div>
      <div><dt>创作日</dt><dd>{activeDays}<small>天</small></dd></div>
    </dl>

    <div className="calendar-board">
      <section className="calendar-current-week" aria-labelledby="calendar-current-title">
        <header className="calendar-board-head">
          <div><small>NOW</small><h4 id="calendar-current-title">近 7 天</h4><span>{timezone}</span></div>
          <div><p>正数是新增，负数表示正文变短。</p><div className="calendar-legend" aria-label="状态图例"><span data-tone="met">已达目标</span><span data-tone="writing">有新增</span><span data-tone="negative">正文减少</span></div></div>
        </header>
        <div className="calendar-current-grid" role="list" aria-label="近 7 天码字记录">
          {currentWeek.map((day, dayIndex) => {
            const progress = Math.min(100, Math.max(0, day.net_characters) / Math.max(1, day.target_characters) * 100)
            const isToday = dayIndex === currentWeek.length - 1
            const status = dayStatus(day)
            return <article className="calendar-day" key={day.date} role="listitem" aria-label={`${formatDate(day.date)} ${status}，正文变化 ${day.net_characters} 字，目标 ${day.target_characters} 字`} data-met={day.met_goal} data-negative={day.net_characters < 0} data-today={isToday}>
              <header><time dateTime={day.date}>{formatDate(day.date)}</time><span>{isToday ? '今天' : weekday(day.date)}</span></header>
              <strong>{day.net_characters === 0 ? '—' : formatCharacters(day.net_characters)}</strong>
              <small>{status}</small>
              <div className="calendar-day-track" aria-hidden="true"><span style={{ width: `${progress}%` }} /></div>
            </article>
          })}
        </div>
      </section>

      <section className="calendar-history" aria-labelledby="calendar-history-title">
        <header><div><small>ARCHIVE</small><h4 id="calendar-history-title">过去 35 天</h4></div><p>最近一周排在最前</p></header>
        <div className="calendar-history-grid" role="list" aria-label="过去 35 天码字记录">
          {historyWeeks.map((week) => <div className="calendar-history-row" role="group" aria-label={`${formatDate(week[0].date)}至${formatDate(week.at(-1)!.date)}`} key={week[0].date}>
            <div className="calendar-history-label" aria-hidden="true"><strong>{formatCompactDate(week[0].date)}—{formatCompactDate(week.at(-1)!.date)}</strong><small>{week.reduce((total, day) => total + day.net_characters, 0).toLocaleString('zh-CN')} 字</small></div>
            {week.map((day) => {
              const status = dayStatus(day)
              return <article className="calendar-history-day" key={day.date} role="listitem" title={`${formatDate(day.date)}：${status}`} aria-label={`${formatDate(day.date)} ${status}，正文变化 ${day.net_characters} 字，目标 ${day.target_characters} 字`} data-met={day.met_goal} data-negative={day.net_characters < 0} data-active={day.net_characters > 0}>
                <time dateTime={day.date}>{formatCompactDate(day.date)}</time><strong>{day.net_characters === 0 ? '—' : formatCharacters(day.net_characters)}</strong>
              </article>
            })}
          </div>)}
        </div>
      </section>
    </div>
  </section>
}

function GraphView({ nodes, edges }: { nodes: StoryGraphNode[]; edges: StoryGraphEdge[] }) {
  const positioned = useMemo(() => nodes.map((node, index) => ({ ...node, x: 200 + 155 * Math.cos(index * 2 * Math.PI / Math.max(1, nodes.length)), y: 150 + 105 * Math.sin(index * 2 * Math.PI / Math.max(1, nodes.length)) })), [nodes])
  const byId = new Map(positioned.map((node) => [node.id, node]))
  if (!nodes.length) return <p>暂无正式账本节点。图谱不读取 AI 候选或沙盘假设。</p>
  return <svg className="author-graph" viewBox="0 0 400 300" role="img" aria-label="故事关系图"><g>{edges.map((edge) => { const source = byId.get(edge.source); const target = byId.get(edge.target); return source && target ? <g key={edge.id}><line x1={source.x} y1={source.y} x2={target.x} y2={target.y} /><text x={(source.x + target.x) / 2} y={(source.y + target.y) / 2}>{edge.label}</text></g> : null })}</g>{positioned.map((node) => <g key={node.id} transform={`translate(${node.x} ${node.y})`}><circle r="30" /><text textAnchor="middle" y="4">{node.label.slice(0, 7)}</text></g>)}</svg>
}

function GraphList({ nodes, edges }: { nodes: StoryGraphNode[]; edges: StoryGraphEdge[] }) {
  const names = new Map(nodes.map((node) => [node.id, node.label]))
  return <ul className="graph-list">{edges.map((edge) => <li key={edge.id}><strong>{names.get(edge.source) ?? '未知'}</strong><span>{edge.label} · {edge.status}</span><strong>{names.get(edge.target) ?? '未知'}</strong></li>)}</ul>
}
