import type { ReactNode } from 'react'
import { statusInfo, TONE_CLASS, type Tone } from '../../lib/status'

export function Badge({ tone = 'gray', children, className = '' }: { tone?: Tone; children: ReactNode; className?: string }) {
  return <span className={`inline-flex items-center whitespace-nowrap rounded px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${TONE_CLASS[tone]} ${className}`}>{children}</span>
}

/** Decision / status badge: PASS green, FLAG amber, HOLD red, NEEDS REVIEW violet, pending gray, released teal, rejected slate. */
export function StatusBadge({ value }: { value: string | null | undefined }) {
  const { label, tone } = statusInfo(value)
  return <Badge tone={tone}>{label}</Badge>
}

const SEV: Record<string, Tone> = { none: 'gray', low: 'blue', medium: 'amber', high: 'red' }
export function SeverityBadge({ value }: { value: string | null | undefined }) {
  if (!value) return <span className="text-ink-mute">—</span>
  return <Badge tone={SEV[value] ?? 'gray'}>{value.charAt(0).toUpperCase() + value.slice(1)}</Badge>
}
const RISK: Record<string, Tone> = { low: 'green', medium: 'amber', high: 'red' }
export function RiskBadge({ level, score }: { level: string; score?: number }) {
  return <Badge tone={RISK[level] ?? 'gray'}>{level.charAt(0).toUpperCase() + level.slice(1)}{score !== undefined ? ` · ${score}` : ''}</Badge>
}
