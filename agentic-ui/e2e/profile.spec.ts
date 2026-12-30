import { expect, test } from '@playwright/test'
import type { ProfileItem } from '../src/lib/profile'

test.beforeEach(async ({ page }) => {
  const response = await page.request.post('/api/auth/login', { data: {
    username: process.env.AGENTIC_USERNAME || 'liyd', password: process.env.AGENTIC_PASSWORD || 'Admin@9527',
  } })
  expect(response.ok()).toBe(true)
})

test('profile shows evidence, corrects with revisions, forgets and manages exclusions', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  let item: ProfileItem | undefined = { id: '8ead67f4-660e-4c77-bc3f-7cb232ee0423', topic: 'answer_language',
    scope: 'global', category: 'collaboration', statement: '用户希望默认使用中文回答。', certainty: 'explicit',
    status: 'active', core: true, manual: false, revision: 7, updatedAt: '2026-12-29T00:00:00Z', evidence: [
      { id: 'e1', sourceId: 'memory:default:language', source: 'conversation-summary.md', origin: 'thread:1',
        quote: '用户明确说以后请默认用中文回答。', fingerprint: 'content-version', startLine: 10, endLine: 10 },
    ] }
  let exclusion = false
  const writes: unknown[] = []
  await page.route('**/api/profile/**', async (route) => {
    const req = route.request(); const path = new URL(req.url()).pathname; const method = req.method()
    if (path.endsWith('/state') || path.endsWith('/distill')) return route.fulfill({ json: {
      generation: 1, published_generation: 1, status: 'ready', configured: true, enabled: true, attempts: 0,
      counts: { total: item ? 1 : 0, manual: item?.manual ? 1 : 0, active: item ? 1 : 0 },
    } })
    if (path.endsWith('/context')) return route.fulfill({ json: { core: item ? [item] : [], relevant: [], guidance: '当前明确要求优先。', omitted: 0 } })
    if (path.endsWith('/suppressions')) return route.fulfill({ json: { items: exclusion ? [
      { id: 'exclude-1', topic: 'answer_language', scope: 'global', statement: '用户希望默认使用中文回答。' },
    ] : [] } })
    if (path.endsWith('/suppressions/exclude-1')) { exclusion = false; return route.fulfill({ json: { deleted: true } }) }
    if (method === 'PUT') {
      const body = req.postDataJSON(); writes.push(body)
      expect(body.expectedRevision).toBe(7)
      item = { ...item!, ...body, revision: 8, manual: true }
      return route.fulfill({ json: item })
    }
    if (method === 'DELETE') {
      const body = req.postDataJSON(); writes.push(body)
      expect(body).toEqual({ expectedRevision: 8, preventRelearning: true })
      item = undefined; exclusion = true; return route.fulfill({ json: { deleted: true } })
    }
    if (path.endsWith('/items')) return route.fulfill({ json: { items: item ? [item] : [], total: item ? 1 : 0 } })
    return route.fulfill({ json: item })
  })
  await page.goto('/documents')
  await page.getByRole('menuitem', { name: '用户画像' }).click()
  await expect(page).toHaveURL(/\/profile/)
  await expect(page.getByRole('heading', { name: '用户画像', exact: true })).toBeVisible()
  await page.getByRole('button', { name: '查看依据 answer_language' }).click()
  const dialog = page.getByRole('dialog', { name: '画像详情' })
  await expect(dialog).toContainText('用户明确说以后请默认用中文回答。')
  await expect(dialog).toContainText('第 10–10 行')
  await dialog.getByRole('button', { name: '纠正或更新' }).click()
  await dialog.getByLabel('认识内容', { exact: true }).fill('用户希望使用简洁的中文回答。')
  await dialog.getByRole('button', { name: '保存', exact: true }).click()
  await expect(dialog).not.toBeVisible()
  await expect(page.locator('.profile-card')).toContainText('用户希望使用简洁的中文回答。')
  await expect(page.locator('.profile-card')).toContainText('用户直接维护')
  await page.getByLabel('当前任务', { exact: true }).fill('回答一个技术问题')
  await page.getByRole('button', { name: '预览上下文' }).click()
  await expect(page.getByLabel('画像上下文')).toContainText('用户希望使用简洁的中文回答。')
  await page.getByRole('button', { name: '查看依据 answer_language' }).click()
  await dialog.getByRole('button', { name: '忘记', exact: true }).click()
  await expect(dialog.getByRole('checkbox')).toBeChecked()
  await dialog.getByRole('button', { name: '确认忘记', exact: true }).click()
  await expect(dialog).not.toBeVisible()
  await expect(page.locator('.profile-card')).toHaveCount(0)
  await page.getByRole('button', { name: '不再提取的内容' }).click()
  await expect(page.locator('.profile-exclusions')).toContainText('用户希望默认使用中文回答。')
  await page.getByRole('button', { name: '允许重新提取' }).click()
  await expect(page.locator('.profile-exclusions')).toContainText('没有排除内容。')
  await page.reload()
  await expect(page.getByRole('heading', { name: '用户画像', exact: true })).toBeVisible()
  expect(writes).toHaveLength(2)
  expect(errors).toEqual([])
})

test('profile errors remain visible and navigation works', async ({ page }) => {
  await page.route('**/api/profile/**', (route) => route.fulfill({ status: 503, json: { detail: '画像暂不可用' } }))
  await page.goto('/profile')
  await expect(page.getByRole('alert')).toContainText('画像暂不可用')
  await page.getByRole('menuitem', { name: '文档列表' }).click()
  await expect(page).toHaveURL(/\/documents/)
})
