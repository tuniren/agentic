import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import App from '../App'
import Icon from './Icon'
import { currentUser, login, logout } from '../lib/auth'
import type { User } from '../lib/auth'

export default function AuthGate() {
  const [user, setUser] = useState<User | null>(null)
  const [checking, setChecking] = useState(true)
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    setChecking(true); setError('')
    currentUser(controller.signal).then(setUser).catch((e: unknown) => {
      if (!controller.signal.aborted) setError(e instanceof Error ? e.message : '连接失败')
    }).finally(() => { if (!controller.signal.aborted) setChecking(false) })
    const expired = () => { setUser(null); setPassword(''); setError('登录已过期，请重新登录。') }
    window.addEventListener('agentic:unauthorized', expired)
    return () => { controller.abort(); window.removeEventListener('agentic:unauthorized', expired) }
  }, [])

  async function submit(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError('')
    try { setUser(await login(username, password)); setPassword('') }
    catch (e) { setError(e instanceof Error ? e.message : '登录失败') }
    finally { setBusy(false) }
  }
  async function exit() {
    setBusy(true); setError('')
    try { await logout(); setUser(null); setPassword('') }
    catch (e) { setError(e instanceof Error ? e.message : '退出失败') }
    finally { setBusy(false) }
  }
  if (checking) return <main className="login-page"><p role="status">连接中…</p></main>
  if (user) return <App key={user.id} account={<div className="account-controls">
    <span className="account-name" title={user.username}>{user.username}</span>
    <button disabled={busy} aria-label="退出登录" title={`退出登录（${user.username}）`} onClick={() => void exit()}>
      <Icon name="logout" /><span className="account-action-label">退出登录</span>
    </button>
    {error && <span className="account-error" role="alert">{error}</span>}
  </div>} />
  return <main className="login-page"><form className="login-card" onSubmit={(event) => void submit(event)}>
    <h1>agentic</h1><p>登录后访问你的知识库、记忆和 Keycenter。</p>
    {error && <p role="alert" className="error-panel">{error}</p>}
    <label>用户名<input autoComplete="username" required maxLength={128} value={username} onChange={(event) => setUsername(event.target.value)} /></label>
    <label>密码<input type="password" autoComplete="current-password" required maxLength={1024} value={password} onChange={(event) => setPassword(event.target.value)} /></label>
    <button className="primary-button" disabled={busy} type="submit">{busy ? '登录中…' : '登录'}</button>
  </form></main>
}
