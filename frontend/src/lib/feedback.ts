/** Helpers for the owner feedback form. The backend repeats every check; this only gives fast, friendly messages. */

export type FeedbackType = 'confirmed_discrepancy' | 'false_positive' | 'missed_issue'

export const FEEDBACK_TYPES: { value: FeedbackType; label: string; help: string }[] = [
  { value: 'confirmed_discrepancy', label: 'The rule was right', help: 'BillGuard flagged a real problem.' },
  { value: 'false_positive', label: 'The rule was wrong (false alarm)', help: 'BillGuard flagged something that is actually fine.' },
  { value: 'missed_issue', label: 'BillGuard missed a problem', help: 'There is an issue BillGuard did not flag.' },
]

/** Every rule code the engine can produce. Keep in sync with SEVERITY in agents/prebill/rules_engine.py. */
export const ALL_RULE_CODES = [
  'duplicate_invoice', 'missing_acceptance', 'missing_shipment', 'quantity_overbilled', 'quantity_exceeds_shipment',
  'price_mismatch', 'freight_when_included', 'wrong_payment_terms', 'wrong_due_date', 'tax_mismatch',
  'line_amount_mismatch', 'total_mismatch', 'unmatched_line',
] as const

export const MAX_NOTE_LENGTH = 500

export interface FeedbackForm { type: FeedbackType | ''; rule: string; note: string }

/** Rules the owner may pick: flagged rules for "right/wrong", the not-yet-flagged rules for "missed". */
export function ruleChoices(type: FeedbackType | '', flagged: string[]): string[] {
  if (type === 'missed_issue') return ALL_RULE_CODES.filter((c) => !flagged.includes(c))
  if (type === 'confirmed_discrepancy' || type === 'false_positive') return [...new Set(flagged)]
  return []
}

/** Returns a message per field that is not valid yet (empty object = ready to send). */
export function validateFeedback(form: FeedbackForm, flagged: string[]): Partial<Record<keyof FeedbackForm, string>> {
  const errors: Partial<Record<keyof FeedbackForm, string>> = {}
  if (!form.type) errors.type = 'Choose what kind of feedback this is.'
  if (!form.rule) errors.rule = 'Choose the rule this feedback is about.'
  else if (form.type && !ruleChoices(form.type, flagged).includes(form.rule)) errors.rule = 'That rule does not fit this kind of feedback.'
  if (form.note.length > MAX_NOTE_LENGTH) errors.note = `Keep the note under ${MAX_NOTE_LENGTH} characters.`
  return errors
}

/** Turn an API status code into a message a non-technical owner can act on. */
export function friendlyFeedbackError(status: number, fallback: string): string {
  if (status === 409) return 'You already gave this feedback for this validation.'
  if (status === 403) return 'Only the signed-in owner can give feedback.'
  if (status === 404) return 'This invoice or validation was not found. Refresh the page and try again.'
  if (status === 503) return 'The database is busy. Please try again in a moment.'
  if (status === 0) return 'Cannot reach the BillGuard API. Check that the backend is running.'
  return fallback
}
