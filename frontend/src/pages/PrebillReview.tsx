import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { AlertCircle, ArrowLeft, CheckCircle2, RefreshCw, ShieldAlert } from 'lucide-react'
import { useQuery } from '../api/hooks'
import { post } from '../api/client'
import type { LineComparison, Review, Variance } from '../api/types'
import { useAuth } from '../auth/AuthContext'
import { Badge, SeverityBadge, StatusBadge } from '../components/ui/Badge'
import { Button } from '../components/ui/Button'
import { Card, KeyValue } from '../components/ui/Card'
import { ErrorBanner } from '../components/ui/ErrorBanner'
import { Skeleton } from '../components/ui/Skeleton'
import { InvoiceDecisionActions } from '../components/DecisionActions'
import { FeedbackPanel } from '../components/FeedbackPanel'
import { OwnerVerificationPanel } from '../components/OwnerVerificationPanel'
import { fmtDate, fmtDateTime, humanize, inr, num, pct } from '../lib/format'

const nz = (s: string | undefined) => s !== undefined && /[1-9]/.test(s)

function varianceGroup(v: Variance): 'Price variances' | 'Quantity variances' | 'Other exceptions' {
  if (/price/.test(v.code)) return 'Price variances'
  if (/quantity|qty/.test(v.code)) return 'Quantity variances'
  return 'Other exceptions'
}

export function PrebillReview() {
  const { invoiceId = '' } = useParams()
  const { demo } = useAuth()
  const { data: r, loading, error, refetch } = useQuery<Review>(`/prebill/invoices/${invoiceId}/review`)
  const [msg, setMsg] = useState<string | null>(null)
  const [rerunning, setRerunning] = useState(false)
  const [rerunErr, setRerunErr] = useState<string | null>(null)

  async function rerun() {
    setRerunning(true); setRerunErr(null)
    try { await post(`/invoices/${invoiceId}/validate`, {}); setMsg('Validation re-run with the rules engine.'); refetch() }
    catch (e) { setRerunErr((e as Error).message) } finally { setRerunning(false) }
  }

  const back = <Link to="/prebill" className="mb-3 inline-flex items-center gap-1 text-sm text-brand-600 hover:underline"><ArrowLeft className="h-4 w-4" />Pre-Bill Validation</Link>
  if (error) return <>{back}<ErrorBanner error={error} onRetry={refetch} title={error.status === 404 ? `Invoice ${invoiceId} was not found` : undefined} /></>
  if (loading && !r) return <>{back}<Skeleton className="mb-4 h-24" /><div className="grid gap-4 lg:grid-cols-3"><Skeleton className="h-96 lg:col-span-2" /><Skeleton className="h-60" /></div></>
  if (!r) return null

  const inv = r.invoice
  const grouped = r.variances.reduce<Record<string, Variance[]>>((a, v) => { (a[varianceGroup(v)] ||= []).push(v); return a }, {})
  const modelCalls = Array.isArray(r.model_metadata?.calls) ? r.model_metadata.calls : []
  const terminal = r.status === 'released' || r.status === 'rejected'
  const decisionTone = r.decision === 'PASS' ? 'border-emerald-500' : r.decision === 'FLAG' ? 'border-amber-500' : r.decision === 'HOLD' ? 'border-red-500' : r.decision === 'NEEDS_REVIEW' ? 'border-violet-500' : 'border-slate-300'

  return (
    <>
      {back}
      <div className={`mb-4 flex flex-wrap items-center justify-between gap-4 rounded-lg border border-line border-l-4 bg-white p-4 shadow-card ${decisionTone}`}>
        <div>
          <div className="flex flex-wrap items-center gap-3">
            <h1>{inv.invoice_id}</h1>
            <span className="text-sm text-ink-soft">{inv.invoice_number}</span>
          </div>
          <p className="mt-1 text-sm text-ink-soft">
            {r.customer ? <Link className="text-brand-700 hover:underline" to={`/collections/${r.customer.customer_id}`}>{r.customer.customer_name}</Link> : inv.customer_id}
            {' · '}PO {inv.po_number}{' · '}<span className="num">{inr(inv.stated_total)}</span>
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-6">
          <div><p className="text-xs text-ink-mute">Decision</p><div className="mt-1 flex items-center gap-2">{r.decision ? <StatusBadge value={r.decision} /> : <Badge>Not validated</Badge>}<SeverityBadge value={r.severity} /></div></div>
          <div><p className="text-xs text-ink-mute">Confidence</p><p className="num mt-1 text-sm font-medium">{r.confidence !== null ? pct(r.confidence, 0) : '—'}</p></div>
          <div><p className="text-xs text-ink-mute">Engine</p><p className="mt-1 text-sm font-medium">{r.engine ?? '—'}</p></div>
          <div><p className="text-xs text-ink-mute">Validated</p><p className="num mt-1 text-sm font-medium">{fmtDateTime(r.validated_at)}</p></div>
        </div>
      </div>

      {msg && <div role="status" className="mb-4 flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800"><CheckCircle2 className="h-4 w-4" />{msg}</div>}

      <Card title="Persisted model metadata" subtitle="Provider and deployment recorded with this validation result.">
        {modelCalls.length === 0 ? (
          <p className="text-sm text-ink-soft">No persisted model metadata is available for this validation.</p>
        ) : (
          <div className="space-y-4">
            {modelCalls.map((call, index) => (
              <section key={`${call.deployment ?? 'model'}-${index}`} className="rounded-md border border-line p-3">
                <h3 className="mb-3 text-sm font-semibold">Model call {index + 1}</h3>
                <KeyValue items={[
                  ['Provider', call.provider ?? 'Not recorded'],
                  ['Deployment', call.deployment ?? 'Not recorded'],
                  ['Tier', call.tier ?? 'Not recorded'],
                  ['Escalated', call.escalated === true ? 'Yes' : call.escalated === false ? 'No' : 'Not recorded'],
                ]} />
                <div className="mt-3 border-t border-line pt-3">
                  <p className="mb-2 text-xs font-medium text-ink-soft">Attempts</p>
                  {call.attempts?.length ? (
                    <ul className="space-y-1 text-sm">
                      {call.attempts.map((attempt, attemptIndex) => (
                        <li key={`${attempt.deployment ?? 'attempt'}-${attemptIndex}`}>
                          Attempt {attemptIndex + 1}: {attempt.tier ?? 'Tier not recorded'} · {attempt.deployment ?? 'Deployment not recorded'} · {attempt.outcome ?? 'Outcome not recorded'}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="text-sm text-ink-soft">No attempt details were recorded.</p>
                  )}
                </div>
              </section>
            ))}
          </div>
        )}
      </Card>

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
        <div className="min-w-0 space-y-4">
          <Card title="Explanation and recommended correction">
            {r.decision === null ? <p className="text-sm text-ink-soft">This invoice has not been validated yet. Re-run validation to get a decision.</p> : (
              <div className="space-y-3 text-sm">
                <div><p className="text-xs font-medium text-ink-soft">Why this decision</p><p className="mt-0.5">{r.explanation ?? '—'}</p></div>
                <div className="rounded-md bg-brand-50 px-3 py-2"><p className="text-xs font-medium text-brand-700">Recommended correction</p><p className="mt-0.5">{r.recommended_correction ?? '—'}</p></div>
              </div>
            )}
          </Card>

          <Card title="Line-by-line comparison" subtitle="Purchase order vs invoice vs shipment. Variances are highlighted." pad={false}>
            <LineTable rows={r.line_comparison} />
          </Card>

          <Card title="Discrepancies" subtitle="Each exception with the evidence the engine used">
            {r.variances.length === 0 ? (
              <p className="flex items-center gap-2 text-sm text-emerald-700"><CheckCircle2 className="h-4 w-4" />No price, quantity or other variances found.</p>
            ) : Object.entries(grouped).map(([g, vs]) => (
              <div key={g} className="mb-4 last:mb-0">
                <h3 className="mb-2 text-sm font-semibold">{g}</h3>
                <ul className="space-y-2">
                  {vs.map((v, i) => (
                    <li key={i} className="rounded-md border border-red-100 bg-red-50/50 p-3 text-sm">
                      <div className="flex flex-wrap items-center gap-2"><span className="font-medium">{humanize(v.code)}</span><SeverityBadge value={v.severity} /><span className="num ml-auto text-xs text-ink-soft">Impact {inr(v.amount)}</span></div>
                      <p className="mt-1">{v.description}</p>
                      <p className="num mt-1 text-xs text-ink-soft">Expected <b className="text-ink">{v.expected}</b> · Actual <b className="text-ink">{v.actual}</b></p>
                      {v.evidence.length > 0 && <ul className="mt-1.5 list-disc pl-5 text-xs text-ink-soft">{v.evidence.map((e, j) => <li key={j}>{e}</li>)}</ul>}
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </Card>

          {r.decision && <FeedbackPanel invoiceId={inv.invoice_id} flaggedCodes={r.variances.map((v) => v.code)} />}
          {r.decision && <OwnerVerificationPanel invoiceId={inv.invoice_id} flaggedCodes={r.variances.map((v) => v.code)} />}

          {r.financials && (
            <Card title="Financial calculation">
              <div className="grid gap-3 sm:grid-cols-3">
                <Stat label="Calculated total" value={inr(r.financials.calculated_total)} />
                <Stat label="Stated total" value={inr(r.financials.stated_total)} />
                <Stat label="Total variance" value={inr(r.financials.total_variance)} bad={nz(r.financials.total_variance)} />
              </div>
              <pre className="num mt-3 overflow-x-auto whitespace-pre-wrap rounded-md bg-slate-50 p-3 text-xs leading-relaxed text-ink-soft">{r.financials.working}</pre>
            </Card>
          )}

          <Card title="Supporting evidence" pad={false}>
            {r.evidence.length === 0 ? <p className="p-4 text-sm text-ink-soft">No evidence recorded.</p> : (
              <ul className="divide-y divide-line text-sm">{r.evidence.map((e, i) => <li key={i} className="flex gap-3 px-4 py-2"><span className="w-40 shrink-0 text-ink-soft">{humanize(e.source)}</span><span>{e.detail}</span></li>)}</ul>
            )}
          </Card>

          <div className="grid gap-4 md:grid-cols-2">
            <Card title="Invoice details"><KeyValue items={[
              ['Invoice number', inv.invoice_number], ['Invoice date', fmtDate(inv.invoice_date)], ['Due date', fmtDate(inv.due_date)],
              ['Payment terms', inv.payment_terms], ['Freight', inr(inv.freight)], ['Stated total', inr(inv.stated_total)],
              ['Customer', r.customer?.customer_name ?? inv.customer_id], ['Region', r.customer ? `${r.customer.city ?? ''}${r.customer.region ? `, ${r.customer.region}` : ''}` : '—'],
            ]} /></Card>
            <Card title="Purchase order details">
              {r.purchase_order ? (
                <>
                  <KeyValue items={[['PO number', r.purchase_order.po_number], ['Terms', r.purchase_order.terms ?? '—'], ['Freight included in price', r.purchase_order.freight_included ? 'Yes' : 'No']]} />
                  <ul className="mt-3 space-y-1 border-t border-line pt-3 text-xs text-ink-soft">{r.purchase_order.lines.map((l) => <li key={l.po_line_id} className="num">{l.description}: {num(l.quantity)} {l.unit} @ {inr(l.unit_price)}{l.total_invoiced_quantity ? ` · ${num(l.total_invoiced_quantity)} invoiced in total` : ''}</li>)}</ul>
                </>
              ) : <p className="text-sm text-ink-soft">No purchase order found for {inv.po_number}.</p>}
            </Card>
            <Card title="Shipment details">
              {r.shipment ? (
                <>
                  <KeyValue items={[['Shipment', r.shipment.shipment_id], ['PO', r.shipment.po_number ?? '—']]} />
                  <ul className="mt-3 space-y-1 border-t border-line pt-3 text-xs text-ink-soft">{r.shipment.lines.map((l) => <li key={l.po_line_id} className="num">{l.po_line_id}: {num(l.quantity)} shipped</li>)}</ul>
                </>
              ) : <p className="flex items-center gap-2 text-sm text-red-700"><AlertCircle className="h-4 w-4" />No shipment record found.</p>}
            </Card>
            <Card title="Acceptance certificate">
              {r.acceptance ? (
                <div className="space-y-2 text-sm">
                  <KeyValue items={[['Certificate', r.acceptance.acceptance_id], ['Received', r.acceptance.received ? 'Yes' : 'No'], ['Signed', r.acceptance.signed ? 'Yes' : 'No']]} />
                  {!(r.acceptance.received && r.acceptance.signed) && <p className="flex items-center gap-2 text-red-700"><ShieldAlert className="h-4 w-4" />Certificate is missing or unsigned.</p>}
                </div>
              ) : <p className="flex items-center gap-2 text-sm text-red-700"><AlertCircle className="h-4 w-4" />No acceptance certificate on file.</p>}
            </Card>
          </div>
        </div>

        <aside className="lg:sticky lg:top-0 lg:self-start">
          <Card title="Owner review" className="border-brand-200">
            <div className="space-y-3 text-sm">
              <div className="flex items-center justify-between"><span className="text-ink-soft">Current status</span><StatusBadge value={r.status} /></div>
              {r.approval && <p className="rounded-md bg-teal-50 px-3 py-2 text-xs text-teal-900">Approved by {r.approval.owner_email} on {fmtDateTime(r.approval.created_at)}<br />Ref {r.approval.approval_id}</p>}
              {terminal ? <p className="text-ink-soft">This invoice is {r.status}. No further decision is needed.</p> : (
                <>
                  <p className="text-xs text-ink-soft">{r.release_allowed ? 'The invoice passed validation. Approving records your release decision.' : 'Release is blocked: only invoices that pass validation can be approved. You can reject it or re-run validation after the source data is corrected.'}</p>
                  <InvoiceDecisionActions invoiceId={invoiceId} canApprove={r.release_allowed} approveHint="Only invoices that PASS can be released" onDone={(m) => { setMsg(m); refetch() }} />
                </>
              )}
              <div className="border-t border-line pt-3">
                <Button className="w-full" onClick={rerun} loading={rerunning} disabled={demo || terminal} title={demo ? 'Disabled in demo mode' : undefined}><RefreshCw className="h-4 w-4" aria-hidden />Re-run validation</Button>
                {rerunErr && <p role="alert" className="mt-2 text-xs text-red-700">{rerunErr}</p>}
              </div>
              <p className="text-[11px] leading-snug text-ink-mute">AI agents cannot approve or reject. Only the signed-in owner can.</p>
            </div>
          </Card>
        </aside>
      </div>
    </>
  )
}

function Stat({ label, value, bad }: { label: string; value: string; bad?: boolean }) {
  return <div className={`rounded-md border px-3 py-2 ${bad ? 'border-red-200 bg-red-50' : 'border-line bg-slate-50'}`}><p className="text-xs text-ink-soft">{label}</p><p className={`num mt-0.5 text-base font-semibold ${bad ? 'text-red-700' : ''}`}>{value}</p></div>
}

function LineTable({ rows }: { rows: LineComparison[] }) {
  if (rows.length === 0) return <p className="p-4 text-sm text-ink-soft">No line comparison available.</p>
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[820px] text-sm">
        <thead><tr className="border-b border-line">
          <th className="th" rowSpan={2}>Item</th><th className="th text-center" colSpan={3}>Quantity</th><th className="th text-center" colSpan={2}>Unit price</th><th className="th text-right" rowSpan={2}>Amount variance</th><th className="th" rowSpan={2}>Result</th>
        </tr><tr className="border-b border-line"><th className="th text-right">PO</th><th className="th text-right">Invoiced</th><th className="th text-right">Shipped</th><th className="th text-right">PO</th><th className="th text-right">Invoiced</th></tr></thead>
        <tbody className="divide-y divide-line">
          {rows.map((l) => {
            const qBad = nz(l.quantity_variance) || l.invoiced_quantity !== l.po_quantity || l.invoiced_quantity !== l.shipped_quantity
            const pBad = nz(l.price_variance) || Number(l.invoiced_unit_price) !== Number(l.po_unit_price)
            const cell = (bad: boolean) => `td num text-right ${bad ? 'bg-red-50 font-semibold text-red-700' : ''}`
            return (
              <tr key={l.po_line_id} className={l.status === 'variance' ? 'bg-red-50/30' : ''}>
                <td className="td">{l.description}<span className="block text-xs text-ink-mute">{l.po_line_id}</span></td>
                <td className="td num text-right">{num(l.po_quantity)}</td>
                <td className={cell(qBad)}>{num(l.invoiced_quantity)}</td>
                <td className="td num text-right">{num(l.shipped_quantity)}</td>
                <td className="td num text-right">{inr(l.po_unit_price)}</td>
                <td className={cell(pBad)}>{inr(l.invoiced_unit_price)}</td>
                <td className={cell(nz(l.line_amount_variance))}>{inr(l.line_amount_variance)}{nz(l.quantity_variance) ? <span className="block text-xs font-normal">Qty over by {num(l.quantity_variance)}</span> : null}</td>
                <td className="td">{l.status === 'match' ? <Badge tone="green">Match</Badge> : <Badge tone="red">Variance</Badge>}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
