import { Link, useParams } from 'react-router-dom'
import { ArrowLeft } from 'lucide-react'
import { useQuery } from '../api/hooks'
import type { CustomerAccount } from '../api/types'
import { Badge, Card, DataTable, EmptyState, ErrorBanner, KeyValue, KpiCard, PageHeader, RiskBadge, StatusBadge, type Column } from '../components/ui'
import { ACTION_LABEL } from './Collections'
import { fmtDate, humanize, inr, num } from '../lib/format'

export function CustomerAccountPage() {
  const { customerId = '' } = useParams()
  const { data, loading, error, refetch } = useQuery<CustomerAccount>(`/collections/customers/${customerId}`)
  if (error) return <><BackLink /><ErrorBanner error={error} onRetry={refetch} /></>
  if (loading || !data) return <><BackLink /><div className="h-40 animate-pulse rounded-xl bg-slate-100" /></>
  const a = data.account
  const invCols: Column<CustomerAccount['invoices'][number]>[] = [
    { key: 'i', header: 'Invoice', render: (r) => <Link className="font-medium text-brand-700 hover:underline" to={`/prebill/${r.invoice_id}`}>{r.invoice_id}</Link> },
    { key: 'd', header: 'Due', render: (r) => fmtDate(r.due_date) }, { key: 'o', header: 'Days overdue', align: 'right', render: (r) => num(r.days_overdue) },
    { key: 'b', header: 'Bucket', render: (r) => <Badge tone={r.days_overdue > 60 ? 'red' : r.days_overdue > 30 ? 'amber' : 'blue'}>{r.ageing_bucket}</Badge> },
    { key: 'a', header: 'Outstanding', align: 'right', render: (r) => inr(r.amount_outstanding) },
  ]
  return (
    <>
      <BackLink />
      <PageHeader title={a.customer_name} subtitle={`${a.customer_id} · ${a.region}`} actions={<RiskBadge level={a.risk_level} score={a.risk_score} />} />
      <div className="mb-5 grid grid-cols-2 gap-3 lg:grid-cols-4">
        <KpiCard label="Outstanding" value={inr(a.total_outstanding, { decimals: false })} />
        <KpiCard label="Overdue" value={inr(a.overdue_amount, { decimals: false })} accent="red" hint={`Oldest ${num(a.oldest_days_overdue)} days`} />
        <KpiCard label="DSO (days)" value={a.dso_days} />
        <KpiCard label="Priority rank" value={a.priority_rank ?? '—'} />
      </div>
      <div className="mb-5 grid gap-5 lg:grid-cols-2">
        <Card title="Next recommended action">
          <p className="text-base font-semibold">{ACTION_LABEL[a.next_action] ?? humanize(a.next_action)}</p>
          <p className="mt-1 text-sm text-ink-soft">{a.next_action_reason}</p>
          <div className="mt-3 flex gap-2">{a.dispute_open && <Badge tone="red">Dispute open</Badge>}{a.promise_date && <Badge tone="blue">Promise to pay {fmtDate(a.promise_date)}</Badge>}</div>
        </Card>
        <Card title="Collection state"><KeyValue items={[['Steps already taken', (data.state.steps_taken ?? []).join(', ') || 'None'], ['Promise date', fmtDate(data.state.promise_date)], ['Dispute open', data.state.dispute_open ? 'Yes' : 'No'], ['Last action', a.last_action ? `${humanize(a.last_action)} on ${fmtDate(a.last_action_date)}` : '—']]} /></Card>
      </div>
      <Card title="Open invoices" className="mb-5" pad={false}><DataTable columns={invCols} rows={data.invoices} rowKey={(r) => r.invoice_id} empty={{ title: 'No open invoices' }} /></Card>
      <div className="mb-5 grid gap-5 lg:grid-cols-2">
        <Card title="Previous collection activities">
          {data.history.length === 0 ? <EmptyState title="No previous activity" /> : (
            <ol className="space-y-3 border-l-2 border-line pl-4">
              {data.history.map((h) => <li key={h.history_id}><div className="text-xs text-ink-mute">{fmtDate(h.action_date)} · {h.invoice_id}</div><div className="text-sm font-medium">{humanize(h.action_type)}</div><div className="text-sm text-ink-soft">{h.note}</div></li>)}
            </ol>)}
        </Card>
        <Card title="Payment history">
          {data.payments.length === 0 ? <EmptyState title="No payments recorded" /> : (
            <ul className="divide-y divide-line text-sm">{data.payments.map((p) => <li key={p.payment_id} className="flex justify-between py-2"><span>{fmtDate(p.payment_date)} · {p.invoice_id}</span><span className="num font-medium">{inr(p.amount_paid)}</span></li>)}</ul>)}
        </Card>
      </div>
      <div className="grid gap-5 lg:grid-cols-2">
        <Card title="Customer replies">
          {data.replies.length === 0 ? <EmptyState title="No replies" /> : data.replies.map((r) => (
            <div key={r.reply_id} className="mb-3 rounded-lg bg-surface-alt p-3 text-sm"><div className="mb-1 flex items-center justify-between"><Badge tone="blue">{humanize(r.category)}</Badge><span className="text-xs text-ink-mute">{fmtDate(r.received_date)} · {r.invoice_id}</span></div>{r.body}</div>))}
        </Card>
        <Card title="Message drafts">
          {data.drafts.length === 0 ? <EmptyState title="No drafts" /> : data.drafts.map((d) => (
            <div key={d.draft_id} className="mb-3 rounded-lg border border-line p-3 text-sm"><div className="mb-1 flex items-center justify-between"><b>{d.subject}</b><StatusBadge value={d.status} /></div><div className="text-xs text-ink-mute">To {d.to_email}</div></div>))}
          <Link to="/approvals" className="text-sm text-brand-600 hover:underline">Open Approval Center</Link>
        </Card>
      </div>
    </>
  )
}
function BackLink() { return <Link to="/collections" className="mb-3 inline-flex items-center gap-1 text-sm text-brand-600 hover:underline"><ArrowLeft className="h-4 w-4" />Collections</Link> }
