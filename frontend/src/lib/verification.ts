/** Helpers for the owner verification form (docs/continuous_learning.md). The backend repeats every check. */
import { ALL_RULE_CODES } from './feedback'

export type OwnerDecision = 'agrees' | 'disagrees'
export type FinalOutcome = 'valid' | 'discrepancy'

export const MIN_EXPLANATION = 10
export const MAX_EXPLANATION = 500

export interface VerificationForm {
  decision: OwnerDecision | ''
  outcome: FinalOutcome | ''
  codes: string[]
  explanation: string
}

export const EMPTY_VERIFICATION: VerificationForm = { decision: '', outcome: '', codes: [], explanation: '' }

/** What the owner confirms when they agree: the system's own result. */
export function agreedOutcome(flagged: string[]): { outcome: FinalOutcome; codes: string[] } {
  return flagged.length > 0 ? { outcome: 'discrepancy', codes: [...new Set(flagged)] } : { outcome: 'valid', codes: [] }
}

/** One message per field that is not valid yet (empty object = ready to send). */
export function validateVerification(form: VerificationForm): Partial<Record<keyof VerificationForm, string>> {
  const errors: Partial<Record<keyof VerificationForm, string>> = {}
  if (!form.decision) { errors.decision = 'Say whether BillGuard was right.'; return errors }
  if (form.decision === 'agrees') return errors
  if (!form.outcome) errors.outcome = 'Choose the correct outcome.'
  if (form.outcome === 'discrepancy' && form.codes.length === 0) errors.codes = 'Pick at least one issue that is really present.'
  if (form.outcome === 'valid' && form.codes.length > 0) errors.codes = 'A valid invoice has no issues. Clear the selected issues.'
  if (form.codes.some((c) => !(ALL_RULE_CODES as readonly string[]).includes(c))) errors.codes = 'Unknown issue selected.'
  const text = form.explanation.trim()
  if (text.length < MIN_EXPLANATION) errors.explanation = `Explain what BillGuard got wrong (at least ${MIN_EXPLANATION} characters).`
  else if (text.length > MAX_EXPLANATION) errors.explanation = `Keep the explanation under ${MAX_EXPLANATION} characters.`
  return errors
}

/** The JSON body for POST /api/v1/learning/invoice-feedback. */
export function verificationBody(invoiceId: string, form: VerificationForm, flagged: string[]) {
  if (form.decision === 'agrees') {
    const { outcome, codes } = agreedOutcome(flagged)
    return { invoice_id: invoiceId, owner_decision: 'agrees', final_outcome: outcome, corrected_codes: codes }
  }
  return {
    invoice_id: invoiceId, owner_decision: 'disagrees', final_outcome: form.outcome,
    corrected_codes: form.outcome === 'valid' ? [] : form.codes, explanation: form.explanation.trim(),
  }
}

export function friendlyVerificationError(status: number, fallback: string): string {
  if (status === 409) return 'This result was already verified. Each result can be verified once.'
  if (status === 403) return 'Only the signed-in owner can verify results.'
  if (status === 404) return 'There is no saved result to verify yet. Run the validation first.'
  if (status === 422) return fallback || 'Please check the form and try again.'
  if (status === 503) return 'The database is busy. Please try again in a moment.'
  if (status === 0) return 'Cannot reach the BillGuard API. Check that the backend is running.'
  return fallback
}
