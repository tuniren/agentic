import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

test.beforeEach(async ({ page }, info) => {
  if (info.title.startsWith('shows actual')) {
    const response = await page.request.post('/api/auth/login', { data: {
      username: process.env.AGENTIC_USERNAME || 'liyd', password: process.env.AGENTIC_PASSWORD || 'Admin@9527',
    } })
    expect(response.ok()).toBe(true)
  } else {
    await page.route('**/api/auth/me', (route) => route.fulfill({ json: { user: { id: 'test-user', username: 'test' } } }))
  }
})

const docs = Array.from({ length: 25 }, (_, index) => ({
  id: `doc-${index}`, namespace: index % 2 ? 'alpha' : 'beta', source: index === 24 ? 'src/service.py' : `docs/${index}.md`,
  title: index === 24 ? 'Python 服务源码' : `收录文档 ${index + 1}`, metadata: { owner: '平台团队' }, chunks: index + 1, updatedAt: `2026-12-${String(index + 1).padStart(2, '0')}T12:00:00Z`,
}))

async function mockLibrary(page: Page) {
  await page.route('**/api/documents?**', (route) => {
    const params = new URL(route.request().url()).searchParams
    let items = params.get('query') ? docs.filter((doc) => `${doc.title} ${doc.source}`.includes(params.get('query')!)) : [...docs]
    if (params.get('format') === 'markdown') items = items.filter((doc) => /\.md$/i.test(doc.source))
    if (params.get('format') === 'other') items = items.filter((doc) => !/\.md$/i.test(doc.source))
    const sort = params.get('sort') || 'updatedAt'
    items = items.sort((a, b) => String(a[sort as keyof typeof a]).localeCompare(String(b[sort as keyof typeof b])) * (params.get('order') === 'asc' ? 1 : -1))
    const limit = Number(params.get('limit')); const offset = Number(params.get('offset'))
    return route.fulfill({ json: { items: items.slice(offset, offset + limit), total: items.length, limit, offset } })
  })
  await page.route('**/api/documents/*?**', (route) => {
    const url = new URL(route.request().url())
    if (url.pathname.endsWith('/stats')) return route.fulfill({ json: { total: 25, markdownDocuments: 24, otherDocuments: 1, totalChunks: 325, lastUpdatedAt: docs[24].updatedAt } })
    if (url.pathname.endsWith('/resolve')) return route.fulfill({ json: docs[0] })
    const doc = docs.find((doc) => url.pathname.endsWith(`/${doc.id}`))
    return doc ? route.fulfill({ json: doc }) : route.fulfill({ status: 404, json: { message: '文档不存在或已被删除。' } })
  })
  await page.route('**/mcp', (route) => {
    const rpc = route.request().postDataJSON()
    if (!rpc.id) return route.fulfill({ status: 202, body: '' })
    if (rpc.method === 'initialize') return route.fulfill({ json: { jsonrpc: '2.0', id: rpc.id, result: { protocolVersion: '2025-06-18', capabilities: {}, serverInfo: { name: 'agentic', version: 'test' } } } })
    const id = rpc.params.arguments.documentId
    const content = id === 'doc-24' ? 'def service():\n    return "ready"' : '## 详细说明\n\n统一文档正文\n\n[相邻文档](0.md)'
    return route.fulfill({ json: { jsonrpc: '2.0', id: rpc.id, result: { isError: false, content: [{ type: 'text', text: JSON.stringify({ documentId: id, source: 'docs/test.md', startLine: 1, endLine: content.split('\n').length, totalLines: content.split('\n').length, content, truncated: false }) }] } } })
  })
}

function table(page: Page) { return page.locator('.documents-card table') }

test('shows actual global collection totals and opens full content on demand', async ({ page }) => {
  const errors: string[] = []; const reads: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('request', (request) => { if (request.url().endsWith('/mcp')) reads.push(request.url()) })
  const response = await page.request.get('/api/documents/stats')
  const stats = await response.json()
  expect(stats.total).toBeGreaterThan(0)
  await page.goto('/documents')
  await expect(page.locator('.management-content')).toHaveAttribute('aria-label', '文档列表')
  await expect(page.locator('.overview-cards')).toHaveCount(0)
  await expect(table(page).getByRole('row')).toHaveCount(Math.min(stats.total, 20) + 1)
  await expect(page.getByRole('menuitem', { name: '文档列表' })).toBeVisible()
  await expect(page.getByRole('link', { name: '打开检索页面' })).toHaveCount(0)
  await expect(page.getByRole('dialog')).toHaveCount(0)
  expect(reads).toEqual([])
  await page.screenshot({ path: '.tools/management-desktop.png', fullPage: true })
  await page.getByRole('menuitem', { name: '文档统计' }).click()
  await expect(table(page)).toHaveCount(0)
  for (const [index, value] of [stats.total, stats.markdownDocuments, stats.otherDocuments, stats.totalChunks].entries()) {
    await expect(page.locator('.overview-cards .stat-value').nth(index)).toHaveText(value.toLocaleString('en-US'))
  }
  await page.getByRole('menuitem', { name: '文档列表', exact: false }).click()
  await expect(table(page).getByRole('row')).toHaveCount(Math.min(stats.total, 20) + 1)
  await table(page).getByRole('button', { name: /^查看 / }).first().click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await expect(page.getByText(/已展示完整文档/)).toBeVisible()
  await page.getByText('源码', { exact: true }).click()
  await expect(page.getByLabel('文档源码')).not.toBeEmpty()
  await page.screenshot({ path: '.tools/management-detail.png', fullPage: true })
  await page.getByRole('dialog').getByRole('button', { name: '关闭', exact: true }).click()
  await expect(page.getByRole('dialog')).not.toBeVisible()
  const searched = page.waitForResponse((response) => {
    const url = new URL(response.url())
    return url.pathname === '/api/documents' && url.searchParams.get('query') === '数据库部署'
  })
  await page.getByRole('textbox', { name: '检索文档' }).fill('数据库部署')
  const searchResponse = await searched
  expect(searchResponse.ok()).toBe(true)
  const matches = await searchResponse.json() as { mode: string; items: { id: string; score: number }[] }
  expect(matches.mode).toBe('semantic')
  expect(matches.items.length).toBeGreaterThan(0)
  expect(new Set(matches.items.map((item) => item.id)).size).toBe(matches.items.length)
  expect(matches.items.map((item) => item.score)).toEqual(matches.items.map((item) => item.score).sort((a, b) => b - a))
  await expect(table(page).getByRole('row')).toHaveCount(matches.items.length + 1)
  expect(errors).toEqual([])
})

test('paginates and searches all formats on the separate document list', async ({ page }) => {
  await mockLibrary(page)
  const requests: URL[] = []
  page.on('request', (request) => { if (request.url().includes('/api/documents?')) requests.push(new URL(request.url())) })
  await page.goto('/documents')
  await expect(table(page).getByRole('row')).toHaveCount(21)
  await expect(table(page).getByText('Python 服务源码', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: '下一页', exact: true }).click()
  await expect(table(page).getByRole('row')).toHaveCount(6)
  expect(requests.some((url) => url.searchParams.get('offset') === '20')).toBe(true)
  await page.getByRole('textbox', { name: '检索文档' }).fill('service.py')
  await expect(table(page).getByRole('row')).toHaveCount(2)
  await expect(table(page)).toContainText('Python 服务源码')
  await expect(page.locator('.overview-cards')).toHaveCount(0)
  expect(requests.at(-1)?.searchParams.get('offset')).toBe('0')
  expect(requests.at(-1)?.searchParams.get('mode')).toBe('semantic')
  expect(requests.at(-1)?.searchParams.get('sort')).toBe('relevance')
  await page.reload()
  await expect(page.getByRole('textbox', { name: '检索文档' })).toHaveValue('service.py')
  await expect(table(page).getByRole('row')).toHaveCount(2)
})

test('sorts on the server and preserves list state when closing details and using history', async ({ page }) => {
  await mockLibrary(page)
  await page.goto('/documents?page=2&size=20')
  await expect(table(page).getByRole('row')).toHaveCount(6)
  await table(page).getByRole('columnheader', { name: /来源路径/ }).click()
  await expect(page).toHaveURL(/sort=source&order=asc/)
  await expect(table(page).getByRole('row')).toHaveCount(21)
  await table(page).getByRole('button', { name: '收录文档 1', exact: true }).click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await expect(page.getByText(/已展示完整文档/)).toBeVisible()
  await page.getByRole('dialog').getByRole('button', { name: '关闭', exact: true }).click()
  await expect(page.getByRole('dialog')).not.toBeVisible()
  await expect(page).toHaveURL(/sort=source&order=asc&view=list$/)
  await page.goBack()
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.reload()
  await expect(page.getByText(/已展示完整文档/)).toBeVisible()
})

test('opens old reader links without scope and follows document-relative links', async ({ page }) => {
  await mockLibrary(page)
  const requests: URL[] = []; const calls: Record<string, unknown>[] = []
  page.on('request', (request) => {
    if (request.url().includes('/api/')) requests.push(new URL(request.url()))
    if (request.url().endsWith('/mcp') && request.postDataJSON().method === 'tools/call') calls.push(request.postDataJSON().params.arguments)
  })
  await page.goto('/read?namespace=alpha&document=doc-1')
  await expect(page.getByRole('dialog').getByRole('heading', { name: '收录文档 2', exact: true })).toBeVisible()
  await expect(page.getByText(/已展示完整文档/)).toBeVisible()
  expect(new URL(page.url()).searchParams.has('namespace')).toBe(false)
  await page.getByRole('link', { name: '相邻文档', exact: true }).click()
  await expect(page.getByRole('dialog').getByRole('heading', { name: '收录文档 1', exact: true })).toBeVisible()
  expect(requests.some((url) => url.pathname.endsWith('/resolve') && url.searchParams.get('documentId') === 'doc-1')).toBe(true)
  expect(requests.every((url) => !url.searchParams.has('namespace') && !url.pathname.includes('/namespaces'))).toBe(true)
  expect(calls.every((args) => !Object.hasOwn(args, 'namespace'))).toBe(true)
  await page.getByRole('dialog').getByText('文档信息', { exact: true }).click()
  await expect(page.getByText('平台团队', { exact: true })).toBeVisible()
  await expect(page.getByText('alpha', { exact: true })).toHaveCount(0)
})

test('shows errors and empty states and recovers without fabricated collection counts', async ({ page }) => {
  await mockLibrary(page)
  let fail = true
  await page.route('**/api/documents?**', (route) => fail ? route.fulfill({ status: 503, json: { message: '数据库连接暂时不可用' } }) : route.fallback())
  await page.goto('/documents')
  await expect(page.getByText('数据库连接暂时不可用')).toBeVisible()
  fail = false
  await page.getByRole('button', { name: '重新连接' }).click()
  await expect(table(page).getByRole('row')).toHaveCount(21)
  await page.getByRole('textbox', { name: '检索文档' }).fill('不存在的文档')
  await expect(page.getByText('无匹配文档')).toBeVisible()
  await expect(page.locator('.overview-cards')).toHaveCount(0)
  await page.route('**/api/documents/stats?**', (route) => route.fulfill({ status: 503, json: { message: '统计服务暂时不可用' } }))
  await page.getByRole('menuitem', { name: '文档统计' }).click()
  await page.getByRole('button', { name: /刷新/ }).click()
  await expect(page.getByText('收录概况暂时无法加载')).toBeVisible()
  await expect(page.locator('.overview-cards .statistic').first()).toContainText('—')
})

test('opens non-Markdown files as text and handles missing document IDs', async ({ page }) => {
  await mockLibrary(page)
  await page.goto('/documents?document=doc-24')
  await expect(page.getByLabel('文档源码')).toContainText('def service():')
  await expect(page.getByRole('dialog').getByText('PY', { exact: true })).toBeVisible()
  await page.goto('/documents?document=missing')
  await expect(page.getByText('文档不存在或已被删除。')).toBeVisible()
  await page.getByRole('button', { name: '返回文档列表' }).click()
  await expect(page.getByRole('dialog')).not.toBeVisible()
  await expect(table(page).getByRole('row')).toHaveCount(21)
})

test('keeps desktop columns and opens document details', async ({ page }) => {
  await mockLibrary(page)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/documents')
  await expect(table(page).getByRole('row')).toHaveCount(21)
  await expect(table(page).getByRole('columnheader')).toHaveCount(6)
  await expect(page.locator('.management-sider')).toBeVisible()
  await table(page).getByRole('button', { name: 'Python 服务源码', exact: true }).click()
  await expect(page.getByLabel('文档源码')).toContainText('def service():')
  await expect(page.getByRole('dialog')).toBeVisible()
  expect((await page.getByRole('dialog').boundingBox())!.width).toBeCloseTo(1080, 1)
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).not.toBeVisible()
  await expect(table(page).getByRole('columnheader')).toHaveCount(6)
})

test('separates statistics and list and preserves list state across menu history', async ({ page }) => {
  await mockLibrary(page)
  const requests: string[] = []
  page.on('request', request => requests.push(new URL(request.url()).pathname))
  await page.setViewportSize({ width: 2560, height: 1000 })
  await page.goto('/search?q=old&type=memories')
  await expect(page.locator('.management-main header, .management-main h1, .management-main [aria-label="面包屑"]')).toHaveCount(0)
  const layout = await page.locator('.management-content').evaluate(el => {
    const main = el.parentElement!.getBoundingClientRect(); const content = el.getBoundingClientRect()
    const account = document.querySelector('.management-sider .account-controls')!.getBoundingClientRect()
    const sidebar = document.querySelector('.management-sider')!.getBoundingClientRect()
    return { top: content.top, rightGap: main.right - content.right, leftGap: content.left - main.left,
      accountInsideSidebar: account.left >= sidebar.left && account.right <= sidebar.right,
      accountAtBottom: Math.abs(account.bottom - window.innerHeight) < 1 }
  })
  expect(layout).toEqual({ top: 0, rightGap: 0, leftGap: 0, accountInsideSidebar: true, accountAtBottom: true })
  await expect(page).toHaveURL(/\/documents$/)
  await expect(page.locator('.management-content')).toHaveAttribute('aria-label', '文档列表')
  await expect(page.getByRole('link', { name: '知识检索', exact: true })).toHaveCount(0)
  await expect(page.getByRole('menuitem')).toHaveCount(5)
  await expect(page.getByRole('menuitem', { name: '用户画像', exact: true })).toBeVisible()
  await expect(page.getByRole('menuitem', { name: 'Keycenter', exact: true })).toBeVisible()
  await page.getByRole('textbox', { name: '检索文档' }).fill('service.py')
  await expect(table(page).getByRole('row')).toHaveCount(2)
  await page.getByRole('menuitem', { name: '文档统计', exact: false }).click()
  await expect(page).toHaveURL(/view=stats/)
  await expect(page.locator('.overview-cards .statistic').first()).toContainText('25')
  await expect(table(page)).toHaveCount(0)
  await page.reload()
  await expect(page.getByRole('menuitem', { name: '文档统计', exact: false })).toHaveClass(/selected/)
  await page.getByRole('menuitem', { name: '文档列表', exact: false }).click()
  await expect(page.getByRole('textbox', { name: '检索文档' })).toHaveValue('service.py')
  await expect(table(page).getByRole('row')).toHaveCount(2)
  await expect(page.locator('.overview-cards')).toHaveCount(0)
  await page.goBack()
  await expect(page).toHaveURL(/view=stats/)
  await page.getByRole('button', { name: '折叠侧边栏', exact: true }).click()
  await expect(page.locator('.management-shell')).toHaveClass(/sidebar-collapsed/)
  await page.getByRole('button', { name: '展开侧边栏', exact: true }).click()
  await expect(page.getByRole('menuitem', { name: '文档列表', exact: false })).toBeVisible()
  expect(requests.some(path => path.startsWith('/api/search'))).toBe(false)
})

test('scrolls the page over the document list without a nested vertical scroll area', async ({ page }) => {
  await mockLibrary(page)
  await page.goto('/documents')
  await expect(table(page).getByRole('row')).toHaveCount(21)
  await expect(page.locator('.overview-cards')).toHaveCount(0)
  const row = table(page).getByRole('row').nth(3)
  await row.hover()
  await page.mouse.wheel(0, 500)
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(100)
  const nestedScrollers = await page.locator('.management-main').evaluate(el => [el, ...el.querySelectorAll('*')].filter(node => {
    const style = getComputedStyle(node)
    return /auto|scroll/.test(style.overflowY) && node.scrollHeight > node.clientHeight + 1
  }).length)
  expect(nestedScrollers).toBe(0)
  await page.getByRole('button', { name: '下一页', exact: true }).click()
  await expect(table(page).getByRole('row')).toHaveCount(6)
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0)
})
