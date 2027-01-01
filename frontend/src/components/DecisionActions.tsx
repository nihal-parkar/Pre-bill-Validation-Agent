import { useState } from 'react'
import { CheckCircle2, XCircle } from 'lucide-react'
import { Button } from './ui/Button'
import { ConfirmDialog } from './ui/ConfirmDialog'
import { post } from '../api/client'
import { useAuth } from '../auth/AuthContext'

/** Owner-only approve-release / reject controls for a pre-bill invoice, each behind a confirmation dialog. */
export function InvoiceDecisionActions({ invoiceId, canApprove, canReject = true, approveHint, onDone, size = 'md' }: {
  invoiceId: string; canApprove: boolean; canReject?: boolean; approveHint?: string; onDone: (msg: string) => void; size?: 'sm' | 'md'
}) {
  const { demo } = useAuth()
  const [dlg, setDlg] = useState<'approve' | 'reject' | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function confirm(note: string) {
    setBusy(true); setError(null)
    try {
      if (dlg === 'approve') { await post(`/invoices/${invoiceId}/approvals`, { note }); onDone(`${invoiceId} approved for release.`) }
      else { await post(`/invoices/${invoiceId}/reject`, { note }); onDone(`${invoiceId} rejected.`) }
      setDlg(null)
    } catch (e) { setError((e as Error).message) } finally { setBusy(false) }
  }
  const demoTip = demo ? 'Disabled in demo mode' : undefined
  return (
    <>
      <div className="flex flex-wrap items-center gap-2">
        <Button size={size} variant="success" disabled={demo || !canApprove} title={demoTip ?? (!canApprove ? approveHint : undefined)} onClick={() => { setError(null); setDlg('approve') }}><CheckCircle2 className="h-4 w-4" aria-hidden />Approve release</Button>
        <Button size={size} variant="danger" disabled={demo || !canReject} title={demoTip} onClick={() => { setError(null); setDlg('reject') }}><XCircle className="h-4 w-4" aria-hidden />Reject</Button>
      </div>
      <ConfirmDialog
        open={dlg !== null} busy={busy} error={error} withNote
        variant={dlg === 'approve' ? 'success' : 'danger'}
        title={dlg === 'approve' ? `Approve release of ${invoiceId}?` : `Reject ${invoiceId}?`}
        description={dlg === 'approve' ? 'This records your approval so the invoice can be released to the customer. The action is written to the audit log under your name.' : 'The invoice will be marked rejected and will not be released. The action is written to the audit log under your name.'}
        confirmLabel={dlg === 'approve' ? 'Approve release' : 'Reject invoice'}
        onConfirm={confirm} onCancel={() => setDlg(null)}
      />
    </>
  )
}
