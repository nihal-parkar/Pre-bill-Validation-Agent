import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { AuthProvider } from '../auth/AuthContext'
import { setToken, setDemoMode } from '../api/client'
import { Overview } from '../pages/Overview'
import { Approvals } from '../pages/Approvals'
import { inr, pct, humanize } from '../lib/format'
import { StatusBadge } from '../components/ui'
import { ConfirmDialog } from '../components/ui'
import { summary, prebill, drafts } from '../demo/fixtures'

const calls: { method: string; url: string }[] = []
function mockFetch(routes: Record<string, unknown>) {
  globalThis.fetch = vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
    const u = String(url); const method = init?.method ?? 'GET'
    calls.push({ method, url: u })
    const key = Object.keys(routes).find((k) => u.includes(k))
    return new Response(JSON.stringify(key ? routes[key] : { ok: true }), { status: key ? 200 : 404 })
  }) as unknown as typeof fetch
}
const wrap = (ui: React.ReactNode) => render(<MemoryRouter><AuthProvider>{ui}</AuthProvider></MemoryRouter>)

beforeEach(() => { calls.length = 0; setDemoMode(false); setToken('test-token') })
afterEach(() => { setToken(null) })

describe('format helpers', () => {
  it('formats rupees with Indian grouping', () => expect(inr('1250000.00')).toContain('12,50,000'))
  it('formats pct and humanize', () => { expect(pct(0.5)).toBe('50.0%'); expect(humanize('promise_to_pay')).toBe('Promise to pay') })
})
describe('ui', () => {
  it('StatusBadge shows readable label', () => { render(<StatusBadge value="needs_review" />); expect(screen.getByText(/needs review/i)).toBeInTheDocument() })
  it('ConfirmDialog requires explicit confirm', () => {
    const onConfirm = vi.fn()
    render(<ConfirmDialog open title="Sure?" confirmLabel="Yes do it" onConfirm={onConfirm} onCancel={() => {}} />)
    expect(onConfirm).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Yes do it' }))
    expect(onConfirm).toHaveBeenCalled()
  })
})
describe('API integration', () => {
  it('Overview renders numbers returned by the API', async () => {
    mockFetch({ '/dashboard/summary': { ...summary, invoices: { ...summary.invoices, total: 4321 } } })
    wrap(<Overview />)
    await waitFor(() => expect(screen.getByText('4,321')).toBeInTheDocument())
    expect(calls[0].url).toContain('/dashboard/summary')
  })
  it('Approve → confirm posts to the approvals endpoint', async () => {
    mockFetch({ '/approvals/pending': { invoices: [prebill[1]], drafts: [] }, '/approvals/history': { items: [] } })
    wrap(<Approvals />)
    await waitFor(() => screen.getByText('DEMO-0002'))
    fireEvent.click(screen.getByRole('button', { name: /approve release/i }))
    expect(calls.some((c) => c.method === 'POST')).toBe(false) // nothing sent before confirmation
    const dialogBtn = screen.getAllByRole('button', { name: /approve release/i }).pop()!
    fireEvent.click(dialogBtn)
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url.includes('/invoices/DEMO-INV-2/approvals'))).toBe(true))
  })
  it('demo mode disables approval actions', async () => {
    setDemoMode(true)
    sessionStorage.setItem('billguard.demo', '1')
    wrap(<Approvals />)
    await waitFor(() => screen.getByText('DEMO-0002'))
    expect(screen.getByRole('button', { name: /approve release/i })).toBeDisabled()
    expect(drafts.length).toBeGreaterThan(0)
  })
})
