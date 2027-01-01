import { useQuery } from '../api/hooks'
import { Card, PageHeader } from '../components/ui/Card'
import { ErrorBanner } from '../components/ui/ErrorBanner'
import { Skeleton } from '../components/ui/Skeleton'
import { fmtDateTime } from '../lib/format'

interface TestCounts { total: number; passed: number; failed: number; skipped: number }
interface QualityEnv {
  environment: string; status: 'measured' | 'unavailable'; reason?: string; generated_at?: string
  tests?: TestCounts; coverage?: { line_percent: number; branch_percent: number | null; critical_modules: Record<string, { line_percent: number; branch_percent: number | null }> }
  targets?: { line_coverage_percent: number; branch_coverage_percent: number }
  accuracy?: { rules_version: string; datasets: Record<string, { invoices: number; accuracy: number | null; precision: number | null; recall: number | null }> } | null
  deployment?: { status: string; commit?: string | null; url?: string | null }
}

const pct = (v: number | null | undefined) => (v === null || v === undefined ? 'n/a' : `${v}%`)

/** One card per environment. "Unavailable" is shown as such: nothing is estimated or copied from another environment. */
function EnvCard({ env }: { env: QualityEnv }) {
  const title = env.environment.charAt(0).toUpperCase() + env.environment.slice(1)
  if (env.status !== 'measured') {
    return (
      <Card title={title} subtitle="Not measured">
        <p className="text-sm text-ink-soft" data-testid={`quality-${env.environment}`}>Unavailable. {env.reason}</p>
      </Card>
    )
  }
  const t = env.tests, c = env.coverage
  return (
    <Card title={title} subtitle={`Measured ${fmtDateTime(env.generated_at ?? null)}`}>
      <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-sm" data-testid={`quality-${env.environment}`}>
        <dt className="text-ink-soft">Line coverage</dt><dd className="num font-medium">{pct(c?.line_percent)} <span className="text-xs text-ink-mute">(target {env.targets?.line_coverage_percent}%)</span></dd>
        <dt className="text-ink-soft">Branch coverage</dt><dd className="num font-medium">{pct(c?.branch_percent)} <span className="text-xs text-ink-mute">(target {env.targets?.branch_coverage_percent}%)</span></dd>
        <dt className="text-ink-soft">Tests</dt><dd className="num font-medium">{t?.total} total · {t?.passed} passed · {t?.failed} failed · {t?.skipped} skipped</dd>
        <dt className="text-ink-soft">Deployment</dt><dd className="font-medium">{env.deployment?.status ?? 'not reported'}</dd>
        {env.accuracy && Object.entries(env.accuracy.datasets).map(([name, d]) => (
          <div key={name} className="contents"><dt className="text-ink-soft">Accuracy: {name.replace(/_/g, ' ')}</dt><dd className="num font-medium">{d.accuracy !== null ? `${(d.accuracy * 100).toFixed(1)}%` : 'n/a'} <span className="text-xs text-ink-mute">({d.invoices} invoices)</span></dd></div>
        ))}
      </dl>
      {c && Object.keys(c.critical_modules).length > 0 && (
        <details className="mt-3 text-sm"><summary className="cursor-pointer text-brand-700">Critical modules</summary>
          <ul className="mt-2 space-y-1">{Object.entries(c.critical_modules).map(([name, m]) => <li key={name} className="num">{name}: lines {pct(m.line_percent)}, branches {pct(m.branch_percent)}</li>)}</ul>
        </details>
      )}
    </Card>
  )
}

export function QualityPage() {
  const { data, loading, error, refetch } = useQuery<{ environments: QualityEnv[] }>('/quality')
  return (
    <>
      <PageHeader title="Quality" subtitle="Test results, coverage, accuracy and deployment status per environment. Only measured values are shown; accuracy uses synthetic, generator-labelled data." />
      {error ? <ErrorBanner error={error} onRetry={refetch} /> : loading && !data ? <Skeleton className="h-64" /> : (
        <div className="grid gap-4 md:grid-cols-2">{data?.environments.map((env) => <EnvCard key={env.environment} env={env} />)}</div>
      )}
    </>
  )
}
