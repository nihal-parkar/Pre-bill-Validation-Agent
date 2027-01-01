import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { AuthProvider } from '../auth/AuthContext'
import { setToken, setDemoMode } from '../api/client'
import { FeedbackPanel } from '../components/FeedbackPanel'
import { ruleChoices, validateFeedback, friendlyFeedbackError } from '../lib/feedback'

const sent: { url: string; body: unknown }[] = []
function mockFetch(status: number, payload: unknown) {
  globalThis.fetch = vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
    sent.push({ url: String(url), body: init?.body ? JSON.parse(String(init.body)) : null })
    return new Response(JSON.stringify(payload), { status })
  }) as unknown as typeof fetch
}
const show = () => render(<MemoryRouter><AuthProvider><FeedbackPanel invoiceId="INV-0001" flaggedCodes={['price_mismatch']} /></AuthProvider></MemoryRouter>)
const fill = () => {
  fireEvent.change(screen.getByLabelText(/kind of feedback/i), { target: { value: 'false_positive' } })
  fireEvent.change(screen.getByLabelText(/^rule/i), { target: { value: 'price_mismatch' } })
}

beforeEach(() => { sent.length = 0; setDemoMode(false); setToken('test-token') })
afterEach(() => { setToken(null) })

describe('feedback helpers', () => {
  it('offers flagged rules for right/wrong and the other rules for "missed"', () => {
    expect(ruleChoices('false_positive', ['price_mismatch'])).toEqual(['price_mismatch'])
    expect(ruleChoices('missed_issue', ['price_mismatch'])).not.toContain('price_mismatch')
    expect(ruleChoices('', ['price_mismatch'])).toEqual([])
  })
  it('reports every missing or invalid field', () => {
    expect(Object.keys(validateFeedback({ type: '', rule: '', note: '' }, ['price_mismatch']))).toEqual(['type', 'rule'])
    expect(validateFeedback({ type: 'false_positive', rule: 'tax_mismatch', note: '' }, ['price_mismatch']).rule).toMatch(/does not fit/)
    expect(validateFeedback({ type: 'false_positive', rule: 'price_mismatch', note: 'x'.repeat(501) }, ['price_mismatch']).note).toMatch(/500/)
    expect(validateFeedback({ type: 'false_positive', rule: 'price_mismatch', note: '' }, ['price_mismatch'])).toEqual({})
  })
  it('turns status codes into plain messages', () => {
    expect(friendlyFeedbackError(409, 'x')).toMatch(/already gave/)
    expect(friendlyFeedbackError(403, 'x')).toMatch(/owner/)
    expect(friendlyFeedbackError(500, 'Something odd')).toBe('Something odd')
  })
})

describe('FeedbackPanel', () => {
  it('marks required fields and explains the optional note', () => {
    show()
    expect(screen.getAllByText('(required)').length).toBe(2)
    expect(screen.getByText(/optional/i)).toBeInTheDocument()
    expect(screen.getByText(/do not enter customer names/i)).toBeInTheDocument()
  })
  it('shows validation messages and sends nothing when the form is incomplete', () => {
    mockFetch(201, {})
    show()
    fireEvent.click(screen.getByRole('button', { name: /send feedback/i }))
    expect(screen.getByText(/choose what kind of feedback/i)).toBeInTheDocument()
    expect(sent).toHaveLength(0)
  })
  it('posts the feedback and shows a success message', async () => {
    mockFetch(201, { feedback_id: 'f1' })
    show(); fill()
    fireEvent.change(screen.getByLabelText(/note/i), { target: { value: '  Agreed new price  ' } })
    fireEvent.click(screen.getByRole('button', { name: /send feedback/i }))
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent(/saved/i))
    expect(sent[0].url).toContain('/api/v1/feedback')
    expect(sent[0].body).toEqual({ invoice_id: 'INV-0001', feedback_type: 'false_positive', rule_code: 'price_mismatch', note: 'Agreed new price' })
  })
  it('shows a friendly message for a duplicate (409) and keeps the form usable', async () => {
    mockFetch(409, { detail: 'dup' })
    show(); fill()
    fireEvent.click(screen.getByRole('button', { name: /send feedback/i }))
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(/already gave this feedback/i))
    expect(screen.getByRole('button', { name: /send feedback/i })).not.toBeDisabled()
  })
  it('does not echo raw server errors for a forbidden request', async () => {
    mockFetch(403, { detail: 'internal detail' })
    show(); fill()
    fireEvent.click(screen.getByRole('button', { name: /send feedback/i }))
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(/only the signed-in owner/i))
    expect(screen.queryByText(/internal detail/)).toBeNull()
  })
})
