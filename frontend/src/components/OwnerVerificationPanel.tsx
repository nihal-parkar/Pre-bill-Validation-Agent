import { useState } from 'react'
import { ShieldCheck, CheckCircle2 } from 'lucide-react'
import { Button } from './ui/Button'
import { Card } from './ui/Card'
import { ErrorBanner } from './ui/ErrorBanner'
import { post, ApiError } from '../api/client'
import { useAuth } from '../auth/AuthContext'
import { humanize } from '../lib/format'
import { ALL_RULE_CODES } from '../lib/feedback'
import {
  EMPTY_VERIFICATION, MAX_EXPLANATION, friendlyVerificationError, validateVerification, verificationBody,
  type FinalOutcome, type OwnerDecision, type VerificationForm,
} from '../lib/verification'

const FIELD = 'mt-1 block w-full rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-600'

/**
 * The only way a result becomes a trusted learning example: the signed-in owner confirms or corrects it.
 * It never approves or releases the invoice and never changes the validation result (docs/continuous_learning.md).
 */
export function OwnerVerificationPanel({ invoiceId, flaggedCodes }: { invoiceId: string; flaggedCodes: string[] }) {
  const { demo } = useAuth()
  const [form, setForm] = useState<VerificationForm>(EMPTY_VERIFICATION)
  const [touched, setTouched] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [done, setDone] = useState(false)
  const errors = validateVerification(form)

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setTouched(true); setError(null)
    if (Object.keys(errors).length > 0) return
    setBusy(true)
    try {
      await post('/learning/invoice-feedback', verificationBody(invoiceId, form, flaggedCodes))
      setDone(true)
    } catch (err) {
      const apiErr = err as ApiError
      setError(friendlyVerificationError(apiErr.status ?? 0, apiErr.message))
    } finally { setBusy(false) }
  }

  if (done) {
    return (
      <Card title="Result verified">
        <div role="status" className="flex items-center gap-2 text-sm text-emerald-800"><CheckCircle2 className="h-4 w-4" aria-hidden />
          Thank you. Your answer was saved as a verified example and added to the audit log. The invoice was not approved or released.</div>
      </Card>
    )
  }

  const toggle = (code: string) => setForm({ ...form, codes: form.codes.includes(code) ? form.codes.filter((c) => c !== code) : [...form.codes, code] })

  return (
    <Card title="Verify this result" subtitle="Only your confirmed answers are used to improve BillGuard. This does not approve or release the invoice.">
      <form onSubmit={submit} noValidate className="space-y-4" aria-label="Owner verification">
        <fieldset disabled={demo || busy}>
          <legend className="text-sm font-medium">Was BillGuard right? <span aria-hidden className="text-red-600">*</span><span className="sr-only">(required)</span></legend>
          {([['agrees', 'Yes, the result is correct'], ['disagrees', 'No, it needs correcting']] as [OwnerDecision, string][]).map(([value, label]) => (
            <label key={value} className="mt-2 flex items-center gap-2 text-sm">
              <input type="radio" name="owner-decision" value={value} checked={form.decision === value}
                onChange={() => setForm({ ...EMPTY_VERIFICATION, decision: value })} />{label}
            </label>
          ))}
          {touched && errors.decision && <p role="alert" className="mt-1 text-xs text-red-700">{errors.decision}</p>}
        </fieldset>

        {form.decision === 'disagrees' && (
          <>
            <div>
              <label htmlFor="ov-outcome" className="text-sm font-medium">Correct outcome <span className="sr-only">(required)</span></label>
              <select id="ov-outcome" className={FIELD} value={form.outcome} disabled={demo || busy}
                onChange={(e) => setForm({ ...form, outcome: e.target.value as FinalOutcome | '', codes: e.target.value === 'valid' ? [] : form.codes })}>
                <option value="">Select…</option>
                <option value="valid">The invoice is valid (no issues)</option>
                <option value="discrepancy">The invoice has issues</option>
              </select>
              {touched && errors.outcome && <p role="alert" className="mt-1 text-xs text-red-700">{errors.outcome}</p>}
            </div>
            {form.outcome === 'discrepancy' && (
              <fieldset disabled={demo || busy}>
                <legend className="text-sm font-medium">Issues that are really present</legend>
                <div className="mt-1 grid grid-cols-1 gap-1 sm:grid-cols-2">
                  {ALL_RULE_CODES.map((code) => (
                    <label key={code} className="flex items-center gap-2 text-sm">
                      <input type="checkbox" checked={form.codes.includes(code)} onChange={() => toggle(code)} />{humanize(code)}
                    </label>
                  ))}
                </div>
                {touched && errors.codes && <p role="alert" className="mt-1 text-xs text-red-700">{errors.codes}</p>}
              </fieldset>
            )}
            <div>
              <label htmlFor="ov-explanation" className="text-sm font-medium">What did BillGuard get wrong? <span className="sr-only">(required)</span></label>
              <textarea id="ov-explanation" rows={3} className={FIELD} value={form.explanation} maxLength={MAX_EXPLANATION + 50} disabled={demo || busy}
                onChange={(e) => setForm({ ...form, explanation: e.target.value })} aria-describedby="ov-help" />
              <p id="ov-help" className="mt-1 text-xs text-ink-soft">Do not enter customer names or personal data. {form.explanation.length}/{MAX_EXPLANATION}</p>
              {touched && errors.explanation && <p role="alert" className="mt-1 text-xs text-red-700">{errors.explanation}</p>}
            </div>
          </>
        )}

        {error && <ErrorBanner error={error} title="Verification was not saved" />}
        <Button type="submit" variant="primary" loading={busy} disabled={demo} title={demo ? 'Disabled in demo mode' : undefined}>
          <ShieldCheck className="h-4 w-4" aria-hidden />Save verification
        </Button>
      </form>
    </Card>
  )
}
