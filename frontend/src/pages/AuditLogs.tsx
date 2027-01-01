import { useMemo, useState } from 'react'
import { useQuery } from '../api/hooks'
import type { AuditEvent } from '../api/types'
import { Badge, Card, DataTable, ErrorBanner, PageHeader, Pagination, SearchInput, type Column } from '../components/ui'
import { fmtDateTime, humanize } from '../lib/format'

const PAGE = 25
export function AuditLogs() {
  const { data, loading, error, refetch } = useQuery<{ items: AuditEvent[] }>('/audit', { limit: 500 })
  const [q, setQ] = useState('')
  const [actor, setActor] = useState('')
  const [offset, setOffset] = useState(0)
  const all = data?.items ?? []
  const actors = useMemo(() => [...new Set(all.map((e) => e.actor))].sort(), [all])
  const rows = useMemo(() => all.filter((e) => (!actor || e.actor === actor) && (!q || `${e.action} ${e.entity_id} ${e.entity_type}`.toLowerCase().includes(q.toLowerCase()))), [all, q, actor])
  const cols: Column<AuditEvent>[] = [
    { key: 't', header: 'Timestamp', sortValue: (r) => r.created_at, render: (r) => fmtDateTime(r.created_at) },
    { key: 'a', header: 'Action performed', sortValue: (r) => r.action, render: (r) => <span className="font-medium">{humanize(r.action)}</span> },
    { key: 'w', header: 'User / agent', sortValue: (r) => r.actor, render: (r) => <Badge tone={r.actor.includes('@') ? 'blue' : 'violet'}>{r.actor}</Badge> },
    { key: 'e', header: 'Reference', render: (r) => <span><span className="text-ink-mute">{r.entity_type}</span> {r.entity_id}</span> },
    { key: 'p', header: 'Previous status', render: (r) => r.detail?.previous_status ? humanize(String(r.detail.previous_status)) : '—' },
    { key: 'n', header: 'New status', render: (r) => r.detail?.new_status ? humanize(String(r.detail.new_status)) : '—' },
    { key: 'r', header: 'Approval ref.', render: (r) => r.detail?.approval_reference ? <code className="text-xs">{String(r.detail.approval_reference).slice(0, 13)}</code> : '—' },
  ]
  return (
    <>
      <PageHeader title="Audit Logs" subtitle="Every important action by a person or an agent, newest first (latest 500 events)." />
      <Card pad={false}>
        <div className="flex flex-wrap items-center gap-3 border-b border-line p-3">
          <SearchInput className="w-full sm:w-72" value={q} onChange={(v) => { setQ(v); setOffset(0) }} placeholder="Search action or reference" />
          <select aria-label="Filter by user or agent" className="field" value={actor} onChange={(e) => { setActor(e.target.value); setOffset(0) }}>
            <option value="">All users and agents</option>{actors.map((a) => <option key={a}>{a}</option>)}
          </select>
        </div>
        {error ? <div className="p-4"><ErrorBanner error={error} onRetry={refetch} /></div> : (
          <>
            <DataTable columns={cols} rows={loading && !data ? null : rows.slice(offset, offset + PAGE)} loading={loading} rowKey={(r) => r.event_id} empty={{ title: 'No audit events match' }} />
            <Pagination total={rows.length} limit={PAGE} offset={offset} onChange={setOffset} />
          </>)}
      </Card>
    </>
  )
}
