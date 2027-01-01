import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { AuthProvider } from '../auth/AuthContext'
import { setToken, setDemoMode } from '../api/client'
import { PRODUCT_NAME } from '../config/brand'
import { TONE_HEX } from '../lib/status'
import { legendLabel } from '../pages/Overview'
import { PrebillList } from '../pages/PrebillList'
import { QualityPage } from '../pages/Quality'

const urls: string[] = []
function mockFetch(payloadFor: (url: string) => unknown) {
  globalThis.fetch = vi.fn(async (url: RequestInfo | URL) => {
    urls.push(String(url))
    return new Response(JSON.stringify(payloadFor(String(url))), { status: 200 })
  }) as unknown as typeof fetch
}
const wrap = (ui: React.ReactNode, path = '/') => render(<MemoryRouter initialEntries={[path]}><AuthProvider>{ui}</AuthProvider></MemoryRouter>)
beforeEach(() => { urls.length = 0; setDemoMode(false); setToken('t') })
afterEach(() => { setToken(null) })

const rgb = (hex: string) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16))
const distance = (a: string, b: string) => Math.hypot(...rgb(a).map((v, i) => v - rgb(b)[i]))

describe('branding', () => {
  it('uses the configurable product name with a safe default', () => expect(PRODUCT_NAME).toBe('BillGuard AI'))
})

describe('pie chart colours and legend', () => {
  it('uses clearly different colours for every category shown', () => {
    const used = [TONE_HEX.green, TONE_HEX.amber, TONE_HEX.red, TONE_HEX.violet, TONE_HEX.teal, TONE_HEX.gray]
    expect(new Set(used).size).toBe(used.length)
    for (let i = 0; i < used.length; i++) for (let j = i + 1; j < used.length; j++) expect(distance(used[i], used[j])).toBeGreaterThan(70)
  })
  it('legend text carries the count and percentage so colour is not the only signal', () => {
    const items = [{ name: 'PASS', value: 30 }, { name: 'HOLD', value: 10 }]
    expect(legendLabel('PASS', items)).toBe('PASS: 30 (75%)')
    expect(legendLabel('HOLD', items)).toBe('HOLD: 10 (25%)')
    expect(legendLabel('PASS', [{ name: 'PASS', value: 0 }])).toBe('PASS: 0 (0%)')
  })
})

describe('invoice list filters and sorting', () => {
  const list = { items: [], count: 0, limit: 25, offset: 0 }
  it('sends every active filter and the sort to the server', async () => {
    mockFetch(() => list)
    wrap(<PrebillList mode="invoices" />, '/invoices?severity=high&min_amount=1000&max_amount=5000&sort_by=amount&order=desc&status=held')
    await waitFor(() => expect(urls.length).toBeGreaterThan(0))
    const url = new URL(urls[0], 'http://x')
    expect(Object.fromEntries(url.searchParams)).toMatchObject({ severity: 'high', min_amount: '1000', max_amount: '5000', sort_by: 'amount', order: 'desc', status: 'held' })
    expect(screen.getByRole('button', { name: /clear filters/i })).toBeInTheDocument()
  })
  it('changing the sort control requests the new sort', async () => {
    mockFetch(() => list)
    wrap(<PrebillList mode="invoices" />)
    await waitFor(() => expect(urls.length).toBe(1))
    fireEvent.change(screen.getByLabelText('Sort by'), { target: { value: 'amount' } })
    await waitFor(() => expect(urls.some((u) => u.includes('sort_by=amount'))).toBe(true))
  })
  it('explains an impossible amount range and does not call the server for it', async () => {
    mockFetch(() => list)
    wrap(<PrebillList mode="invoices" />, '/invoices?min_amount=500&max_amount=100')
    expect(await screen.findByRole('alert')).toHaveTextContent(/minimum amount cannot be greater/i)
    expect(urls).toHaveLength(0)
  })
})

describe('quality page', () => {
  it('shows measured values and labels the rest unavailable', async () => {
    mockFetch(() => ({ environments: [
      { environment: 'testing', status: 'measured', generated_at: '2026-12-29T00:00:00Z', tests: { total: 10, passed: 9, failed: 1, skipped: 0 },
        coverage: { line_percent: 84, branch_percent: 75.2, critical_modules: {} }, targets: { line_coverage_percent: 95, branch_coverage_percent: 90 }, deployment: { status: 'not_reported' } },
      { environment: 'production', status: 'unavailable', reason: 'production instrumentation is required' },
    ] }))
    wrap(<QualityPage />)
    expect(await screen.findByTestId('quality-testing')).toHaveTextContent('84%')
    expect(screen.getByTestId('quality-testing')).toHaveTextContent('10 total · 9 passed · 1 failed')
    expect(screen.getByTestId('quality-production')).toHaveTextContent(/unavailable/i)
    expect(screen.getByTestId('quality-production')).not.toHaveTextContent('%')
  })
})
