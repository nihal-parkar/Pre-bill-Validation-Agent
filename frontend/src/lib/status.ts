export type Tone = 'green' | 'amber' | 'red' | 'violet' | 'gray' | 'teal' | 'slate' | 'blue'

const MAP: Record<string, { label: string; tone: Tone }> = {
  pass: { label: 'PASS', tone: 'green' }, passed: { label: 'PASS', tone: 'green' },
  flag: { label: 'FLAG', tone: 'amber' }, flagged: { label: 'FLAG', tone: 'amber' },
  hold: { label: 'HOLD', tone: 'red' }, held: { label: 'HOLD', tone: 'red' },
  needs_review: { label: 'NEEDS REVIEW', tone: 'violet' },
  pending: { label: 'Pending', tone: 'gray' },
  released: { label: 'Released', tone: 'teal' },
  rejected: { label: 'Rejected', tone: 'slate' },
  approved: { label: 'Approved', tone: 'teal' },
  sent: { label: 'Sent (simulated)', tone: 'blue' },
}
export function statusInfo(value: string | null | undefined): { label: string; tone: Tone } {
  if (!value) return { label: 'Not validated', tone: 'gray' }
  const k = value.toLowerCase().replace(/[\s-]+/g, '_')
  return MAP[k] ?? { label: value.replace(/_/g, ' '), tone: 'gray' }
}
export const TONE_CLASS: Record<Tone, string> = {
  green: 'bg-emerald-50 text-emerald-800 ring-emerald-600/20',
  amber: 'bg-amber-50 text-amber-800 ring-amber-600/25',
  red: 'bg-red-50 text-red-700 ring-red-600/20',
  violet: 'bg-violet-50 text-violet-800 ring-violet-600/20',
  gray: 'bg-slate-100 text-slate-700 ring-slate-500/20',
  teal: 'bg-teal-50 text-teal-800 ring-teal-600/20',
  slate: 'bg-slate-200 text-slate-800 ring-slate-600/25',
  blue: 'bg-brand-50 text-brand-700 ring-brand-600/20',
}
// Pie/legend colours. Chosen so neighbouring categories differ in both hue and lightness (green vs teal, amber vs red),
// and every slice is also named in the legend with its count, so colour is never the only signal.
export const TONE_HEX: Record<Tone, string> = {
  green: '#2E7D32', amber: '#F2A900', red: '#C62828', violet: '#7B3FC4', gray: '#8A94A6', teal: '#00A3B8', slate: '#546E7A', blue: '#1E63D6',
}
