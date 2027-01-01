import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Mail, Send } from 'lucide-react'
import { useQuery } from '../api/hooks'
import { post } from '../api/client'
import type { ApprovalHistoryItem, ApprovalsPending, Draft } from '../api/types'
import { Badge, Button, Card, ConfirmDialog, DataTable, EmptyState, ErrorBanner, PageHeader, StatusBadge, Tabs, type Column } from '../components/ui'
import { InvoiceDecisionActions } from '../components/DecisionActions'
import { useAuth } from '../auth/AuthContext'
import { fmtDateTime, humanize, inr } from '../lib/format'

type DraftAction = { draft: Draft; kind: 'approve' | 'reject' | 'send' }

export function Approvals() {
  const { demo } = useAuth()
  const pending = useQuery<ApprovalsPending>('/approvals/pending')
  const hist = useQuery<{ items: ApprovalHistoryItem[] }>('/approvals/history')
  const [tab, setTab] = useState('invoices')
  const [msg, setMsg] = useState<string | null>(null)
  const [act, setAct] = useState<DraftAction | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const done = (m: string) => { setMsg(m); pending.refetch(); hist.refetch() }

  async function confirm(note: string) {
    if (!act) return
    setBusy(true); setErr(null)
    const path = act.kind === 'send' ? 'simulate-send' : act.kind
    try {
      await post(`/drafts/${act.draft.draft_id}/${path}`, act.kind === 'send' ? {} : { note })
      done(act.kind === 'approve' ? 'Draft approved. It has not been sent.' : act.kind === 'reject' ? 'Draft rejected.' : `Simulated send to ${act.draft.to_email}.`)
      setAct(null)
    } catch (e) { setErr((e as Error).message) } finally { setBusy(false) }
  }

  const invoices = pending.data?.invoices ?? []
  const drafts = pending.data?.drafts ?? []
  const invCols: Column<(typeof invoices)[number]>[] = [
    { key: 'i', header: 'Invoice', render: (r) => <Link className="font-medium text-brand-700 hover:underline" to={`/prebill/${r.invoice_id}`}>{r.invoice_number}</Link> },
    { key: 'c', header: 'Customer', render: (r) => r.customer_name },
    { key: 'a', header: 'Amount', align: 'right', render: (r) => inr(r.amount) },
    { key: 's', header: 'Pre-bill result', render: (r) => <StatusBadge value={r.status} /> },
    { key: 'x', header: 'Decision', align: 'right', render: (r) => <InvoiceDecisionActions size="sm" invoiceId={r.invoice_id} canApprove={r.status === 'passed' || r.status === 'flagged'} approveHint="Held and needs-review invoices must be resolved first" onDone={done} /> },
  ]
  const histCols: Column<ApprovalHistoryItem>[] = [
    { key: 't', header: 'When', render: (r) => fmtDateTime(r.timestamp) },
    { key: 'k', header: 'Decision', render: (r) => <Badge tone={r.type.includes('reject') ? 'red' : r.type === 'draft_sent' ? 'blue' : 'green'}>{humanize(r.type)}</Badge> },
    { key: 'e', header: 'Reference', render: (r) => r.entity_id },
    { key: 'b', header: 'Decided by', render: (r) => r.decided_by },
    { key: 'n', header: 'Note', render: (r) => r.note || '—' },
  ]
  const dlgTitle = act ? { approve: 'Approve this message draft?', reject: 'Reject this message draft?', send: 'Simulate sending this message?' }[act.kind] : ''
  return (
    <>
      <PageHeader title="Approval Center" subtitle="Only you can release invoices or approve messages. Agents may only prepare items for review." />
      {demo && <div className="mb-3 rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">Demo data — approval actions are disabled.</div>}
      {msg && <div role="status" className="mb-3 rounded-lg border border-teal-200 bg-teal-50 p-3 text-sm text-teal-900">{msg}</div>}
      {pending.error ? <ErrorBanner error={pending.error} onRetry={pending.refetch} /> : (
        <>
          <Tabs value={tab} onChange={setTab} tabs={[{ id: 'invoices', label: 'Invoices awaiting release', count: invoices.length }, { id: 'drafts', label: 'Message drafts', count: drafts.length }, { id: 'history', label: 'History', count: null }]} />
          {tab === 'invoices' && <Card pad={false}><DataTable columns={invCols} rows={pending.loading && !pending.data ? null : invoices} loading={pending.loading} rowKey={(r) => r.invoice_id} empty={{ title: 'Nothing awaiting release', hint: 'Invoices appear here after Pre-Bill validation.' }} /></Card>}
          {tab === 'drafts' && (drafts.length === 0 ? <EmptyState title="No message drafts waiting" hint="Run the daily sweep from Collections to prepare reminders." /> : (
            <div className="grid gap-4 xl:grid-cols-2">
              {drafts.map((d) => (
                <Card key={d.draft_id}>
                  <div className="mb-2 flex items-start justify-between gap-2">
                    <div><div className="font-semibold">{d.subject}</div><div className="text-xs text-ink-mute"><Mail className="mr-1 inline h-3 w-3" aria-hidden />{d.customer_name} · to {d.to_email} (test inbox)</div></div>
                    <StatusBadge value={d.status} />
                  </div>
                  <pre className="max-h-56 overflow-auto whitespace-pre-wrap rounded-lg bg-surface-alt p-3 font-sans text-sm">{d.body}</pre>
                  {d.review_reason && <p className="mt-2 text-xs text-ink-soft">Why: {d.review_reason}</p>}
                  <div className="mt-3 flex flex-wrap gap-2">
                    <Button size="sm" variant="success" disabled={demo || d.status !== 'pending'} onClick={() => { setErr(null); setAct({ draft: d, kind: 'approve' }) }}>Approve</Button>
                    <Button size="sm" variant="danger" disabled={demo || d.status !== 'pending'} onClick={() => { setErr(null); setAct({ draft: d, kind: 'reject' }) }}>Reject</Button>
                    <Button size="sm" disabled={demo || d.status !== 'approved'} title={d.status !== 'approved' ? 'Approve the draft first' : undefined} onClick={() => { setErr(null); setAct({ draft: d, kind: 'send' }) }}><Send className="h-4 w-4" aria-hidden />Simulate send</Button>
                  </div>
                </Card>))}
            </div>))}
          {tab === 'history' && <Card pad={false}>{hist.error ? <div className="p-4"><ErrorBanner error={hist.error} onRetry={hist.refetch} /></div> : <DataTable columns={histCols} rows={hist.data?.items ?? null} loading={hist.loading} rowKey={(r) => r.reference + r.timestamp} empty={{ title: 'No decisions yet' }} />}</Card>}
        </>)}
      <ConfirmDialog open={act !== null} busy={busy} error={err} withNote={act?.kind !== 'send'} title={dlgTitle}
        variant={act?.kind === 'reject' ? 'danger' : 'primary'} confirmLabel={act?.kind === 'send' ? 'Simulate send' : act?.kind === 'reject' ? 'Reject' : 'Approve'}
        description={act?.kind === 'send' ? 'This is a simulation: the message is recorded as sent to the team test inbox only. No real customer is contacted.' : 'Your decision is written to the audit log under your name. Approving does not send the message.'}
        onConfirm={confirm} onCancel={() => setAct(null)} />
    </>
  )
}
