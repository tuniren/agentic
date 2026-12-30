import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { categories, certainties, statuses, profileApi } from '../lib/profile'
import type { ProfileDraft, ProfileItem, ProfileState, Suppression } from '../lib/profile'
import Icon from './Icon'

const blank = (): ProfileDraft => ({ topic: '', scope: 'global', category: 'preferences', statement: '', certainty: 'explicit', status: 'active', core: false })
const message = (error: unknown) => error instanceof Error ? error.message : '画像操作失败'
const stateLabels: Record<string, string> = { pending: '等待整理', running: '正在整理', ready: '已更新', failed: '整理失败，将自动重试', disabled: '已暂停自动整理' }

export default function Profile() {
  const [state, setState] = useState<ProfileState>()
  const [rows, setRows] = useState<ProfileItem[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(0)
  const [query, setQuery] = useState('')
  const [category, setCategory] = useState('')
  const [status, setStatus] = useState('')
  const [revision, setRevision] = useState(0)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [selected, setSelected] = useState<ProfileItem>()
  const [draft, setDraft] = useState<ProfileDraft>(blank)
  const [editing, setEditing] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [prevent, setPrevent] = useState(true)
  const [suppressed, setSuppressed] = useState<Suppression[]>([])
  const [showSuppressed, setShowSuppressed] = useState(false)
  const [task, setTask] = useState('')
  const [project, setProject] = useState('')
  const [context, setContext] = useState<{ core: Pick<ProfileItem, 'id' | 'statement' | 'scope'>[]; relevant: Pick<ProfileItem, 'id' | 'statement' | 'scope'>[]; warning?: string; guidance: string; omitted: number }>()
  const dialog = useRef<HTMLDialogElement>(null)
  const requestId = useRef(0)
  const published = useRef<number | undefined>(undefined)

  useEffect(() => {
    const controller = new AbortController()
    let stopped = false
    const poll = async () => {
      try {
        const next = await profileApi<ProfileState>('state', 'GET', undefined, controller.signal)
        if (stopped) return
        if (published.current !== undefined && published.current !== next.published_generation) setRevision((v) => v + 1)
        published.current = next.published_generation
        setState(next)
      } catch (e) { if (!controller.signal.aborted) setError(message(e)) }
    }
    void poll()
    const timer = window.setInterval(() => void poll(), 6000)
    return () => { stopped = true; controller.abort(); window.clearInterval(timer) }
  }, [revision])

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    const timer = window.setTimeout(() => {
      const params = new URLSearchParams({ query, category, status, limit: '20', offset: String(page * 20) })
      profileApi<{ items: ProfileItem[]; total: number }>(`items?${params}`, 'GET', undefined, controller.signal).then((r) => {
        if (controller.signal.aborted) return
        setRows(r.items); setTotal(r.total)
        if (page > 0 && page * 20 >= r.total) setPage(Math.max(0, Math.ceil(r.total / 20) - 1))
      }).catch((e: unknown) => { if (!controller.signal.aborted) setError(message(e)) })
        .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    }, 200)
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [page, query, category, status, revision])

  async function action(work: () => Promise<unknown>, success: string) {
    setBusy(true); setError(''); setNotice(''); setContext(undefined)
    try { await work(); setNotice(success); setRevision((v) => v + 1) }
    catch (e) { setError(message(e)) }
    finally { setBusy(false) }
  }
  function close() { requestId.current += 1; dialog.current?.close(); setSelected(undefined); setEditing(false); setDeleting(false) }
  async function open(row?: ProfileItem) {
    setError(''); setDeleting(false); setPrevent(true)
    const generation = ++requestId.current
    if (!row) { setSelected(undefined); setDraft(blank()); setEditing(true); dialog.current?.showModal(); return }
    try {
      const item = await profileApi<ProfileItem>(`items/${row.id}`)
      if (requestId.current !== generation) return
      setSelected(item); setDraft(item); setEditing(false); dialog.current?.showModal()
    } catch (e) { if (requestId.current === generation) setError(message(e)) }
  }
  async function save(event: FormEvent) {
    event.preventDefault()
    await action(async () => {
      const { scope, category, statement, certainty, status, core } = draft
      const topic = draft.topic || `user_${crypto.randomUUID().replaceAll('-', '_')}`
      await profileApi(`items${selected ? `/${selected.id}` : ''}`, selected ? 'PUT' : 'POST',
        { topic, scope, category, statement, certainty, status, core, expectedRevision: selected?.revision || 0 })
      close()
    }, '画像已保存，相关材料将重新整理。')
  }
  async function loadSuppressed() {
    await action(async () => { const r = await profileApi<{ items: Suppression[] }>('suppressions'); setSuppressed(r.items); setShowSuppressed(true) }, '')
  }

  return <section className="profile-page">
    <header className="collection-heading"><div><span className="eyebrow">PERSONAL UNDERSTANDING</span><h1>用户画像</h1><p>从经历和表达中形成认识，让 AI 更了解你的目标、偏好和协作方式。</p></div><button className="primary-button" disabled={busy} onClick={() => void open()}>补充认识</button></header>
    {error && <div className="profile-error" role="alert">{error}</div>}
    {notice && <div className="profile-notice" role="status">{notice}</div>}
    <div className="profile-overview">
      <div><strong>{state?.counts.active ?? '—'}</strong><span>有效认识</span></div>
      <div><strong>{state?.counts.manual ?? '—'}</strong><span>直接补充或纠正</span></div>
      <div className="profile-job"><strong>{state ? stateLabels[state.status] || state.status : '读取状态…'}</strong><span>{state?.completedAt ? `上次更新：${new Date(state.completedAt).toLocaleString()}` : '将从记忆和已收录的会话总结中整理'}</span>{state && !state.configured && <span>尚未配置画像模型</span>}{state?.lastError && <span role="alert">{state.lastError}</span>}</div>
    </div>
    <div className="profile-actions"><button disabled={busy || !state?.configured} onClick={() => void action(() => profileApi('distill', 'POST', {}), '整理任务已加入队列。')}>立即整理</button><button disabled={busy || !state} onClick={() => void action(() => profileApi('distill', 'POST', { enabled: !state?.enabled }), state?.enabled ? '已暂停自动整理。' : '已恢复自动整理。')}>{state?.enabled ? '暂停自动整理' : '恢复自动整理'}</button><button disabled={busy} onClick={() => void loadSuppressed()}>不再提取的内容</button><button aria-label="刷新画像" disabled={busy} onClick={() => { setError(''); setRevision((v) => v + 1) }}><Icon name="refresh" />刷新</button></div>
    <div className="profile-filters"><input aria-label="搜索画像" placeholder="搜索认识、偏好或目标" value={query} onChange={(e) => { setQuery(e.target.value); setPage(0) }} /><select aria-label="画像维度" value={category} onChange={(e) => { setCategory(e.target.value); setPage(0) }}><option value="">所有维度</option>{Object.entries(categories).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select><select aria-label="画像状态" value={status} onChange={(e) => { setStatus(e.target.value); setPage(0) }}><option value="">所有状态</option>{Object.entries(statuses).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></div>
    {loading ? <p role="status">正在读取画像…</p> : rows.length ? <div className="profile-grid">{rows.map((row) => <article className="profile-card" key={row.id}><div className="profile-card-tags"><span>{categories[row.category]}</span><span className={`profile-status ${row.status}`}>{statuses[row.status]}</span>{row.core && <span>核心认识</span>}{row.manual && <span>用户直接维护</span>}</div><p>{row.statement}</p><div className="profile-card-meta"><span>{certainties[row.certainty]} · {row.scope === 'global' ? '全局适用' : row.scope}</span><button className="text-button" onClick={() => void open(row)} aria-label={`查看依据 ${row.topic}`}>依据与修改</button></div></article>)}</div> : <div className="profile-empty">{query || category || status ? '没有匹配的认识。' : '画像尚未形成。整理完成后会在这里展示，也可以直接补充你希望 AI 了解的信息。'}</div>}
    <div className="pagination"><span>共 {total} 条</span><button disabled={page === 0 || loading} onClick={() => setPage((v) => v - 1)}>上一页</button><span>第 {page + 1} 页</span><button disabled={(page + 1) * 20 >= total || loading} onClick={() => setPage((v) => v + 1)}>下一页</button></div>
    {showSuppressed && <section className="profile-exclusions"><h2>不再自动提取</h2><p>这些内容仅用于排除，不会作为画像提供给 AI。原始记忆和知识资料仍单独管理。</p>{suppressed.length ? suppressed.map((item) => <div key={item.id}><span>{item.statement} <small>（{item.scope}）</small></span><button disabled={busy} onClick={() => void action(async () => { await profileApi(`suppressions/${item.id}`, 'DELETE'); setSuppressed((rows) => rows.filter((r) => r.id !== item.id)) }, '已允许重新认识该主题。')}>允许重新提取</button></div>) : <p>没有排除内容。</p>}<button onClick={() => setShowSuppressed(false)}>收起</button></section>}
    <section className="profile-context"><h2>当前任务会用到哪些认识</h2><p>输入任务，查看 AI 将获得的核心认识与相关背景。</p><form onSubmit={(e) => { e.preventDefault(); void action(async () => { const r = await profileApi<typeof context>('context', 'POST', { task, ...(project ? { project } : {}) }); setContext(r) }, '') }}><input required aria-label="当前任务" placeholder="例如：帮我比较桌面应用开发框架" value={task} onChange={(e) => setTask(e.target.value)} /><input aria-label="项目名称" placeholder="项目名称（可选）" value={project} onChange={(e) => setProject(e.target.value)} /><button disabled={busy || !task.trim()} type="submit">预览上下文</button></form>{context && <div aria-label="画像上下文">{context.warning && <p role="status">{context.warning}</p>}{(['core', 'relevant'] as const).map((key) => <div key={key}><h3>{key === 'core' ? '核心认识' : '任务相关'}</h3>{context[key].length ? <ul>{context[key].map((item) => <li key={item.id}>{item.statement}<small> · {item.scope}</small></li>)}</ul> : <p>没有适用条目。</p>}</div>)}<p>{context.guidance}</p>{context.omitted > 0 && <p>受上下文长度限制，另有 {context.omitted} 条未带入。</p>}</div>}</section>
    <dialog className="vault-dialog profile-dialog" aria-label="画像详情" ref={dialog} onCancel={(e) => { e.preventDefault(); if (!busy) close() }}>
      <header><h2>{selected ? '画像详情' : '补充认识'}</h2><button className="icon-button" aria-label="关闭画像详情" disabled={busy} onClick={close}><Icon name="close" /></button></header>
      {error && <p role="alert" className="profile-error">{error}</p>}
      {editing ? <form onSubmit={(e) => void save(e)}><label>认识内容<textarea aria-label="认识内容" required maxLength={2000} value={draft.statement} onChange={(e) => setDraft({ ...draft, statement: e.target.value })} /></label><label>维度<select value={draft.category} onChange={(e) => setDraft({ ...draft, category: e.target.value as ProfileDraft['category'] })}>{Object.entries(categories).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label><label>适用范围<input required value={draft.scope} placeholder="global、project:项目名 或 context:场景" onChange={(e) => setDraft({ ...draft, scope: e.target.value })} /></label><label>状态<select value={draft.status} onChange={(e) => setDraft({ ...draft, status: e.target.value as ProfileDraft['status'] })}>{Object.entries(statuses).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label><label>确定程度<select value={draft.certainty} onChange={(e) => setDraft({ ...draft, certainty: e.target.value as ProfileDraft['certainty'] })}>{Object.entries(certainties).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label><label className="profile-checkbox"><input type="checkbox" checked={draft.core} onChange={(e) => setDraft({ ...draft, core: e.target.checked })} />作为核心认识</label><footer><button type="button" disabled={busy} onClick={() => selected ? setEditing(false) : close()}>取消</button><button className="primary-button" type="submit" disabled={busy}>保存</button></footer></form> : selected && <><p className="profile-statement">{selected.statement}</p><p>{categories[selected.category]} · {certainties[selected.certainty]} · {statuses[selected.status]} · {selected.scope}</p><h3>为什么形成这条认识</h3>{selected.evidence.length ? selected.evidence.map((e) => <article className="profile-evidence" key={e.id}><blockquote>{e.quote}</blockquote><p>{e.source}{e.startLine ? ` · 第 ${e.startLine}–${e.endLine} 行` : ''}{e.observedDate ? ` · ${e.observedDate}` : ''}</p>{e.sourceId.startsWith('document:') && <a href={`/documents?document=${e.sourceId.slice(9)}`} target="_blank" rel="noreferrer">查看原文</a>}<details><summary>来源标识与版本</summary><code>{e.sourceId}</code><br /><code>{e.fingerprint}</code></details></article>) : <p>原有依据已失效，请补充或等待重新整理。</p>}{deleting ? <div className="profile-forget"><label className="profile-checkbox"><input type="checkbox" checked={prevent} onChange={(e) => setPrevent(e.target.checked)} />不再从已有资料自动提取这项认识</label><p>原始记忆和知识资料不会删除。</p><button disabled={busy} onClick={() => setDeleting(false)}>取消</button><button disabled={busy} onClick={() => void action(async () => { await profileApi(`items/${selected.id}`, 'DELETE', { expectedRevision: selected.revision, preventRelearning: prevent }); close() }, '已忘记该项认识。')}>确认忘记</button></div> : <footer><button disabled={busy} onClick={() => setDeleting(true)}>忘记</button><button type="button" disabled={busy} onClick={() => { setDraft(selected); setEditing(true) }}>纠正或更新</button></footer>}</>}
    </dialog>
  </section>
}
