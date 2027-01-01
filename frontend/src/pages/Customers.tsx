import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery } from '../api/hooks'
import type { Customer } from '../api/types'
import { Card, DataTable, ErrorBanner, PageHeader, SearchInput, type Column } from '../components/ui'

export function Customers() {
  const nav = useNavigate()
  const [q, setQ] = useState('')
  const { data, loading, error, refetch } = useQuery<{ items: Customer[] }>('/customers', { limit: 500 })
  const rows = useMemo(() => (data?.items ?? []).filter((c) => !q || (c.customer_name + c.customer_id + c.city).toLowerCase().includes(q.toLowerCase())), [data, q])
  const cols: Column<Customer>[] = [
    { key: 'id', header: 'Customer ID', sortValue: (r) => r.customer_id, render: (r) => <span className="font-medium text-brand-700">{r.customer_id}</span> },
    { key: 'n', header: 'Name', sortValue: (r) => r.customer_name, render: (r) => r.customer_name },
    { key: 'r', header: 'Region', sortValue: (r) => r.region, render: (r) => r.region },
    { key: 'c', header: 'City', render: (r) => `${r.city}, ${r.country}` },
    { key: 'h', header: 'Avg days to pay', align: 'right', sortValue: (r) => r.historical_avg_days_to_pay, render: (r) => r.historical_avg_days_to_pay },
  ]
  return (
    <>
      <PageHeader title="Customers" subtitle="Open a customer to see their collection account, payments and history." />
      <Card pad={false}>
        <div className="border-b border-line p-3"><SearchInput className="w-full sm:w-80" value={q} onChange={setQ} placeholder="Search name, ID or city" /></div>
        {error ? <div className="p-4"><ErrorBanner error={error} onRetry={refetch} /></div> :
          <DataTable columns={cols} rows={loading && !data ? null : rows} loading={loading} rowKey={(r) => r.customer_id} onRowClick={(r) => nav(`/collections/${r.customer_id}`)} empty={{ title: 'No customers match' }} />}
      </Card>
    </>
  )
}
