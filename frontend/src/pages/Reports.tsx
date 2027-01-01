import { useEffect, useState } from 'react'
import { Printer } from 'lucide-react'
import type { EvaluationReport } from '../api/types'
import { Button, Card, EmptyState, KpiCard, PageHeader } from '../components/ui'
import { fmtDateTime, humanize, pct } from '../lib/format'

export function Reports() {
  const [report, setReport] = useState<EvaluationReport | null | undefined>(undefined)
  useEffect(() => {
    fetch('/reports/evaluation_report.json').then((r) => (r.ok ? r.json() : null)).then((j) => setReport(j as EvaluationReport | null)).catch(() => setReport(null))
  }, [])
  if (report === undefined) return <div className="h-40 animate-pulse rounded-xl bg-slate-100" />
  if (!report?.prebill) return <><PageHeader title="Reports" /><EmptyState title="No evaluation report found" hint="Run `python -m scripts.evaluate_all` and copy reports/evaluation_report.json to frontend/public/reports/." /></>
  const p = report.prebill, c = report.collections
  return (
    <>
      <PageHeader title="Reports" subtitle={`Evaluation against ground-truth labels. Generated ${fmtDateTime(report.generated_at)}. Engine: ${report.engine ?? '—'}.`}
        actions={<Button onClick={() => window.print()}><Printer className="h-4 w-4" aria-hidden />Print</Button>} />
      <h2 className="mb-2">Pre-Bill validation</h2>
      <div className="mb-5 grid grid-cols-2 gap-3 lg:grid-cols-4">
        <KpiCard label="Defect detection rate" value={pct(p.defect_detection_rate)} hint={`${p.detected_instances}/${p.labelled_defect_instances} labelled defects`} accent="green" />
        <KpiCard label="False-flag rate" value={pct(p.false_flag_rate)} hint={`${p.falsely_flagged_clean_invoices}/${p.clean_invoices} clean invoices flagged`} accent="amber" />
        <KpiCard label="Variance accuracy" value={pct(p.variance_accuracy)} hint={`${p.variance_checked} amounts checked`} />
        <KpiCard label="Invoices evaluated" value={p.invoices_evaluated} />
      </div>
      {p.per_defect && <Card title="Detection by defect type" className="mb-5" pad={false}>
        <table className="w-full"><thead><tr className="border-b border-line"><th className="th">Defect</th><th className="th text-right">Labelled</th><th className="th text-right">Detected</th></tr></thead>
          <tbody className="divide-y divide-line">{Object.entries(p.per_defect).map(([k, v]) => <tr key={k}><td className="td">{humanize(k)}</td><td className="td num text-right">{v.labelled}</td><td className="td num text-right">{v.detected}</td></tr>)}</tbody></table></Card>}
      {c && <>
        <h2 className="mb-2">Collections</h2>
        <div className="mb-5 grid grid-cols-2 gap-3 lg:grid-cols-4">
          <KpiCard label="Ageing accuracy" value={pct(c.ageing?.accuracy)} hint={`${c.ageing?.all_fields_correct}/${c.ageing?.invoices} invoices`} />
          <KpiCard label="DSO accuracy" value={pct(c.dso?.accuracy)} hint={`${c.dso?.correct_within_0_01}/${c.dso?.customers} customers`} />
          <KpiCard label="Reply classification" value={pct(c.reply_classification?.accuracy)} hint={`${c.reply_classification?.category_correct}/${c.reply_classification?.replies} replies`} />
          <KpiCard label="Promise-date extraction" value={pct(c.reply_classification?.promise_date_accuracy)} />
        </div>
      </>}
      <Card title="Cost per invoice" className="mb-5"><ul className="list-disc space-y-1 pl-5 text-sm">{Object.entries(report.cost_per_invoice ?? {}).map(([k, v]) => <li key={k}><b>{humanize(k)}:</b> {v}</li>)}</ul></Card>
      <Card title="Notes and limits"><ul className="list-disc space-y-1 pl-5 text-sm text-ink-soft">{(report.notes ?? []).map((n) => <li key={n}>{n}</li>)}</ul></Card>
    </>
  )
}
