import { authFetch } from './auth'
export const categories = { background: '背景与环境', goals: '目标与关注', expertise: '知识与能力', preferences: '偏好与取舍', collaboration: '协作方式', workflow: '工作模式' } as const
export const statuses = { active: '有效', tentative: '待观察', conflicted: '存在冲突', stale: '待更新 / 已过时' } as const
export const certainties = { explicit: '明确表达', observed: '反复观察', inferred: '暂时推测' } as const
export interface Evidence {
  id: string; sourceId: string; source: string; origin: string; quote: string; fingerprint: string
  startLine?: number; endLine?: number; observedDate?: string | null
}
export interface ProfileItem {
  id: string; topic: string; scope: string; category: keyof typeof categories; statement: string
  certainty: keyof typeof certainties; status: keyof typeof statuses; core: boolean; manual: boolean
  evidence: Evidence[]; revision: number; updatedAt: string
}
export interface ProfileState {
  generation: number; published_generation: number; status: string; enabled: boolean; configured: boolean
  attempts: number; lastError?: string | null; model?: string | null; completedAt?: string | null
  counts: { total: number; active: number; manual: number }
}
export interface Suppression { id: string; topic: string; scope: string; statement: string }
export type ProfileDraft = Pick<ProfileItem, 'topic' | 'scope' | 'category' | 'statement' | 'certainty' | 'status' | 'core'>
export async function profileApi<T>(path: string, method = 'GET', body?: unknown, signal?: AbortSignal): Promise<T> {
  const response = await authFetch(`/api/profile/${path}`, {
    method, cache: 'no-store', signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(200000)]) : AbortSignal.timeout(200000),
    headers: body === undefined ? {} : { 'Content-Type': 'application/json' }, body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!response.ok) {
    const error = await response.json().catch(() => ({})) as { detail?: string }
    throw new Error(error.detail || `画像请求失败（HTTP ${response.status}）`)
  }
  return response.json() as Promise<T>
}
