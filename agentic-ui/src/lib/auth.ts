export interface User { id: string; username: string }

export async function authFetch(input: RequestInfo | URL, init?: RequestInit) {
  const response = await fetch(input, { ...init, credentials: 'same-origin' })
  if (response.status === 401 && !String(input).includes('/api/auth/')) {
    window.dispatchEvent(new Event('agentic:unauthorized'))
  }
  return response
}

export async function currentUser(signal?: AbortSignal): Promise<User | null> {
  const response = await authFetch('/api/auth/me', { signal, cache: 'no-store' })
  if (response.status === 401) return null
  if (!response.ok) throw new Error('登录服务暂时不可用，请重试。')
  return ((await response.json()) as { user: User }).user
}

export async function login(username: string, password: string): Promise<User> {
  const response = await authFetch('/api/auth/login', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ username, password }),
  })
  if (!response.ok) {
    const body = await response.json().catch(() => ({})) as { detail?: string }
    throw new Error(body.detail || '登录失败，请重试。')
  }
  return ((await response.json()) as { user: User }).user
}

export async function logout() {
  const response = await authFetch('/api/auth/logout', { method: 'POST' })
  if (!response.ok && response.status !== 401) throw new Error('退出失败，请重试。')
}
