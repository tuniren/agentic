import { Fragment, useCallback, useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import Icon from './components/Icon'
import Keycenter from './components/Keycenter'
import Profile from './components/Profile'
import DocumentDialog from './components/DocumentDialog'
import MarkdownReader from './components/MarkdownReader'
import { errorMessage, getDocumentStats, getDocumentSummary, listDocuments, readDocument, resolveDocument } from './lib/knowledge'
import type { DocumentSort, DocumentStats, DocumentSummary, FullDocument, SortOrder } from './lib/knowledge'
import { hashForHeading, resolveDocumentLink } from './lib/markdown'
import type { Heading } from './lib/markdown'

type Location = { id?: string; view: 'stats' | 'list' | 'keycenter' | 'profile'; page: number; pageSize: number; query: string; sort: DocumentSort; order: SortOrder }
type Library = { items: DocumentSummary[]; total: number; loading: boolean; error?: string }
type Reading = { id?: string; loading: boolean; document?: FullDocument; error?: string; progress?: string }

function locationFromUrl(): Location {
  const url = new URL(window.location.href)
  url.searchParams.delete('namespace')
  url.searchParams.delete('format')
  if (url.pathname === '/' || url.pathname === '/search') {
    url.pathname = '/documents'
    for (const key of ['q', 'type', 'mode', 'kind', 'minScore', 'limit']) url.searchParams.delete(key)
  }
  window.history.replaceState(null, '', url)
  const params = url.searchParams
  return { id: params.get('document') || undefined, page: Math.max(1, Number(params.get('page')) || 1), pageSize: [10, 20, 50].includes(Number(params.get('size'))) ? Number(params.get('size')) : 20, query: params.get('query') || '', view: url.pathname === '/profile' ? 'profile' : url.pathname === '/keycenter' ? 'keycenter' : params.get('document') || params.get('view') !== 'stats' ? 'list' : 'stats', sort: (['relevance', 'updatedAt', 'title', 'source', 'chunks'].includes(params.get('sort') || '') ? params.get('sort') : params.get('query') ? 'relevance' : 'updatedAt') as DocumentSort, order: params.get('order') === 'asc' ? 'asc' : 'desc' }
}

const dateFormatter = new Intl.DateTimeFormat('zh-CN', { month: 'long', day: 'numeric', year: 'numeric' })
function formatDate(value: string) {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '更新时间未知' : dateFormatter.format(date)
}

export default function App({ account }: { account: ReactNode }) {
  const [notice, setNotice] = useState('')
  const [menuOpen, setMenuOpen] = useState(true)
  useEffect(() => { if (!notice) return; const timer = window.setTimeout(() => setNotice(''), 3000); return () => window.clearTimeout(timer) }, [notice])
  const [location, setLocation] = useState(locationFromUrl)
  const [resolved, setResolved] = useState<{ id: string; summary?: DocumentSummary; error?: string }>()
  const [library, setLibrary] = useState<Library>({ items: [], total: 0, loading: true })
  const [reading, setReading] = useState<Reading>({ loading: false })
  const [filter, setFilter] = useState(location.query)
  const [revision, setRevision] = useState(0)
  const [collapsed, setCollapsed] = useState(false)
  const [mode, setMode] = useState<'阅读' | '源码'>('阅读')
  const [headings, setHeadings] = useState<Heading[]>([])
  const [stats, setStats] = useState<{ data?: DocumentStats; error?: string }>({})
  const [copied, setCopied] = useState(false)
  const [pendingHash, setPendingHash] = useState('')
  const reader = useRef<HTMLDivElement>(null)

  const navigate = useCallback((next: Location, replace = false) => {
    const url = new URL(window.location.href)
    url.pathname = next.view === 'profile' ? '/profile' : next.view === 'keycenter' ? '/keycenter' : '/documents'
    url.search = new URLSearchParams({ page: String(next.page), size: String(next.pageSize), sort: next.sort, order: next.order, view: next.view, ...(next.query ? { query: next.query } : {}), ...(next.id ? { document: next.id } : {}) }).toString()
    url.hash = ''
    window.history[replace ? 'replaceState' : 'pushState'](null, '', url)
    setLocation(next)
  }, [])

  useEffect(() => {
    const listener = () => { const next = locationFromUrl(); setLocation(next); setFilter(next.query) }
    window.addEventListener('popstate', listener)
    return () => window.removeEventListener('popstate', listener)
  }, [])

  useEffect(() => {
    if (location.view !== 'list' || filter.trim() === location.query) return
    const timer = window.setTimeout(() => navigate({ ...location, query: filter.trim(), sort: filter.trim() ? 'relevance' : 'updatedAt', order: 'desc', page: 1, id: undefined }, true), 300)
    return () => window.clearTimeout(timer)
  }, [filter, location, navigate])

  useEffect(() => {
    const controller = new AbortController()
    if (location.view !== 'list') return
    setLibrary({ items: [], total: 0, loading: true })
    listDocuments(location.query, location.page, location.pageSize, location.sort, location.order, 'all', controller.signal).then((result) => {
      if (controller.signal.aborted) return
      const lastPage = Math.max(1, Math.ceil(result.total / location.pageSize))
      if (location.page > lastPage) { navigate({ ...location, page: lastPage }, true); return }
      setLibrary({ items: result.items, total: result.total, loading: false })
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setLibrary({ items: [], total: 0, loading: false, error: errorMessage(error) })
    })
    return () => controller.abort()
  }, [location.query, location.page, location.pageSize, location.sort, location.order, location.view, revision, navigate])

  const documents = library.items
  const pageSelection = documents.find((doc) => doc.id === location.id)
  const selected = pageSelection ?? (resolved && resolved.id === location.id ? resolved.summary : undefined)
  const selectedId = selected?.id
  const loadingList = library.loading
  const currentReading = reading.id === selectedId ? reading : { loading: true }
  const selectionError = resolved && resolved.id === location.id ? resolved.error : undefined
  const total = library.total

  useEffect(() => {
    if (!location.id || loadingList || pageSelection) return
    const controller = new AbortController()
    setResolved({ id: location.id })
    getDocumentSummary(location.id, controller.signal).then((summary) => {
      if (!controller.signal.aborted) setResolved({ id: summary.id, summary })
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setResolved({ id: location.id!, error: errorMessage(error) })
    })
    return () => controller.abort()
  }, [location.id, loadingList, pageSelection, revision])

  useEffect(() => {
    setHeadings([])
    setMode('阅读')
    if (!selectedId) { setReading({ loading: false }); return }
    const controller = new AbortController()
    setReading({ id: selectedId, loading: true })
    readDocument(selectedId, controller.signal, (done, total) => {
      if (!controller.signal.aborted) setReading({ id: selectedId, loading: true, progress: `${done} / ${total} 行` })
    }).then((document) => {
      if (!controller.signal.aborted) setReading({ id: selectedId, document, loading: false })
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setReading({ id: selectedId, loading: false, error: errorMessage(error) })
    })
    return () => controller.abort()
  }, [selectedId, revision])

  useEffect(() => { reader.current?.closest('.document-dialog')?.scrollTo({ top: 0 }) }, [selectedId, mode])
  useEffect(() => { document.title = selected ? `${selected.title} · 文档管理 · agentic` : `${location.view === 'profile' ? '用户画像' : location.view === 'keycenter' ? 'Keycenter' : location.view === 'stats' ? '文档统计' : '文档列表'} · agentic` }, [selected, location.view])

  const jumpTo = useCallback((id: string) => { document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' }) }, [])
  useEffect(() => {
    if (!pendingHash || !headings.length) return
    let decoded = pendingHash
    try { decoded = decodeURIComponent(pendingHash) } catch { /* Keep the literal fragment. */ }
    const heading = headings.find((item) => item.id === decoded || hashForHeading(item.text) === decoded)
    if (heading) jumpTo(heading.id)
    else setNotice('未找到链接指向的章节')
    setPendingHash('')
  }, [pendingHash, headings, jumpTo])

  function selectDocument(id: string, hash = '') {
    setPendingHash(hash)
    navigate({ ...location, id })
  }

  async function followLink(href: string) {
    if (href.startsWith('#')) { setPendingHash(href.slice(1)); return }
    if (!selected) return
    const target = resolveDocumentLink(selected.source, href)
    if (!target) return
    try {
      const doc = await resolveDocument(target.source, selected.id, new AbortController().signal)
      selectDocument(doc.id, target.hash)
    } catch (error) { setNotice(errorMessage(error)) }
  }

  async function copyDocument() {
    if (!currentReading.document) return
    try { await navigator.clipboard.writeText(currentReading.document.content); setCopied(true); window.setTimeout(() => setCopied(false), 1800) }
    catch { setNotice('无法访问剪贴板，请使用源码视图手动复制') }
  }

  function downloadDocument() {
    if (!currentReading.document || !selected) return
    const url = URL.createObjectURL(new Blob([currentReading.document.content], { type: isMarkdown(selected.source) ? 'text/markdown;charset=utf-8' : 'text/plain;charset=utf-8' }))
    const anchor = document.createElement('a'); anchor.href = url; anchor.download = selected.source.split('/').pop() || 'document.txt'; anchor.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  useEffect(() => {
    const controller = new AbortController()
    setStats({})
    getDocumentStats(controller.signal).then((data) => {
      if (!controller.signal.aborted) setStats({ data })
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setStats({ error: errorMessage(error) })
    })
    return () => controller.abort()
  }, [revision])

  useEffect(() => { window.scrollTo({ top: 0 }) }, [location.view, location.page, location.pageSize, location.query, location.sort, location.order])

  const closeDetail = () => { setPendingHash(''); navigate({ ...location, id: undefined }) }
  const pages = Math.max(1, Math.ceil(total / location.pageSize))
  const pageNumbers = [...new Set([1, location.page - 1, location.page, location.page + 1, pages])].filter((page) => page >= 1 && page <= pages).sort((a, b) => a - b)
  const sortBy = (sort: DocumentSort) => navigate({ ...location, id: undefined, page: 1, sort, order: location.sort === sort && location.order === 'asc' ? 'desc' : 'asc' })
  const changeView = (view: 'stats' | 'list' | 'keycenter' | 'profile') => navigate({ ...location, view, id: undefined })
  const refreshing = location.view === 'list' ? loadingList : !stats.data && !stats.error
  const refreshButton = <button className="icon-button" title="刷新" aria-label="刷新" onClick={() => setRevision((value) => value + 1)} disabled={refreshing}><Icon name="refresh" className={refreshing ? 'spinning' : ''} /></button>
  const headers: { label: string; sort?: DocumentSort }[] = [{ label: '文档名称', sort: 'title' }, { label: '来源路径', sort: 'source' }, { label: '格式' }, { label: '知识片段', sort: 'chunks' }, { label: '更新时间', sort: 'updatedAt' }, { label: '操作' }]

  return <div className={`management-shell${collapsed ? ' sidebar-collapsed' : ''}`}>
    <aside className="management-sider">
      <div className="sidebar-sticky">
        <div className="sider-brand">{!collapsed && <a className="management-brand" href="/documents">agentic</a>}<button className="icon-button" title={collapsed ? '展开侧边栏' : '折叠侧边栏'} aria-label={collapsed ? '展开侧边栏' : '折叠侧边栏'} onClick={() => setCollapsed((value) => !value)}><Icon name={collapsed ? 'expand' : 'collapse'} /></button></div>
        <nav aria-label="文档导航" className="manager-sidebar" role="menu">
          <button role="menuitem" className="nav-parent" aria-label="文档管理" aria-expanded={menuOpen || collapsed} onClick={() => setMenuOpen((value) => !value)} title="文档管理"><Icon name="folder" /><span className="nav-label">文档管理</span>{!collapsed && <Icon name={menuOpen ? 'down' : 'right'} className="nav-chevron" />}</button>
          {(menuOpen || collapsed) && <div className="nav-children" role="group">
            {([{ key: 'stats', icon: 'chart', label: '文档统计' }, { key: 'list', icon: 'file', label: '文档列表' }] as const).map((item) => <button key={item.key} role="menuitem" aria-label={item.label} aria-current={location.view === item.key ? 'page' : undefined} className={`nav-item${location.view === item.key ? ' selected' : ''}`} title={item.label} onClick={() => changeView(item.key)}><Icon name={item.icon} /><span className="nav-label">{item.label}</span></button>)}
          </div>}
          <button role="menuitem" aria-label="Keycenter" aria-current={location.view === 'keycenter' ? 'page' : undefined} className={`nav-item${location.view === 'keycenter' ? ' selected' : ''}`} title="Keycenter" onClick={() => changeView('keycenter')}><Icon name="key" /><span className="nav-label">Keycenter</span></button>
          <button role="menuitem" aria-label="用户画像" aria-current={location.view === 'profile' ? 'page' : undefined} className={`nav-item${location.view === 'profile' ? ' selected' : ''}`} title="用户画像" onClick={() => changeView('profile')}><Icon name="user" /><span className="nav-label">用户画像</span></button>
        </nav>
        {account}
      </div>
    </aside>
    <div className="management-main">
      <main className="management-content" aria-label={location.view === 'profile' ? '用户画像' : location.view === 'keycenter' ? 'Keycenter' : location.view === 'stats' ? '文档统计' : '文档列表'}>
        {location.view === 'profile' ? <Profile /> : location.view === 'keycenter' ? <Keycenter /> : location.view === 'stats' ? <>
          <div className="statistics-tools">{refreshButton}</div>
          {stats.error && <div className="error-panel" role="alert"><strong>收录概况暂时无法加载</strong><p>{stats.error}</p><button onClick={() => setRevision((value) => value + 1)}>重试</button></div>}
          <div className="overview-cards">{[
            { title: '全部文档', value: stats.data?.total, suffix: '份' },
            { title: 'Markdown', value: stats.data?.markdownDocuments, suffix: '份' },
            { title: '其他格式', value: stats.data?.otherDocuments, suffix: '份' },
            { title: '知识片段', value: stats.data?.totalChunks, suffix: '个' },
          ].map((item) => <section className="statistic" key={item.title} aria-label={item.title}><div className="stat-label">{item.title}</div><div className="stat-number"><span className="stat-value">{item.value?.toLocaleString() ?? '—'}</span><span className="stat-unit">{item.suffix}</span></div></section>)}</div>
        </> : <section className="documents-card" aria-label="文档列表">
          <div className="documents-tools"><div className="search-field"><Icon name="search" /><input value={filter} onChange={(event) => setFilter(event.target.value)} placeholder="描述你要查找的文档" aria-label="检索文档" title="默认按语义搜索" maxLength={1000} />{filter && <button className="clear-search" title="清空搜索" aria-label="清空搜索" onClick={() => setFilter('')}><Icon name="close" /></button>}</div>{refreshButton}</div>
          {library.error ? <div className="error-panel" role="alert"><strong>暂时无法加载文档</strong><p>{library.error}</p><button onClick={() => setRevision((value) => value + 1)}>重新连接</button></div> : <>
            <table className="documents-table" aria-label="收录文档" aria-busy={loadingList}>
              <colgroup><col /><col /><col style={{ width: 104 }} /><col style={{ width: 104 }} /><col style={{ width: 148 }} /><col style={{ width: 64 }} /></colgroup>
              <thead><tr>{headers.map((header) => <th key={header.label} scope="col" aria-sort={header.sort ? location.sort === header.sort ? location.order === 'asc' ? 'ascending' : 'descending' : 'none' : undefined}>{header.sort ? <button className="sort-button" onClick={() => sortBy(header.sort!)}>{header.label}<Icon name={location.sort === header.sort ? location.order === 'asc' ? 'up' : 'down' : 'sort'} className={location.sort === header.sort ? 'sorted' : ''} /></button> : header.label}</th>)}</tr></thead>
              <tbody>{loadingList ? <tr><td colSpan={6} className="table-state" role="status">加载中…</td></tr> : documents.length === 0 ? <tr><td colSpan={6} className="table-state">{location.query ? '无匹配文档' : '暂无文档'}</td></tr> : documents.map((doc) => <tr key={doc.id}>
                <td><div className="document-cell"><Icon name="file" className="document-icon" /><button className="text-button document-title-link" onClick={() => selectDocument(doc.id)}>{doc.title || '未命名文档'}</button></div></td>
                <td className="document-source" title={doc.source}>{doc.source}</td><td><span className="format-tag">{documentFormat(doc.source)}</span></td><td>{doc.chunks.toLocaleString()}</td><td>{formatDate(doc.updatedAt)}</td><td><button className="text-button" aria-label={`查看 ${doc.title}`} onClick={() => selectDocument(doc.id)}>查看</button></td>
              </tr>)}</tbody>
            </table>
            {!loadingList && <nav className="pagination" aria-label="文档分页"><span className="page-total">{total ? `${(location.page - 1) * location.pageSize + 1}–${Math.min(location.page * location.pageSize, total)}` : '0'} / {total.toLocaleString()}</span><button className="icon-button" aria-label="上一页" title="上一页" disabled={location.page <= 1} onClick={() => navigate({ ...location, page: location.page - 1 })}><Icon name="left" /></button>{pageNumbers.map((page, index) => <Fragment key={page}>{index > 0 && page - pageNumbers[index - 1] > 1 && <span className="page-gap">…</span>}<button className={`page-button${location.page === page ? ' current' : ''}`} aria-label={`第 ${page} 页`} aria-current={location.page === page ? 'page' : undefined} onClick={() => navigate({ ...location, page })}>{page}</button></Fragment>)}<button className="icon-button" aria-label="下一页" title="下一页" disabled={location.page >= pages} onClick={() => navigate({ ...location, page: location.page + 1 })}><Icon name="right" /></button><select aria-label="每页文档数" value={location.pageSize} onChange={(event) => navigate({ ...location, page: 1, pageSize: Number(event.target.value) })}>{[10, 20, 50].map((size) => <option key={size} value={size}>{size} / 页</option>)}</select></nav>}
          </>}
        </section>}
      </main>
    </div>
    <DocumentDialog open={Boolean(location.id)} onClose={closeDetail}>
      <div className="detail-scroll" ref={reader}>{selected ? <>
        <h2 className="document-title">{selected.title}</h2>
        <div className="detail-summary"><span className="format-tag">{documentFormat(selected.source)}</span><span>{selected.chunks} 个知识片段</span><span>{formatDate(selected.updatedAt)}</span></div>
        <details className="detail-info"><summary>文档信息</summary><dl><dt>文档 ID</dt><dd>{selected.id}</dd><dt>来源路径</dt><dd>{selected.source}</dd>{Object.entries(selected.metadata).filter(([key]) => key !== 'namespace').map(([key, value]) => <Fragment key={key}><dt>{key}</dt><dd>{typeof value === 'string' ? value : JSON.stringify(value)}</dd></Fragment>)}</dl></details>
        <div className="detail-toolbar"><div className="view-tabs" role="group" aria-label="文档显示模式">{(['阅读', '源码'] as const).map((value) => <button key={value} aria-pressed={mode === value} className={mode === value ? 'active' : ''} disabled={!currentReading.document} onClick={() => setMode(value)}>{value}</button>)}</div><div className="detail-actions"><button className="icon-button" title={copied ? '已复制' : '复制全文'} aria-label="复制全文" disabled={!currentReading.document} onClick={() => void copyDocument()}><Icon name={copied ? 'check' : 'copy'} /></button><button title="下载" disabled={!currentReading.document} onClick={downloadDocument}><Icon name="download" />下载</button></div></div>
        {currentReading.loading ? <p className="loading-document" role="status">正在读取文档{currentReading.progress ? ` · ${currentReading.progress}` : '…'}</p> : currentReading.error ? <div className="error-panel" role="alert"><strong>文档读取失败</strong><p>{currentReading.error}</p><button onClick={() => setRevision((value) => value + 1)}>重新读取</button></div> : currentReading.document ? <div className="document-layout"><article className="document-article">
          {mode === '源码' || !isMarkdown(selected.source) ? <pre className="raw-source" aria-label="文档源码">{currentReading.document.content}</pre> : <MarkdownReader content={currentReading.document.content} title={selected.title} onHeadings={setHeadings} onLink={(href) => void followLink(href)} />}
          <footer className="article-footer"><span>已展示完整文档 · {currentReading.document.totalLines} 行</span><button className="text-button" onClick={() => reader.current?.closest('.document-dialog')?.scrollTo({ top: 0, behavior: 'smooth' })}>回到顶部</button></footer>
        </article>{mode === '阅读' && isMarkdown(selected.source) && headings.length > 0 && <aside className="toc-panel" aria-label="文章目录"><strong>本文目录</strong><nav>{headings.filter((heading) => heading.level <= 3).map((heading) => <a key={heading.id} href={`#${heading.id}`} style={{ paddingLeft: (heading.level - 1) * 8 }} onClick={(event) => { event.preventDefault(); jumpTo(heading.id) }}>{heading.text}</a>)}</nav></aside>}</div> : null}
      </> : selectionError ? <div className="error-panel" role="alert"><strong>无法打开文档</strong><p>{selectionError}</p><button onClick={closeDetail}>返回文档列表</button></div> : <p className="loading-document" role="status">加载中…</p>}</div>
      {notice && <div className="notice" role="status">{notice}</div>}
    </DocumentDialog>
    {!location.id && notice && <div className="notice" role="status">{notice}</div>}
  </div>
}

function isMarkdown(source: string) { return /\.(?:md|markdown)$/i.test(source) }
function documentFormat(source: string) {
  if (isMarkdown(source)) return 'Markdown'
  return source.split('/').pop()?.match(/\.([^.]+)$/)?.[1].toUpperCase() || '文本'
}
