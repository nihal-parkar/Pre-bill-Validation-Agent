import { useSearchParams, useNavigate } from 'react-router-dom'
import { useQuery } from '../api/hooks'
import type { PrebillItem, PrebillList as PL } from '../api/types'
import { Card, PageHeader } from '../components/ui/Card'
import { DataTable, type Column } from '../components/ui/DataTable'
import { SearchInput } from '../components/ui/SearchInput'
import { Pagination } from '../components/ui/Pagination'
import { ErrorBanner } from '../components/ui/ErrorBanner'
import { SeverityBadge, StatusBadge } from '../components/ui/Badge'
import { fmtDate, fmtDateTime, inr } from '../lib/format'

const PAGE = 25
const SEVERITY_OPTIONS = [['', 'Any severity'], ['high', 'High'], ['medium', 'Medium'], ['low', 'Low'], ['none', 'None']]
export const SORT_OPTIONS = [
  ['invoice_id', 'Invoice ID'], ['amount', 'Invoice amount'], ['invoice_date', 'Invoice date'], ['due_date', 'Due date'],
  ['customer_name', 'Customer name'], ['severity', 'Risk severity'], ['status', 'Validation status'], ['validated_at', 'Validation date'],
]
export const STATUS_OPTIONS = [
  ['', 'All statuses'], ['passed', 'PASS'], ['flagged', 'FLAG'], ['held', 'HOLD'], ['needs_review', 'NEEDS REVIEW'],
  ['pending', 'Pending'], ['released', 'Released'], ['rejected', 'Rejected'],
]

export function PrebillList({ mode }: { mode: 'prebill' | 'invoices' }) {
  const [sp, setSp] = useSearchParams()
  const nav = useNavigate()
  const q = sp.get('q') ?? ''
  const status = sp.get('status') ?? ''
  const severity = sp.get('severity') ?? ''
  const minAmount = sp.get('min_amount') ?? ''
  const maxAmount = sp.get('max_amount') ?? ''
  const sortBy = sp.get('sort_by') ?? 'invoice_id'
  const order = sp.get('order') === 'desc' ? 'desc' : 'asc'
  const offset = Number(sp.get('offset') ?? 0) || 0
  // Wrong order (min above max) is explained to the user and not sent to the server.
  const rangeError = minAmount !== '' && maxAmount !== '' && Number(minAmount) > Number(maxAmount) ? 'Minimum amount cannot be greater than maximum amount.' : null
  const filtersActive = !!(q || status || severity || minAmount || maxAmount || sortBy !== 'invoice_id' || order === 'desc')
  const update = (patch: Record<string, string | null>) => {
    const n = new URLSearchParams(sp)
    Object.entries(patch).forEach(([k, v]) => (v ? n.set(k, v) : n.delete(k)))
    if (!('offset' in patch)) n.delete('offset')
    setSp(n, { replace: true })
  }
  const { data, loading, error, refetch } = useQuery<PL>(rangeError ? null : '/prebill/invoices', { q, status, severity, min_amount: minAmount, max_amount: maxAmount, sort_by: sortBy, order, limit: PAGE, offset })

  const cols: Column<PrebillItem>[] = [
    { key: 'id', header: 'Invoice ID', sortValue: (r) => r.invoice_id, render: (r) => <span className="font-medium text-brand-700">{r.invoice_id}</span> },
    ...(mode === 'invoices' ? [{ key: 'no', header: 'Invoice no.', sortValue: (r: PrebillItem) => r.invoice_number, render: (r: PrebillItem) => r.invoice_number } as Column<PrebillItem>] : []),
    { key: 'cust', header: 'Customer', sortValue: (r) => r.customer_name, render: (r) => <span className="block max-w-[260px] truncate" title={r.customer_name}>{r.customer_name}</span> },
    { key: 'po', header: 'PO number', sortValue: (r) => r.po_number, render: (r) => r.po_number },
    { key: 'amt', header: 'Invoice amount', align: 'right', sortValue: (r) => Number(r.amount), render: (r) => inr(r.amount) },
    ...(mode === 'invoices' ? [
      { key: 'idate', header: 'Invoice date', sortValue: (r: PrebillItem) => r.invoice_date, render: (r: PrebillItem) => fmtDate(r.invoice_date) } as Column<PrebillItem>,
      { key: 'due', header: 'Due date', sortValue: (r: PrebillItem) => r.due_date, render: (r: PrebillItem) => fmtDate(r.due_date) } as Column<PrebillItem>,
    ] : []),
    { key: 'status', header: 'Validation status', sortValue: (r) => r.status, render: (r) => <StatusBadge value={r.status === 'pending' ? 'pending' : r.status} /> },
    { key: 'sev', header: 'Severity', sortValue: (r) => ['none', 'low', 'medium', 'high'].indexOf(r.severity ?? 'none'), render: (r) => <SeverityBadge value={r.severity} /> },
    { key: 'vd', header: 'Validation date', sortValue: (r) => r.validated_at, render: (r) => fmtDateTime(r.validated_at) },
  ]
  const title = mode === 'prebill' ? 'Pre-Bill Validation' : 'Invoice Management'
  const sub = mode === 'prebill'
    ? 'Every invoice is checked against its purchase order, shipment and acceptance certificate before release. Open a row for the full review.'
    : 'All invoices with their current validation status. Open a row to review it.'
  return (
    <>
      <PageHeader title={title} subtitle={sub} />
      <Card pad={false}>
        <div className="no-print flex flex-wrap items-center gap-3 border-b border-line p-3">
          <SearchInput className="w-full sm:w-80" value={q} onChange={(v) => update({ q: v })} placeholder="Search invoice, customer or PO" />
          <select aria-label="Filter by status" className="field" value={status} onChange={(e) => update({ status: e.target.value })}>
            {STATUS_OPTIONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
          <select aria-label="Filter by severity" className="field" value={severity} onChange={(e) => update({ severity: e.target.value })}>
            {SEVERITY_OPTIONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
          <input aria-label="Minimum amount" type="number" min="0" inputMode="decimal" className="field w-32" placeholder="Min amount" value={minAmount} onChange={(e) => update({ min_amount: e.target.value })} />
          <input aria-label="Maximum amount" type="number" min="0" inputMode="decimal" className="field w-32" placeholder="Max amount" value={maxAmount} onChange={(e) => update({ max_amount: e.target.value })} />
          <select aria-label="Sort by" className="field" value={sortBy} onChange={(e) => update({ sort_by: e.target.value === 'invoice_id' ? null : e.target.value })}>
            {SORT_OPTIONS.map(([v, l]) => <option key={v} value={v}>Sort: {l}</option>)}
          </select>
          <button type="button" className="field" aria-label={`Sort direction: ${order === 'asc' ? 'ascending' : 'descending'}`} onClick={() => update({ order: order === 'asc' ? 'desc' : null })}>{order === 'asc' ? '↑ Ascending' : '↓ Descending'}</button>
          {filtersActive && <button className="text-sm text-brand-600 hover:underline" onClick={() => setSp({}, { replace: true })}>Clear filters</button>}
          <span className="ml-auto text-xs text-ink-mute">Sorting and filters apply to all invoices, across pages</span>
        </div>
        {rangeError && <p role="alert" className="border-b border-line bg-red-50 px-3 py-2 text-sm text-red-700">{rangeError}</p>}
        {error ? <div className="p-4"><ErrorBanner error={error} onRetry={refetch} /></div> : (
          <>
            <DataTable columns={cols} rows={data?.items ?? null} loading={loading} rowKey={(r) => r.invoice_id}
              onRowClick={(r) => nav(`/prebill/${r.invoice_id}`)} caption={title}
              empty={{ title: 'No invoices match', hint: 'Try a different search or clear the status filter.' }} />
            {data && <Pagination total={data.count} limit={PAGE} offset={offset} onChange={(o) => update({ offset: String(o) || null })} />}
          </>
        )}
      </Card>
    </>
  )
}
