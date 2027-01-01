import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { Button } from './Button'

export interface ConfirmDialogProps {
  open: boolean
  title: string
  description?: ReactNode
  confirmLabel: string
  variant?: 'primary' | 'danger' | 'success'
  withNote?: boolean
  noteLabel?: string
  busy?: boolean
  error?: string | null
  onConfirm: (note: string) => void
  onCancel: () => void
}

export function ConfirmDialog({ open, title, description, confirmLabel, variant = 'primary', withNote, noteLabel = 'Note (optional)', busy, error, onConfirm, onCancel }: ConfirmDialogProps) {
  const [note, setNote] = useState('')
  const id = useId()
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => { if (open) { setNote(''); setTimeout(() => ref.current?.querySelector<HTMLElement>('textarea,button')?.focus(), 0) } }, [open])
  useEffect(() => {
    if (!open) return
    const h = (e: KeyboardEvent) => { if (e.key === 'Escape' && !busy) onCancel() }
    window.addEventListener('keydown', h)
    return () => window.removeEventListener('keydown', h)
  }, [open, busy, onCancel])
  if (!open) return null
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-navy-950/50 p-4" onMouseDown={(e) => { if (e.target === e.currentTarget && !busy) onCancel() }}>
      <div ref={ref} role="dialog" aria-modal="true" aria-labelledby={`${id}-t`} className="w-full max-w-md rounded-lg bg-white shadow-pop">
        <div className="p-5">
          <h2 id={`${id}-t`} className="text-base">{title}</h2>
          {description && <div className="mt-2 text-sm text-ink-soft">{description}</div>}
          {withNote && (
            <label className="mt-4 block text-sm">
              <span className="text-ink-soft">{noteLabel}</span>
              <textarea className="field mt-1 h-20 w-full resize-none py-2" value={note} onChange={(e) => setNote(e.target.value)} />
            </label>
          )}
          {error && <p role="alert" className="mt-3 rounded bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p>}
        </div>
        <div className="flex justify-end gap-2 rounded-b-lg border-t border-line bg-slate-50 px-5 py-3">
          <Button onClick={onCancel} disabled={busy}>Cancel</Button>
          <Button variant={variant} loading={busy} onClick={() => onConfirm(note.trim())}>{confirmLabel}</Button>
        </div>
      </div>
    </div>
  )
}
