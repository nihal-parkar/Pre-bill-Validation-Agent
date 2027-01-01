import { useState } from 'react'
import { MessageSquarePlus, CheckCircle2 } from 'lucide-react'
import { Button } from './ui/Button'
import { Card } from './ui/Card'
import { ErrorBanner } from './ui/ErrorBanner'
import { post, ApiError } from '../api/client'
import { useAuth } from '../auth/AuthContext'
import { humanize } from '../lib/format'
import {
  FEEDBACK_TYPES, MAX_NOTE_LENGTH, friendlyFeedbackError, ruleChoices, validateFeedback,
  type FeedbackForm, type FeedbackType,
} from '../lib/feedback'

const EMPTY: FeedbackForm = { type: '', rule: '', note: '' }
const FIELD = 'mt-1 block w-full rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-600'

/**
 * Lets the signed-in owner tell BillGuard whether a validation result was right.
 * Feedback never changes the validation or releases anything; it is saved for review (docs/feedback_learning.md).
 */
export function FeedbackPanel({ invoiceId, flaggedCodes }: { invoiceId: string; flaggedCodes: string[] }) {
  const { demo } = useAuth()
  const [form, setForm] = useState<FeedbackForm>(EMPTY)
  const [touched, setTouched] = useState(false) // show validation messages only after the first submit attempt
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [done, setDone] = useState<string | null>(null)

  const errors = validateFeedback(form, flaggedCodes)
  const choices = ruleChoices(form.type, flaggedCodes)

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setTouched(true); setDone(null); setError(null)
    if (Object.keys(errors).length > 0) return // stop here; the messages below explain what is missing
    setBusy(true)
    try {
      await post('/feedback', { invoice_id: invoiceId, feedback_type: form.type, rule_code: form.rule, note: form.note.trim() || null })
      setDone('Thank you. Your feedback was saved and added to the audit log.')
      setForm(EMPTY); setTouched(false)
    } catch (err) {
      const apiErr = err as ApiError
      setError(friendlyFeedbackError(apiErr.status ?? 0, apiErr.message))
    } finally { setBusy(false) }
  }

  return (
    <Card title="Was this result correct?" subtitle="Your feedback helps BillGuard get better. It never changes this result or releases the invoice.">
      <form onSubmit={submit} noValidate className="space-y-4" aria-label="Validation feedback">
        <div>
          <label htmlFor="fb-type" className="text-sm font-medium">Kind of feedback <span aria-hidden className="text-red-600">*</span><span className="sr-only">(required)</span></label>
          <select id="fb-type" className={FIELD} value={form.type} disabled={demo || busy}
            aria-invalid={touched && !!errors.type} onChange={(e) => setForm({ ...form, type: e.target.value as FeedbackType | '', rule: '' })}>
            <option value="">Select…</option>
            {FEEDBACK_TYPES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
          </select>
          {form.type && <p className="mt-1 text-xs text-ink-soft">{FEEDBACK_TYPES.find((t) => t.value === form.type)?.help}</p>}
          {touched && errors.type && <p role="alert" className="mt-1 text-xs text-red-700">{errors.type}</p>}
        </div>

        <div>
          <label htmlFor="fb-rule" className="text-sm font-medium">Rule <span aria-hidden className="text-red-600">*</span><span className="sr-only">(required)</span></label>
          <select id="fb-rule" className={FIELD} value={form.rule} disabled={demo || busy || !form.type}
            aria-invalid={touched && !!errors.rule} onChange={(e) => setForm({ ...form, rule: e.target.value })}>
            <option value="">{form.type ? 'Select…' : 'Choose the kind of feedback first'}</option>
            {choices.map((c) => <option key={c} value={c}>{humanize(c)}</option>)}
          </select>
          {touched && errors.rule && <p role="alert" className="mt-1 text-xs text-red-700">{errors.rule}</p>}
        </div>

        <div>
          <label htmlFor="fb-note" className="text-sm font-medium">Note <span className="font-normal text-ink-soft">(optional)</span></label>
          <textarea id="fb-note" rows={3} className={FIELD} maxLength={MAX_NOTE_LENGTH + 50} value={form.note} disabled={demo || busy}
            placeholder="Example: The customer agreed a new price in writing." aria-describedby="fb-note-help"
            onChange={(e) => setForm({ ...form, note: e.target.value })} />
          <p id="fb-note-help" className="mt-1 text-xs text-ink-soft">Do not enter customer names or personal data. {form.note.length}/{MAX_NOTE_LENGTH}</p>
          {touched && errors.note && <p role="alert" className="mt-1 text-xs text-red-700">{errors.note}</p>}
        </div>

        {error && <ErrorBanner error={error} title="Feedback was not saved" />}
        {done && <div role="status" className="flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800"><CheckCircle2 className="h-4 w-4" aria-hidden />{done}</div>}

        <Button type="submit" variant="primary" loading={busy} disabled={demo} title={demo ? 'Disabled in demo mode' : undefined}>
          <MessageSquarePlus className="h-4 w-4" aria-hidden />Send feedback
        </Button>
      </form>
    </Card>
  )
}
