import { authFetch } from './auth'
export const kinds = { ssh: 'SSH 主机', website: '网站平台', database: '数据库', api: 'API 服务', other: '其他' } as const
export type Kind = keyof typeof kinds
export const secretLabels = { password: '密码', token: '访问 Token', privateKey: 'SSH 私钥', passphrase: '私钥口令', notes: '私密备注' } as const
export type SecretField = keyof typeof secretLabels
export interface Entry {
  id: string; name: string; kind: Kind; host: string; ip: string; url: string; port: number | null
  username: string; tags: string[]; revision: number; createdAt: string; updatedAt: string
  secretFields?: SecretField[]; secrets?: Partial<Record<SecretField, string>>
}
export type EntryInput = Pick<Entry, 'name' | 'kind' | 'host' | 'ip' | 'url' | 'port' | 'username' | 'tags'> & { secrets: Partial<Record<SecretField, string>> }
export async function vaultApi<T>(path: string, method = 'GET', body?: unknown, signal?: AbortSignal): Promise<T> {
  const response = await authFetch(`/api/keycenter/${path}`, {
    method, cache: 'no-store', signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(25000)]) : AbortSignal.timeout(25000),
    headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!response.ok) {
    const error = await response.json().catch(() => ({})) as { detail?: string }
    throw new Error(error.detail || `Keycenter 请求失败（HTTP ${response.status}）`)
  }
  return response.json() as Promise<T>
}
