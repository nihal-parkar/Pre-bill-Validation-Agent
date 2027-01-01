const intFmt = new Intl.NumberFormat('en-IN')

/** Exact INR display for a string amount ("33510.40" -> "₹33,510.40"). No float maths. */
export function inr(value: string | number | null | undefined, opts: { decimals?: boolean } = {}): string {
  if (value === null || value === undefined || value === '') return '—'
  const s = String(value).trim()
  const m = /^(-?)(\d+)(?:\.(\d+))?$/.exec(s)
  if (!m) return s
  const [, sign, whole, frac = ''] = m
  const dec = (frac + '00').slice(0, 2)
  const body = intFmt.format(BigInt(whole))
  return `${sign ? '-' : ''}₹${body}${opts.decimals === false ? '' : '.' + dec}`
}

/** Compact lakh/crore display for KPI tiles (display only). */
export function inrCompact(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === '') return '—'
  const n = Number(value)
  if (!Number.isFinite(n)) return String(value)
  const a = Math.abs(n)
  const sgn = n < 0 ? '-' : ''
  if (a >= 1e7) return `${sgn}₹${(a / 1e7).toFixed(2)} Cr`
  if (a >= 1e5) return `${sgn}₹${(a / 1e5).toFixed(2)} L`
  return inr(value, { decimals: false })
}

export function num(n: number | string | null | undefined): string {
  if (n === null || n === undefined || n === '') return '—'
  const x = Number(n)
  return Number.isFinite(x) ? intFmt.format(x) : String(n)
}
export function pct(n: number | null | undefined, digits = 1): string {
  if (n === null || n === undefined || !Number.isFinite(n)) return '—'
  return `${(n * 100).toFixed(digits)}%`
}
const dateFmt = new Intl.DateTimeFormat('en-IN', { day: '2-digit', month: 'short', year: 'numeric' })
export function fmtDate(iso: string | null | undefined): string {
  if (!iso) return '—'
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso)
  if (!m) return iso
  return dateFmt.format(new Date(Date.UTC(+m[1], +m[2] - 1, +m[3], 12)))
}
export function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return new Intl.DateTimeFormat('en-IN', { day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false, timeZone: 'UTC' }).format(d) + ' UTC'
}
export function humanize(s: string | null | undefined): string {
  if (!s) return '—'
  const t = s.replace(/[_-]+/g, ' ').trim()
  return t.charAt(0).toUpperCase() + t.slice(1)
}
/** Replace bare money-looking numbers with 2 decimals (e.g. in alert text) with INR formatting. */
export function inrInText(text: string): string {
  return text.replace(/\b(\d{4,}\.\d{2})\b/g, (m) => inr(m))
}
