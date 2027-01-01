import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { api, getToken, setDemoMode, setToken, setUnauthorizedHandler } from '../api/client'
import type { LoginResponse } from '../api/types'

const EMAIL_KEY = 'billguard.email'
const DEMO_KEY = 'billguard.demo'

interface AuthState {
  authenticated: boolean
  email: string | null
  demo: boolean
  sessionExpired: boolean
  login: (email: string, password: string) => Promise<void>
  startDemo: () => void
  logout: () => void
}
const Ctx = createContext<AuthState | null>(null)

function readStore(k: string): string | null { try { return sessionStorage.getItem(k) } catch { return null } }
function writeStore(k: string, v: string | null) { try { if (v === null) sessionStorage.removeItem(k); else sessionStorage.setItem(k, v) } catch { /* ignore */ } }

export function AuthProvider({ children }: { children: ReactNode }) {
  const initialDemo = readStore(DEMO_KEY) === '1'
  if (initialDemo) setDemoMode(true)
  const [demo, setDemo] = useState(initialDemo)
  const [token, setTok] = useState<string | null>(getToken())
  const [email, setEmail] = useState<string | null>(readStore(EMAIL_KEY))
  const [sessionExpired, setExpired] = useState(false)

  const logout = useCallback(() => {
    setToken(null); setTok(null); setEmail(null); setDemo(false); setDemoMode(false)
    writeStore(EMAIL_KEY, null); writeStore(DEMO_KEY, null)
  }, [])

  useEffect(() => {
    setUnauthorizedHandler(() => { logout(); setExpired(true) })
    return () => setUnauthorizedHandler(null)
  }, [logout])

  const login = useCallback(async (e: string, password: string) => {
    const r = await api<LoginResponse>('/auth/login', { method: 'POST', body: { email: e, password } })
    setToken(r.token); setTok(r.token); setEmail(r.owner_email); writeStore(EMAIL_KEY, r.owner_email)
    setExpired(false)
  }, [])

  const startDemo = useCallback(() => {
    setToken(null); setTok(null)
    setDemoMode(true); setDemo(true); setEmail('demo-viewer (read-only)')
    writeStore(DEMO_KEY, '1'); setExpired(false)
  }, [])

  const value = useMemo<AuthState>(() => ({ authenticated: demo || !!token, email, demo, sessionExpired, login, startDemo, logout }), [demo, token, email, sessionExpired, login, startDemo, logout])
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

export function useAuth(): AuthState {
  const v = useContext(Ctx)
  if (!v) throw new Error('useAuth must be used inside AuthProvider')
  return v
}
