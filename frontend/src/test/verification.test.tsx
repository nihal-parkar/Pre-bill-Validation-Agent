import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, waitFor, fireEvent } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { AuthProvider } from '../auth/AuthContext'
import { setToken, setDemoMode } from '../api/client'
import { OwnerVerificationPanel } from '../components/OwnerVerificationPanel'
import { EMPTY_VERIFICATION, agreedOutcome, friendlyVerificationError, validateVerification, verificationBody } from '../lib/verification'

const sent: { url: string; body: any }[] = []
function mockFetch(status: number, payload: unknown) {
  globalThis.fetch = vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
    sent.push({ url: String(url), body: init?.body ? JSON.parse(String(init.body)) : null })
    return new Response(JSON.stringify(payload), { status })
  }) as unknown as typeof fetch
}
const show = (codes: string[] = ['price_mismatch']) =>
  render(<MemoryRouter><AuthProvider><OwnerVerificationPanel invoiceId="INV-0001" flaggedCodes={codes} /></AuthProvider></MemoryRouter>)

beforeEach(() => { sent.length = 0; setDemoMode(false); setToken('test-token') })
afterEach(() => { setToken(null) })

describe('verification helpers', () => {
  it('agreeing confirms the system result, flagged or clean', () => {
    expect(agreedOutcome([])).toEqual({ outcome: 'valid', codes: [] })
    expect(agreedOutcome(['price_mismatch', 'price_mismatch'])).toEqual({ outcome: 'discrepancy', codes: ['price_mismatch'] })
  })
  it('disagreeing needs an outcome, matching issues and a real explanation', () => {
    expect(validateVerification(EMPTY_VERIFICATION).decision).toBeTruthy()
    const base = { ...EMPTY_VERIFICATION, decision: 'disagrees' as const }
    expect(Object.keys(validateVerification(base)).sort()).toEqual(['explanation', 'outcome'])
    expect(validateVerification({ ...base, outcome: 'discrepancy', explanation: 'long enough text' }).codes).toMatch(/at least one/)
    expect(validateVerification({ ...base, outcome: 'valid', codes: ['tax_mismatch'], explanation: 'long enough text' }).codes).toMatch(/no issues/)
    expect(validateVerification({ ...base, outcome: 'valid', explanation: 'short' }).explanation).toMatch(/at least 10/)
    expect(validateVerification({ ...base, outcome: 'discrepancy', codes: ['tax_mismatch'], explanation: 'long enough text' })).toEqual({})
  })
  it('builds the request body without anything the owner did not choose', () => {
    expect(verificationBody('INV-1', { ...EMPTY_VERIFICATION, decision: 'agrees' }, ['tax_mismatch'])).toEqual(
      { invoice_id: 'INV-1', owner_decision: 'agrees', final_outcome: 'discrepancy', corrected_codes: ['tax_mismatch'] })
  })
  it('explains status codes in plain words', () => {
    expect(friendlyVerificationError(409, 'x')).toMatch(/already verified/)
    expect(friendlyVerificationError(403, 'x')).toMatch(/owner/)
  })
})

describe('OwnerVerificationPanel', () => {
  it('sends nothing until a choice is made', () => {
    mockFetch(201, {})
    show()
    fireEvent.click(screen.getByRole('button', { name: /save verification/i }))
    expect(screen.getByText(/say whether billguard was right/i)).toBeInTheDocument()
    expect(sent).toHaveLength(0)
  })
  it('posts an agreement and says the invoice was not released', async () => {
    mockFetch(201, { invoice_feedback_id: 'f1' })
    show()
    fireEvent.click(screen.getByLabelText(/yes, the result is correct/i))
    fireEvent.click(screen.getByRole('button', { name: /save verification/i }))
    await waitFor(() => expect(screen.getByText(/not approved or released/i)).toBeInTheDocument())
    expect(sent[0].url).toMatch(/\/learning\/invoice-feedback$/)
    expect(sent[0].body).toEqual({ invoice_id: 'INV-0001', owner_decision: 'agrees', final_outcome: 'discrepancy', corrected_codes: ['price_mismatch'] })
  })
  it('requires an explanation when the owner disagrees', () => {
    mockFetch(201, {})
    show()
    fireEvent.click(screen.getByLabelText(/no, it needs correcting/i))
    fireEvent.change(screen.getByLabelText(/correct outcome/i), { target: { value: 'valid' } })
    fireEvent.click(screen.getByRole('button', { name: /save verification/i }))
    expect(screen.getByText(/explain what billguard got wrong/i)).toBeInTheDocument()
    expect(sent).toHaveLength(0)
  })
  it('shows a friendly message when the result was already verified', async () => {
    mockFetch(409, { error: { message: 'duplicate' } })
    show([])
    fireEvent.click(screen.getByLabelText(/yes, the result is correct/i))
    fireEvent.click(screen.getByRole('button', { name: /save verification/i }))
    await waitFor(() => expect(screen.getByText(/already verified/i)).toBeInTheDocument())
  })
})
