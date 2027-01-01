import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'

const ACCENT = { default: 'bg-brand-500', green: 'bg-emerald-500', amber: 'bg-amber-500', red: 'bg-red-500', violet: 'bg-violet-500', teal: 'bg-teal-500' }
export function KpiCard({ label, value, hint, accent = 'default', to, title }: { label: string; value: ReactNode; hint?: ReactNode; accent?: keyof typeof ACCENT; to?: string; title?: string }) {
  const body = (
    <div className="relative h-full overflow-hidden rounded-lg border border-line bg-white p-4 shadow-card" title={title}>
      <span className={`absolute inset-y-0 left-0 w-1 ${ACCENT[accent]}`} aria-hidden />
      <p className="text-xs font-medium text-ink-soft">{label}</p>
      <p className="num mt-1.5 text-2xl font-semibold tracking-tight text-ink" data-testid="kpi-value">{value}</p>
      {hint && <p className="mt-1 text-xs text-ink-mute">{hint}</p>}
    </div>
  )
  return to ? <Link to={to} className="block rounded-lg hover:ring-2 hover:ring-brand-200">{body}</Link> : body
}
