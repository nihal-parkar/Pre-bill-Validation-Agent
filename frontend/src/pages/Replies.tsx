import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '../api/hooks'
import { post } from '../api/client'
import type { ProcessReplyResult, Reply } from '../api/types'
import { Badge, Button, Card, EmptyState, ErrorBanner, PageHeader } from '../components/ui'
import type { Tone } from '../lib/status'
import { useAuth } from '../auth/AuthContext'
import { fmtDate, humanize } from '../lib/format'

const CAT: Record<string, Tone> = { promise_to_pay: 'blue', dispute: 'red', already_paid: 'teal', query: 'violet', other: 'gray' }
const ACTION: Record<string, string> = {
  track_promise_and_wait: 'Track the promise and wait', send_to_prebill_recheck: 'Send back to Pre-Bill for recheck',
  mark_payment_verified: 'Payment verified — close follow-up', owner_review_payment_not_found: 'Owner review: payment not found in records',
  draft_reply_for_owner_approval: 'Draft a reply for owner approval', owner_review: 'Owner review',
}

export function Replies() {
  const { demo } = useAuth()
  const [cat, setCat] = useState('')
  const { data, loading, error, refetch } = useQuery<{ items: Reply[]; count: number }>('/replies', { category: cat })
  const [results, setResults] = useState<Record<string, ProcessReplyResult>>({})
  const [busy, setBusy] = useState<string | null>(null)
  const [err, setErr] = useState<string | null>(null)
  async function process(id: string) {
    setBusy(id); setErr(null)
    try { const r = await post<ProcessReplyResult>(`/replies/${id}/process`, {}); setResults((x) => ({ ...x, [id]: r })); refetch() }
    catch (e) { setErr((e as Error).message) } finally { setBusy(null) }
  }
  return (
    <>
      <PageHeader title="Customer Replies" subtitle="Simulated incoming replies, classified by the rules classifier. 'Already paid' claims are verified against payment records, not taken from the text." actions={
        <select aria-label="Filter by category" className="field" value={cat} onChange={(e) => setCat(e.target.value)}>
          <option value="">All categories</option>{Object.keys(CAT).map((c) => <option key={c} value={c}>{humanize(c)}</option>)}
        </select>} />
      {err && <div className="mb-3"><ErrorBanner error={err} title="Could not process the reply" /></div>}
      {error ? <ErrorBanner error={error} onRetry={refetch} /> : loading && !data ? <div className="h-40 animate-pulse rounded-xl bg-slate-100" /> :
        !data || data.items.length === 0 ? <EmptyState title="No customer replies" hint="Replies appear here when customers respond to reminders." /> : (
          <div className="grid gap-4 xl:grid-cols-2">
            {data.items.map((r) => {
              const res = results[r.reply_id]
              return (
                <Card key={r.reply_id}>
                  <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                    <div><Link to={`/collections/${r.customer_id}`} className="font-semibold text-brand-700 hover:underline">{r.customer_name}</Link><div className="text-xs text-ink-mute">{r.invoice_id} · {fmtDate(r.received_date)}</div></div>
                    <div className="flex gap-1.5"><Badge tone={CAT[r.category]}>{humanize(r.category)}</Badge>{r.processed && <Badge tone="teal">Processed</Badge>}{r.needs_human_review && <Badge tone="amber">Needs review</Badge>}</div>
                  </div>
                  <blockquote className="rounded-lg bg-surface-alt p-3 text-sm text-ink">“{r.body}”</blockquote>
                  <dl className="mt-3 grid grid-cols-[130px_1fr] gap-y-1.5 text-sm">
                    <dt className="text-ink-soft">Payment promise</dt><dd>{r.promised_date ? fmtDate(r.promised_date) : '—'}</dd>
                    <dt className="text-ink-soft">Dispute</dt><dd>{r.dispute_reason ?? '—'}</dd>
                    <dt className="text-ink-soft">Verification</dt><dd>{r.payment_verified === null ? '—' : r.payment_verified ? 'Verified in records' : 'Not found in records'}{r.verification_note ? ` — ${r.verification_note}` : ''}</dd>
                    <dt className="text-ink-soft">Next action</dt><dd className="font-medium">{ACTION[r.recommended_action] ?? humanize(r.recommended_action)}</dd>
                  </dl>
                  {res && <ul className="mt-3 list-disc rounded-lg bg-teal-50 p-3 pl-6 text-sm text-teal-900">{(res.state_changes.length ? res.state_changes : ['Already processed — no changes']).map((c) => <li key={c}>{c}</li>)}{res.draft_id && <li>Draft saved for owner approval (<Link className="underline" to="/approvals">Approval Center</Link>)</li>}</ul>}
                  <div className="mt-3"><Button variant="primary" size="sm" disabled={demo || r.processed} loading={busy === r.reply_id} title={demo ? 'Disabled in demo mode' : undefined} onClick={() => process(r.reply_id)}>{r.processed ? 'Processed' : 'Process reply'}</Button></div>
                </Card>)
            })}
          </div>)}
    </>
  )
}
