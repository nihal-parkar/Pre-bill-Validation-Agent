export const API_BASE: string = (import.meta.env.VITE_API_BASE_URL as string | undefined) ?? ''
const PREFIX = '/api/v1'
const TOKEN_KEY = 'billguard.token'

export class ApiError extends Error {
  status: number
  code?: string
  constructor(message: string, status: number, code?: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
  }
}

let token: string | null = null
try { token = sessionStorage.getItem(TOKEN_KEY) } catch { /* storage unavailable */ }
let demo = false
let onUnauthorized: (() => void) | null = null

export function getToken() { return token }
export function setToken(t: string | null) {
  token = t
  try { if (t) sessionStorage.setItem(TOKEN_KEY, t); else sessionStorage.removeItem(TOKEN_KEY) } catch { /* ignore */ }
}
export function setDemoMode(on: boolean) { demo = on }
export function isDemoMode() { return demo }
export function setUnauthorizedHandler(fn: (() => void) | null) { onUnauthorized = fn }

type Query = Record<string, string | number | boolean | null | undefined>
export interface RequestOptions { method?: 'GET' | 'POST'; query?: Query; body?: unknown; signal?: AbortSignal }

export function buildUrl(path: string, query?: Query) {
  const qs = new URLSearchParams()
  Object.entries(query ?? {}).forEach(([k, v]) => { if (v !== undefined && v !== null && v !== '') qs.set(k, String(v)) })
  const s = qs.toString()
  return `${API_BASE}${PREFIX}${path}${s ? `?${s}` : ''}`
}

export function normaliseError(payload: unknown, status: number): ApiError {
  const p = payload as { error?: { message?: string; code?: string }; detail?: unknown } | null
  if (p?.error?.message) return new ApiError(p.error.message, status, p.error.code)
  if (typeof p?.detail === 'string') return new ApiError(p.detail, status)
  if (Array.isArray(p?.detail)) {
    const msg = (p!.detail as { msg?: string; loc?: unknown[] }[]).map((d) => `${(d.loc ?? []).slice(1).join('.')}: ${d.msg}`).join('; ')
    return new ApiError(msg || 'Validation error', status, 'validation_error')
  }
  return new ApiError(status ? `Request failed (HTTP ${status})` : 'Network error', status)
}

export async function api<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  const method = opts.method ?? 'GET'
  if (demo) {
    const { demoRequest } = await import('../demo/router')
    return demoRequest<T>(method, path, opts.query)
  }
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (token) headers.Authorization = `Bearer ${token}`
  if (opts.body !== undefined) headers['Content-Type'] = 'application/json'
  let res: Response
  try {
    res = await fetch(buildUrl(path, opts.query), {
      method, headers, signal: opts.signal,
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
    })
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e
    throw new ApiError('Cannot reach the BillGuard API. Check that the backend is running.', 0, 'network_error')
  }
  let payload: unknown = null
  const text = await res.text()
  if (text) { try { payload = JSON.parse(text) } catch { payload = null } }
  if (!res.ok) {
    if (res.status === 401 && path !== '/auth/login') {
      setToken(null)
      onUnauthorized?.()
    }
    throw normaliseError(payload, res.status)
  }
  return payload as T
}

export const get = <T,>(path: string, query?: Query, signal?: AbortSignal) => api<T>(path, { query, signal })
export const post = <T,>(path: string, body?: unknown, query?: Query) => api<T>(path, { method: 'POST', body: body ?? {}, query })
