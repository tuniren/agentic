import { expect, test } from '@playwright/test'

test('login handles errors, retains session and clears data on logout and account changes', async ({ page }) => {
  let username: string | undefined
  await page.route('**/api/auth/**', async (route) => {
    const path = new URL(route.request().url()).pathname
    if (path.endsWith('/login')) {
      const body = route.request().postDataJSON() as { username: string; password: string }
      if (body.password !== 'synthetic-test-password') return route.fulfill({ status: 401, json: { detail: '用户名或密码错误' } })
      username = body.username
    }
    if (path.endsWith('/logout')) { username = undefined; return route.fulfill({ json: { loggedOut: true } }) }
    return username ? route.fulfill({ json: { user: { id: username, username } } }) : route.fulfill({ status: 401, json: { detail: '请登录' } })
  })
  await page.route('**/api/documents**', (route) => route.fulfill({ json: new URL(route.request().url()).pathname.endsWith('/stats')
    ? { total: 0, markdownDocuments: 0, otherDocuments: 0, totalChunks: 0, lastUpdatedAt: null }
    : { items: [], total: 0 } }))
  await page.route('**/api/keycenter/**', (route) => route.fulfill({ json: { total: 1, items: [{
    id: username, name: `${username} SSH`, kind: 'ssh', host: 'host', ip: '', url: '', port: 22,
    username, tags: [], revision: 1, createdAt: '2026-12-29T00:00:00Z', updatedAt: '2026-12-29T00:00:00Z',
  }] } }))
  await page.goto('/keycenter')
  await expect(page.getByRole('button', { name: '登录', exact: true })).toBeVisible()
  await expect(page.getByRole('menuitem')).toHaveCount(0)
  await page.getByLabel('用户名', { exact: true }).fill('alice')
  await page.getByLabel('密码', { exact: true }).fill('incorrect')
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await expect(page.getByRole('alert')).toHaveText('用户名或密码错误')
  await page.getByLabel('密码', { exact: true }).fill('synthetic-test-password')
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await expect(page.getByRole('table')).toContainText('alice SSH')
  await page.reload()
  await expect(page.getByRole('table')).toContainText('alice SSH')
  await expect(page.locator('.management-sider .account-controls')).toContainText('alice')
  await page.getByRole('button', { name: '折叠侧边栏', exact: true }).click()
  await page.getByRole('button', { name: '退出登录', exact: true }).click()
  await expect(page.getByLabel('密码', { exact: true })).toHaveValue('')
  await expect(page.getByRole('table')).toHaveCount(0)
  await page.getByLabel('用户名', { exact: true }).fill('bob')
  await page.getByLabel('密码', { exact: true }).fill('synthetic-test-password')
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await expect(page.getByRole('table')).toContainText('bob SSH')
  await expect(page.getByRole('table')).not.toContainText('alice SSH')
  await page.route('**/api/keycenter/**', (route) => route.fulfill({ status: 401, json: { detail: '请登录' } }))
  await page.getByRole('button', { name: '刷新 Keycenter', exact: true }).click()
  await expect(page.getByRole('button', { name: '登录', exact: true })).toBeVisible()
  await expect(page.getByRole('table')).toHaveCount(0)
})

test('live login separates admin from existing owner and persists through reload', async ({ page }) => {
  await page.goto('/documents')
  await page.getByLabel('用户名', { exact: true }).fill('admin')
  await page.getByLabel('密码', { exact: true }).fill(process.env.AGENTIC_PASSWORD || 'Admin@9527')
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await expect(page.getByRole('menuitem', { name: 'Keycenter', exact: true })).toBeVisible()
  await page.getByRole('menuitem', { name: 'Keycenter', exact: true }).click()
  await expect(page.getByRole('table')).toContainText('还没有登录信息')
  await page.reload()
  await expect(page.locator('.management-sider .account-controls')).toContainText('admin')
  await page.getByRole('button', { name: '退出登录', exact: true }).click()
  await page.getByLabel('用户名', { exact: true }).fill(process.env.AGENTIC_USERNAME || 'liyd')
  await page.getByLabel('密码', { exact: true }).fill(process.env.AGENTIC_PASSWORD || 'Admin@9527')
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await expect(page.getByRole('table')).toContainText('Agentic PostgreSQL')
})
