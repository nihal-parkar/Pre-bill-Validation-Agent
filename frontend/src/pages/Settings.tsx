import { ShieldCheck } from 'lucide-react'
import { API_BASE } from '../api/client'
import { useQuery } from '../api/hooks'
import type { DashboardSummary, Me } from '../api/types'
import { Card, ErrorBanner, KeyValue, PageHeader } from '../components/ui'
import { fmtDate } from '../lib/format'

const RULES = [
  'Agents can never approve or release an invoice — only the signed-in owner can.',
  'Agents can never send a customer message. They save pending drafts; approval and the (simulated) send are owner actions.',
  'Financial calculations come from Python backend logic, never from a language model.',
  'Missing documents are exceptions, and uncertain results go to human review.',
  'Customer emails go only to simulated team test inboxes.',
  'Every important action is written to the audit log.',
  'The browser holds only a short-lived owner session token — no API keys.',
]
export function SettingsPage() {
  const me = useQuery<Me>('/me')
  const sum = useQuery<DashboardSummary>('/dashboard/summary')
  return (
    <>
      <PageHeader title="Settings" subtitle="Read-only system information and the safety rules enforced by the backend." />
      <div className="grid gap-5 lg:grid-cols-2">
        <Card title="Session">
          {me.error ? <ErrorBanner error={me.error} onRetry={me.refetch} /> : <KeyValue items={[['Signed in as', me.data?.identity ?? '—'], ['Principal type', me.data?.kind ?? '—'], ['Capabilities', me.data?.capabilities?.join(', ') ?? '—']]} />}
        </Card>
        <Card title="System">
          <KeyValue items={[['API base URL', API_BASE || '(same origin, proxied to the backend)'], ['Data as-of date', fmtDate(sum.data?.as_of_date)], ['Data source', sum.data?.data_source ?? '—'], ['Database', 'SQLite (local); Azure SQL supported — see docs/setup']]} />
        </Card>
      </div>
      <Card title={<span className="inline-flex items-center gap-2"><ShieldCheck className="h-4 w-4 text-brand-600" />Safety rules</span>} className="mt-5">
        <ul className="list-disc space-y-1.5 pl-5 text-sm">{RULES.map((r) => <li key={r}>{r}</li>)}</ul>
      </Card>
    </>
  )
}
