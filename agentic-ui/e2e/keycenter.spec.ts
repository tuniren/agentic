import { expect, test } from '@playwright/test'
import type { Entry } from '../src/lib/keycenter'

test.beforeEach(async ({ page }) => {
  const response = await page.request.post('/api/auth/login', { data: {
    username: process.env.AGENTIC_USERNAME || 'liyd', password: process.env.AGENTIC_PASSWORD || 'Admin@9527',
  } })
  expect(response.ok()).toBe(true)
})

test('Keycenter creates, reads, changes and deletes credentials without a separate login', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  let entry: Entry | undefined
  let secrets: Record<string, string> = {}
  const writes: Record<string, unknown>[] = []
  await page.route('**/api/keycenter/**', async (route) => {
    const request = route.request(); const url = new URL(request.url()); const method = request.method()
    const body = request.postDataJSON() as { entry?: Partial<Entry>; } | null
    if (method === 'POST' || method === 'PUT') {
      writes.push(body!); secrets = { ...secrets, ...body!.entry!.secrets }
      const { secrets: _, ...metadata } = body!.entry!
      entry = { ...entry, ...metadata, id: 'd0d733fb-71fe-417c-a2cb-0b9a677e19a7', revision: (entry?.revision || 0) + 1,
        createdAt: '2026-12-29T00:00:00Z', updatedAt: '2026-12-29T01:00:00Z' } as Entry
      return route.fulfill({ json: entry })
    }
    if (method === 'DELETE') { entry = undefined; return route.fulfill({ json: { deleted: true } }) }
    if (url.pathname.endsWith('/entries')) {
      const query = url.searchParams.get('query') || ''
      const items = entry && entry.name.includes(query) ? [entry] : []
      return route.fulfill({ json: { items, total: items.length } })
    }
    return route.fulfill({ json: { ...entry, secrets, secretFields: Object.keys(secrets).filter((key) => secrets[key]) } })
  })
  await page.goto('/documents')
  await page.getByRole('menuitem', { name: 'Keycenter' }).click()
  await expect(page).toHaveURL(/\/keycenter/)
  await expect(page.getByRole('table', { name: '登录信息' })).toContainText('还没有登录信息')
  await page.getByRole('button', { name: '新增登录信息', exact: true }).click()
  const dialog = page.getByRole('dialog', { name: '登录信息详情' })
  await dialog.getByLabel('名称', { exact: true }).fill('测试 GitLab')
  await dialog.getByLabel('类型', { exact: true }).selectOption('website')
  await dialog.getByLabel('主机名', { exact: true }).fill('gitlab.example.test')
  await dialog.getByLabel('URL', { exact: true }).fill('https://gitlab.example.test')
  await dialog.getByLabel('用户名', { exact: true }).fill('dev')
  await dialog.getByLabel('标签（逗号分隔）', { exact: true }).fill('lan,gitlab')
  await dialog.getByLabel('密码', { exact: true }).fill('synthetic-ui-password')
  await dialog.getByRole('button', { name: '保存', exact: true }).click()
  await expect(dialog).not.toBeVisible()
  expect(entry!.tags).toEqual(['lan', 'gitlab'])
  await expect(page.getByRole('table', { name: '登录信息' })).toContainText('测试 GitLab')
  await expect(page.locator('body')).not.toContainText('synthetic-ui-password')
  await page.getByRole('button', { name: '查看 测试 GitLab' }).click()
  await expect(dialog).toContainText('密码')
  await expect(dialog.getByLabel('密码', { exact: true })).toHaveValue('synthetic-ui-password')
  await expect(page.getByRole('button', { name: '操作记录', exact: true })).toHaveCount(0)
  await dialog.getByRole('button', { name: '编辑', exact: true }).click()
  await dialog.getByLabel('用户名', { exact: true }).fill('updated-user')
  await expect(dialog.getByLabel('密码', { exact: true })).toHaveValue('')
  await dialog.getByRole('button', { name: '保存', exact: true }).click()
  await expect(dialog).not.toBeVisible()
  expect(writes[1]).toMatchObject({ entry: { username: 'updated-user', secrets: {} } })
  expect(secrets.password).toBe('synthetic-ui-password')
  await page.getByRole('button', { name: '查看 测试 GitLab' }).click()
  await dialog.getByRole('button', { name: '删除', exact: true }).click()
  await dialog.getByRole('button', { name: '确认删除', exact: true }).click()
  await expect(dialog).not.toBeVisible()
  await expect(page.getByRole('table', { name: '登录信息' })).toContainText('还没有登录信息')
  await page.reload()
  await expect(page.getByRole('heading', { name: 'Keycenter' })).toBeVisible()
  expect(errors).toEqual([])
})

test('Keycenter displays server errors and can return to document management', async ({ page }) => {
  await page.route('**/api/keycenter/**', (route) => route.fulfill({ status: 503, json: { detail: 'Keycenter unavailable' } }))
  await page.goto('/keycenter')
  await expect(page.getByRole('alert')).toContainText('Keycenter unavailable')
  await page.getByRole('menuitem', { name: '文档列表' }).click()
  await expect(page).toHaveURL(/\/documents/)
  await expect(page.locator('.management-content')).toHaveAttribute('aria-label', '文档列表')
})
