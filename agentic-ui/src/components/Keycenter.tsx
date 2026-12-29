import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import Icon from './Icon'
import { kinds, secretLabels, vaultApi } from '../lib/keycenter'
import type { Entry, EntryInput, Kind, SecretField } from '../lib/keycenter'

const blank = (): EntryInput => ({ name: '', kind: 'ssh', host: '', ip: '', url: '', port: 22, username: '', tags: [], secrets: {} })
const message = (error: unknown) => error instanceof Error ? error.message : 'Keycenter 操作失败'

export default function Keycenter() {
  const [query, setQuery] = useState('')
  const [kind, setKind] = useState('')
  const [page, setPage] = useState(0)
  const [revision, setRevision] = useState(0)
  const [rows, setRows] = useState<Entry[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [selected, setSelected] = useState<Entry>()
  const [draft, setDraft] = useState<EntryInput>(blank)
  const [editing, setEditing] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const dialog = useRef<HTMLDialogElement>(null)
  const generation = useRef(0)

  useEffect(() => {
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      setLoading(true); setError('')
      const params = new URLSearchParams({ query, kind, limit: '20', offset: String(page * 20) })
      vaultApi<{ items: Entry[]; total: number }>(`entries?${params}`, 'GET', undefined, controller.signal).then((result) => {
        setRows(result.items); setTotal(result.total)
        if (page > 0 && result.total <= page * 20) setPage(Math.max(0, Math.ceil(result.total / 20) - 1))
      }).catch((e: unknown) => { if (!controller.signal.aborted) { setRows([]); setError(message(e)) } })
        .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    }, 250)
    return () => { controller.abort(); window.clearTimeout(timer) }
  }, [query, kind, page, revision])

  useEffect(() => () => { generation.current++ }, [])

  function close() {
    generation.current++; dialog.current?.close(); setEditing(false); setDeleting(false)
    setSelected(undefined); setDraft(blank()); setBusy(false); setNotice('')
  }
  function create() {
    close(); setDraft(blank()); setEditing(true); dialog.current?.showModal()
  }
  async function open(row: Entry) {
    close(); const request = generation.current; setBusy(true); setNotice(''); dialog.current?.showModal()
    try { const entry = await vaultApi<Entry>(`entries/${row.id}`); if (generation.current === request) setSelected(entry) }
    catch (e) { if (generation.current === request) setNotice(message(e)) }
    finally { if (generation.current === request) setBusy(false) }
  }
  async function save(event: FormEvent) {
    event.preventDefault(); const request = generation.current; setBusy(true); setNotice('')
    try {
      await vaultApi<Entry>(selected ? `entries/${selected.id}` : 'entries', selected ? 'PUT' : 'POST',
        { entry: { ...draft, tags: draft.tags.map((tag) => tag.trim()).filter(Boolean) } })
      if (request === generation.current) { close(); setRevision((value) => value + 1) }
    } catch (e) { if (request === generation.current) setNotice(message(e)) }
    finally { if (request === generation.current) setBusy(false) }
  }
  function edit() {
    if (!selected) return
    setDraft({ name: selected.name, kind: selected.kind, host: selected.host, ip: selected.ip,
      url: selected.url, port: selected.port, username: selected.username, tags: [...selected.tags], secrets: {} }); setEditing(true)
  }
  async function remove() {
    if (!selected) return
    const request = generation.current; setBusy(true); setNotice('')
    try {
      await vaultApi(`entries/${selected.id}`, 'DELETE')
      if (request === generation.current) { close(); setRevision((value) => value + 1) }
    } catch (e) { if (request === generation.current) setNotice(message(e)) }
    finally { if (request === generation.current) setBusy(false) }
  }
  const secretKeys = Object.keys(secretLabels) as SecretField[]

  return <section className="keycenter" aria-label="Keycenter">
    <div className="vault-heading"><div><h1>Keycenter</h1><p>集中管理主机与平台的登录信息，供 Codex 随用随取。</p></div><div className="vault-actions"><button className="primary-button" onClick={create}>新增登录信息</button></div></div>
    {error && <div className="error-panel" role="alert">{error}<button onClick={() => setRevision((v) => v + 1)}>重试</button></div>}
    <>
      <div className="documents-tools"><div className="search-field"><Icon name="search" /><input aria-label="搜索登录信息" placeholder="名称、IP、平台、用户名或标签" value={query} onChange={(e) => { setQuery(e.target.value); setPage(0) }} maxLength={500} /></div><select aria-label="凭据类型" value={kind} onChange={(e) => { setKind(e.target.value); setPage(0) }}><option value="">全部类型</option>{Object.entries(kinds).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select><button aria-label="刷新 Keycenter" onClick={() => setRevision((v) => v + 1)}><Icon name="refresh" /></button></div>
      <div className="vault-table-scroll"><table className="documents-table" aria-label="登录信息" aria-busy={loading}><thead><tr><th>名称 / 标签</th><th>类型</th><th>地址 / 端口</th><th>用户名</th><th>更新时间</th><th>操作</th></tr></thead><tbody>{loading ? <tr><td colSpan={6}>加载中…</td></tr> : rows.length ? rows.map((row) => <tr key={row.id}><td><button className="text-button" onClick={() => void open(row)}>{row.name}</button><div className="vault-tags">{row.tags.map((tag) => <span className="format-tag" key={tag}>{tag}</span>)}</div></td><td>{kinds[row.kind]}</td><td>{row.host || row.ip || row.url || '—'}{row.port ? ` : ${row.port}` : ''}{row.host && row.ip && <div className="vault-muted">{row.ip}</div>}</td><td>{row.username || '—'}</td><td>{new Date(row.updatedAt).toLocaleDateString()}</td><td><button className="text-button" aria-label={`查看 ${row.name}`} onClick={() => void open(row)}>管理</button></td></tr>) : <tr><td colSpan={6} className="table-state">{query || kind ? '没有匹配的登录信息' : '还没有登录信息，可在此新增，或让 Codex 将对话中的凭据存入 Keycenter。'}</td></tr>}</tbody></table></div>
      <div className="pagination"><span>共 {total} 条</span><button disabled={!page || loading} onClick={() => setPage((v) => v - 1)}>上一页</button><span>第 {page + 1} 页</span><button disabled={(page + 1) * 20 >= total || loading} onClick={() => setPage((v) => v + 1)}>下一页</button></div>
    </>
    <dialog ref={dialog} className="vault-dialog" aria-label="登录信息详情" onCancel={(event) => { event.preventDefault(); close() }}>
      <div className="vault-dialog-heading"><h2>{editing ? selected ? '编辑登录信息' : '新增登录信息' : selected?.name || '登录信息'}</h2><button aria-label="关闭登录信息" onClick={close}><Icon name="close" /></button></div>
      {notice && <p className="error-panel" role="alert">{notice}</p>}
      {editing ? <form onSubmit={(event) => void save(event)} autoComplete="off"><div className="vault-form-grid">
        <label>名称<input required maxLength={200} value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} placeholder="例如：局域网 GitLab" /></label>
        <label>类型<select aria-label="类型" value={draft.kind} onChange={(e) => setDraft({ ...draft, kind: e.target.value as Kind })}>{Object.entries(kinds).map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
        {([['host', '主机名'], ['ip', 'IP 地址'], ['url', 'URL'], ['username', '用户名']] as const).map(([field, label]) => <label key={field}>{label}<input maxLength={field === 'url' ? 2048 : field === 'ip' ? 45 : field === 'host' ? 253 : 256} value={draft[field]} onChange={(e) => setDraft({ ...draft, [field]: e.target.value })} /></label>)}
        <label>端口<input type="number" min="1" max="65535" value={draft.port ?? ''} onChange={(e) => setDraft({ ...draft, port: e.target.value ? Number(e.target.value) : null })} /></label>
        <label>标签（逗号分隔）<input value={draft.tags.join(',')} onChange={(e) => setDraft({ ...draft, tags: e.target.value.split(/[,，]/) })} /></label>
      </div><p className="vault-muted">{selected ? '未输入的密钥保持原值；勾选清除可移除已存储的字段。' : '密码、Token、私钥和备注加密保存。'}</p>
      {secretKeys.map((field) => <div className="vault-secret-edit" key={field}><label>{secretLabels[field]}{field === 'notes' || field === 'privateKey' ? <textarea maxLength={65536} rows={field === 'privateKey' ? 5 : 3} value={draft.secrets[field] ?? ''} onChange={(e) => setDraft({ ...draft, secrets: { ...draft.secrets, [field]: e.target.value || undefined } })} /> : <input type="password" autoComplete="new-password" maxLength={65536} value={draft.secrets[field] ?? ''} onChange={(e) => setDraft({ ...draft, secrets: { ...draft.secrets, [field]: e.target.value || undefined } })} />}</label>{selected?.secretFields?.includes(field) && <label className="vault-clear"><input type="checkbox" checked={draft.secrets[field] === ''} onChange={(e) => setDraft({ ...draft, secrets: { ...draft.secrets, [field]: e.target.checked ? '' : undefined } })} />清除已存储的{secretLabels[field]}</label>}</div>)}
      <div className="vault-actions"><button type="button" onClick={close}>取消</button><button className="primary-button" disabled={busy} type="submit">{busy ? '保存中…' : '保存'}</button></div></form> : selected ? <>
        <dl className="vault-details">{[['类型', kinds[selected.kind]], ['主机名', selected.host], ['IP 地址', selected.ip], ['URL', selected.url], ['端口', selected.port], ['用户名', selected.username], ['标签', selected.tags.join('、')], ['ID', selected.id]].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value || '—'}</dd></div>)}</dl>
        <div className="vault-actions"><button disabled={busy} onClick={edit}>编辑</button><button className="danger-button" disabled={busy} onClick={() => setDeleting(true)}>删除</button></div>
        <div className="vault-secret-values">{secretKeys.filter((field) => selected.secrets?.[field]).map((field) => <label key={field}>{secretLabels[field]}<textarea aria-label={secretLabels[field]} readOnly value={selected.secrets?.[field]} rows={field === 'privateKey' ? 5 : 2} /></label>)}</div>
        {deleting && <div className="error-panel"><p>确定删除「{selected.name}」的登录信息？</p><button disabled={busy} onClick={() => setDeleting(false)}>取消</button><button disabled={busy} className="danger-button" onClick={() => void remove()}>确认删除</button></div>}
      </> : busy ? <p role="status">读取中…</p> : null}
    </dialog>
  </section>
}
