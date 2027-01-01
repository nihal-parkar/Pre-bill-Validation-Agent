import { Link } from 'react-router-dom'
import { Bar, BarChart, CartesianGrid, Cell, Legend, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { useQuery } from '../api/hooks'
import type { DashboardSummary } from '../api/types'
import { Card, PageHeader } from '../components/ui/Card'
import { KpiCard } from '../components/ui/KpiCard'
import { CardsSkeleton, Skeleton } from '../components/ui/Skeleton'
import { ErrorBanner } from '../components/ui/ErrorBanner'
import { EmptyState } from '../components/ui/EmptyState'
import { Badge } from '../components/ui/Badge'
import { fmtDate, fmtDateTime, humanize, inr, inrCompact, inrInText, num, pct } from '../lib/format'
import { TONE_HEX } from '../lib/status'

/** Legend text such as "PASS: 120 (29%)" so each slice can be read without relying on colour. */
export function legendLabel(name: string, items: { name: string; value: number }[]): string {
  const total = items.reduce((sum, x) => sum + x.value, 0)
  const value = items.find((x) => x.name === name)?.value ?? 0
  return `${name}: ${num(value)} (${total ? Math.round((100 * value) / total) : 0}%)`
}

const AGE_COLORS = ['#2F6FE4', '#5C8FE8', '#E0A21A', '#E07B3A', '#D64545']
const SEV_TONE = { high: 'red', medium: 'amber', low: 'blue' } as const

export function Overview() {
  const { data, loading, error, refetch } = useQuery<DashboardSummary>('/dashboard/summary')
  if (error) return <><PageHeader title="Overview" /><ErrorBanner error={error} onRetry={refetch} /></>
  if (loading || !data) return (
    <><PageHeader title="Overview" /><CardsSkeleton n={8} /><div className="mt-4 grid gap-4 lg:grid-cols-2"><Skeleton className="h-72" /><Skeleton className="h-72" /></div></>
  )
  const d = data
  const decisions = [
    { name: 'PASS', value: d.invoices.passed, color: TONE_HEX.green },
    { name: 'FLAG', value: d.invoices.flagged, color: TONE_HEX.amber },
    { name: 'HOLD', value: d.invoices.held, color: TONE_HEX.red },
    { name: 'NEEDS REVIEW', value: d.invoices.needs_review, color: TONE_HEX.violet },
    { name: 'Released', value: d.invoices.released, color: TONE_HEX.teal },
    { name: 'Not yet validated', value: d.invoices.pending, color: TONE_HEX.gray },
  ].filter((x) => x.value > 0)
  const ageing = d.ageing.map((a) => ({ bucket: a.bucket === 'current' ? 'Current' : `${a.bucket} days`, amount: Number(a.amount), raw: a.amount, invoices: a.invoices }))

  return (
    <>
      <PageHeader title="Overview" subtitle={`Receivables position and pre-bill results as of ${fmtDate(d.as_of_date)}.`} />
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-5">
        <KpiCard label="Total invoices processed" value={num(d.invoices.total)} to="/invoices" />
        <KpiCard label="Pending approvals" value={num(d.pending_approvals.invoices + d.pending_approvals.drafts)} hint={`${num(d.pending_approvals.invoices)} invoices · ${num(d.pending_approvals.drafts)} message drafts`} accent="violet" to="/approvals" />
        <KpiCard label="Passed" value={num(d.invoices.passed)} accent="green" to="/prebill?status=passed" />
        <KpiCard label="Flagged" value={num(d.invoices.flagged)} accent="amber" to="/prebill?status=flagged" />
        <KpiCard label="Held" value={num(d.invoices.held)} accent="red" to="/prebill?status=held" />
        <KpiCard label="Total outstanding" value={inrCompact(d.receivables.total_outstanding)} hint={`${inr(d.receivables.total_outstanding)} · ${num(d.receivables.open_invoices)} open invoices`} to="/collections" />
        <KpiCard label="Overdue amount" value={inrCompact(d.receivables.overdue_amount)} hint={`${inr(d.receivables.overdue_amount)} · ${num(d.receivables.overdue_invoices)} invoices`} accent="red" to="/collections" />
        <KpiCard label="High-risk customers" value={num(d.high_risk_customers.length)} accent="amber" to="/collections" hint={`DSO ${d.receivables.dso_days} days`} />
        <KpiCard label="On-time payment rate" value={pct(d.collection_performance.on_time_rate)} accent="teal" hint="Share of invoices paid by due date" />
        <KpiCard label="Collections, last 30 days" value={inrCompact(d.collection_performance.collected_last_30d)} accent="teal" hint={`${inr(d.collection_performance.collected_last_30d)} · ${num(d.collection_performance.payments_last_30d)} payments`} />
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Card title="Pre-bill decisions" subtitle="Outcome of validation across all invoices">
          <div className="h-64" data-testid="decision-chart">
            <ResponsiveContainer width="100%" height="100%">
              <PieChart>
                <Pie data={decisions} dataKey="value" nameKey="name" innerRadius={55} outerRadius={90} paddingAngle={2} stroke="#FFFFFF" strokeWidth={2}>
                  {decisions.map((x) => <Cell key={x.name} fill={x.color} />)}
                </Pie>
                <Tooltip formatter={(v: number) => num(v)} />
                <Legend verticalAlign="middle" align="right" layout="vertical" iconType="circle" formatter={(name: string) => legendLabel(name, decisions)} />
              </PieChart>
            </ResponsiveContainer>
          </div>
        </Card>
        <Card title="Receivables ageing" subtitle="Outstanding amount by days past due">
          <div className="h-64" data-testid="ageing-chart">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={ageing} margin={{ left: 8, right: 8, top: 8 }}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#E3E8EF" />
                <XAxis dataKey="bucket" tick={{ fontSize: 12 }} tickLine={false} />
                <YAxis tick={{ fontSize: 12 }} tickLine={false} axisLine={false} tickFormatter={(v: number) => inrCompact(v)} width={72} />
                <Tooltip formatter={(_v: number, _n, p) => [`${inr((p.payload as { raw: string }).raw)} · ${(p.payload as { invoices: number }).invoices} invoices`, 'Outstanding']} />
                <Bar dataKey="amount" radius={[3, 3, 0, 0]}>{ageing.map((_, i) => <Cell key={i} fill={AGE_COLORS[i % AGE_COLORS.length]} />)}</Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </Card>
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Card title="Priority alerts" subtitle="Items that need the owner's attention" pad={false}>
          {d.alerts.length === 0 ? <EmptyState title="No alerts" hint="Nothing needs attention right now." /> : (
            <ul className="divide-y divide-line">
              {d.alerts.map((a, i) => {
                const to = a.entity_type === 'customer' ? `/collections/${a.entity_id}` : a.entity_type === 'invoice' ? `/prebill/${a.entity_id}` : a.entity_type === 'prebill' ? `/prebill?status=${a.entity_id}` : null
                const inner = (
                  <div className="flex items-start gap-3 px-4 py-3">
                    <Badge tone={SEV_TONE[a.severity]}>{a.severity}</Badge>
                    <div className="min-w-0"><p className="text-sm font-medium">{a.title}</p><p className="num mt-0.5 text-xs text-ink-soft">{inrInText(a.detail)}</p></div>
                  </div>
                )
                return <li key={i}>{to ? <Link to={to} className="block hover:bg-slate-50">{inner}</Link> : inner}</li>
              })}
            </ul>
          )}
        </Card>
        <Card title="Recent activity" subtitle="Latest audit events" pad={false}
          actions={<Link to="/audit" className="text-sm text-brand-600 hover:underline">View audit log</Link>}>
          {d.recent_activity.length === 0 ? <EmptyState title="No activity yet" /> : (
            <ul className="divide-y divide-line">
              {d.recent_activity.map((r, i) => (
                <li key={i} className="flex items-baseline justify-between gap-3 px-4 py-2.5 text-sm">
                  <span className="min-w-0"><span className="font-medium">{humanize(r.action)}</span> <span className="text-ink-soft">· {r.entity_id}</span><br /><span className="text-xs text-ink-mute">by {r.actor}</span></span>
                  <time className="num shrink-0 text-xs text-ink-mute">{fmtDateTime(r.timestamp)}</time>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </>
  )
}
