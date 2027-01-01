import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { PlayCircle } from 'lucide-react'
import { useQuery } from '../api/hooks'
import { post } from '../api/client'
import type { Account, CollectionsOverview, OverdueInvoice, SweepResult } from '../api/types'
import { Badge, Button, Card, ConfirmDialog, DataTable, ErrorBanner, KpiCard, PageHeader, RiskBadge, SearchInput, Tabs, type Column } from '../components/ui'
import { useAuth } from '../auth/AuthContext'
import { fmtDate, humanize, inr, inrCompact, num } from '../lib/format'

const BUCKET_COLOR: Record<string, string> = { current: '#1F9D6B', '1-30': '#2F6FE4', '31-60': '#E0A21A', '61-90': '#E07B1A', '90+': '#D64545' }
export const ACTION_LABEL: Record<string, string> = { none: 'No action', reminder: 'Send reminder', firm_reminder: 'Send firm reminder', escalation: 'Escalate', call_task: 'Call task', human_review: 'Owner review' }

export function Collections() {
  const nav = useNavigate()
  const { demo } = useAuth()
  const ov = useQuery<CollectionsOverview>('/collections/overview')
  const [tab, setTab] = useState('accounts')
  const [bucket, setBucket] = useState('')
  const [q, setQ] = useState('')
  const [risk, setRisk] = useState('')
  const od = useQuery<{ items: OverdueInvoice[]; count: number }>(tab === 'overdue' ? '/collections/overdue-invoices' : null, { bucket })
  const [dlg, setDlg] = useState(false)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [result, setResult] = useState<SweepResult | null>(null)

  const accounts = useMemo(() => (ov.data?.accounts ?? []).filter((a) =>
    (!risk || a.risk_level === risk) && (!q || (a.customer_name + a.customer_id).toLowerCase().includes(q.toLowerCase()))), [ov.data, risk, q])

  async function sweep() {
    setBusy(true); setErr(null)
    try { setResult(await post<SweepResult>('/collections/sweep', {})); setDlg(false); ov.refetch() }
    catch (e) { setErr((e as Error).message) } finally { setBusy(false) }
  }

  const cols: Column<Account>[] = [
    { key: 'rank', header: '#', sortValue: (r) => r.priority_rank, render: (r) => <span className="font-semibold">{r.priority_rank}</span> },
    { key: 'cust', header: 'Customer', sortValue: (r) => r.customer_name, render: (r) => <div><div className="font-medium text-brand-700">{r.customer_name}</div><div className="text-xs text-ink-mute">{r.customer_id} · {r.region}</div></div> },
    { key: 'risk', header: 'Risk', sortValue: (r) => r.risk_score, render: (r) => <RiskBadge level={r.risk_level} score={r.risk_score} /> },
    { key: 'out', header: 'Outstanding', align: 'right', sortValue: (r) => Number(r.total_outstanding), render: (r) => inr(r.total_outstanding) },
    { key: 'over', header: 'Overdue', align: 'right', sortValue: (r) => Number(r.overdue_amount), render: (r) => inr(r.overdue_amount) },
    { key: 'days', header: 'Days overdue', align: 'right', sortValue: (r) => r.oldest_days_overdue, render: (r) => num(r.oldest_days_overdue) },
    { key: 'dso', header: 'DSO', align: 'right', sortValue: (r) => Number(r.dso_days), render: (r) => r.dso_days },
    { key: 'flags', header: 'State', render: (r) => <div className="flex gap-1">{r.dispute_open && <Badge tone="red">Dispute</Badge>}{r.promise_date && <Badge tone="blue">Promise {fmtDate(r.promise_date)}</Badge>}</div> },
    { key: 'next', header: 'Next recommended action', render: (r) => <div className="max-w-[300px]"><div className="font-medium">{ACTION_LABEL[r.next_action] ?? humanize(r.next_action)}</div><div className="text-xs text-ink-mute">{r.next_action_reason}</div></div> },
  ]
  const odCols: Column<OverdueInvoice>[] = [
    { key: 'inv', header: 'Invoice', sortValue: (r) => r.invoice_id, render: (r) => <span className="font-medium">{r.invoice_id}</span> },
    { key: 'c', header: 'Customer', sortValue: (r) => r.customer_name, render: (r) => r.customer_name },
    { key: 'due', header: 'Due date', sortValue: (r) => r.due_date, render: (r) => fmtDate(r.due_date) },
    { key: 'd', header: 'Days overdue', align: 'right', sortValue: (r) => r.days_overdue, render: (r) => num(r.days_overdue) },
    { key: 'b', header: 'Bucket', render: (r) => <Badge tone={r.days_overdue > 60 ? 'red' : r.days_overdue > 30 ? 'amber' : 'blue'}>{r.ageing_bucket}</Badge> },
    { key: 'a', header: 'Outstanding', align: 'right', sortValue: (r) => Number(r.amount_outstanding), render: (r) => inr(r.amount_outstanding) },
    { key: 'n', header: 'Next action', render: (r) => ACTION_LABEL[r.next_action] ?? humanize(r.next_action) },
  ]
  const t = ov.data?.totals
  return (
    <>
      <PageHeader title="Collections" subtitle={`Receivables position as of ${fmtDate(ov.data?.as_of_date)}. Accounts are ranked by a transparent risk score; the sweep only creates drafts for your approval.`}
        actions={<Button variant="primary" disabled={demo} title={demo ? 'Disabled in demo mode' : undefined} onClick={() => { setErr(null); setDlg(true) }}><PlayCircle className="h-4 w-4" aria-hidden />Run daily sweep</Button>} />
      {result && <div role="status" className="mb-4 rounded-lg border border-teal-200 bg-teal-50 p-3 text-sm text-teal-900">Sweep complete: <b>{result.drafts_created}</b> draft(s) created for approval, {result.skipped_already_done} skipped (already handled), {result.escalations.length} need owner review. Nothing was sent.</div>}
      {ov.error ? <ErrorBanner error={ov.error} onRetry={ov.refetch} /> : (
        <>
          <div className="mb-5 grid grid-cols-2 gap-3 lg:grid-cols-4">
            <KpiCard label="Total outstanding" value={inrCompact(t?.total_outstanding)} title={inr(t?.total_outstanding)} hint={`${num(t?.open_invoices)} open invoices`} />
            <KpiCard label="Overdue amount" value={inrCompact(t?.overdue_amount)} title={inr(t?.overdue_amount)} accent="red" hint={`${num(t?.overdue_invoices)} overdue invoices`} />
            <KpiCard label="DSO (days)" value={t?.dso_days ?? '—'} hint="Outstanding ÷ 365-day credit sales × 365" />
            <KpiCard label="High-risk accounts" value={num((ov.data?.accounts ?? []).filter((a) => a.risk_level === 'high').length)} accent="red" />
          </div>
          <Card title="Ageing buckets" subtitle="Outstanding amount by days past due" className="mb-5">
            <div className="h-56" role="img" aria-label="Ageing buckets bar chart">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={(ov.data?.ageing ?? []).map((b) => ({ ...b, value: Number(b.amount) }))} margin={{ left: 8, right: 8 }}>
                  <CartesianGrid vertical={false} stroke="#E5EAF2" />
                  <XAxis dataKey="bucket" tickLine={false} />
                  <YAxis tickFormatter={(v: number) => inrCompact(v)} width={70} tickLine={false} axisLine={false} />
                  <Tooltip formatter={(_v: number, _n, p) => [`${inr(String(p.payload.amount))} · ${p.payload.invoices} invoices`, 'Outstanding']} />
                  <Bar dataKey="value" radius={[4, 4, 0, 0]}>{(ov.data?.ageing ?? []).map((b) => <Cell key={b.bucket} fill={BUCKET_COLOR[b.bucket] ?? '#2F6FE4'} />)}</Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
          </Card>
          <Tabs value={tab} onChange={setTab} tabs={[{ id: 'accounts', label: 'Priority accounts', count: ov.data?.accounts.length ?? null }, { id: 'overdue', label: 'Overdue invoices', count: t?.overdue_invoices ?? null }]} />
          {tab === 'accounts' ? (
            <Card pad={false}>
              <div className="flex flex-wrap items-center gap-3 border-b border-line p-3">
                <SearchInput className="w-full sm:w-72" value={q} onChange={setQ} placeholder="Search customer" />
                <select aria-label="Filter by risk" className="field" value={risk} onChange={(e) => setRisk(e.target.value)}>
                  <option value="">All risk levels</option><option value="high">High</option><option value="medium">Medium</option><option value="low">Low</option>
                </select>
              </div>
              <DataTable columns={cols} rows={ov.loading && !ov.data ? null : accounts} loading={ov.loading} rowKey={(r) => r.customer_id}
                onRowClick={(r) => nav(`/collections/${r.customer_id}`)} caption="Priority accounts" empty={{ title: 'No accounts match', hint: 'Clear the search or risk filter.' }} />
            </Card>
          ) : (
            <Card pad={false}>
              <div className="flex items-center gap-3 border-b border-line p-3">
                <select aria-label="Filter by bucket" className="field" value={bucket} onChange={(e) => setBucket(e.target.value)}>
                  <option value="">All overdue buckets</option>{['1-30', '31-60', '61-90', '90+'].map((b) => <option key={b}>{b}</option>)}
                </select>
              </div>
              {od.error ? <div className="p-4"><ErrorBanner error={od.error} onRetry={od.refetch} /></div> :
                <DataTable columns={odCols} rows={od.data?.items ?? null} loading={od.loading} rowKey={(r) => r.invoice_id} onRowClick={(r) => nav(`/collections/${r.customer_id}`)} empty={{ title: 'No overdue invoices' }} />}
            </Card>
          )}
        </>
      )}
      <ConfirmDialog open={dlg} busy={busy} error={err} title="Run the daily collections sweep?" variant="primary" confirmLabel="Run sweep"
        description="The sweep finds overdue invoices, creates reminder drafts for accounts that need one and skips steps already completed. Drafts wait in the Approval Center. Nothing is sent automatically."
        onConfirm={sweep} onCancel={() => setDlg(false)} />
    </>
  )
}
