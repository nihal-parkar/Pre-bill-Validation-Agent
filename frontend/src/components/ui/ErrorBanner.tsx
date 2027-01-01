import { AlertTriangle } from 'lucide-react'
import { Button } from './Button'

export function ErrorBanner({ error, onRetry, title = 'Could not load this data' }: { error: { message: string; status?: number } | string; onRetry?: () => void; title?: string }) {
  const msg = typeof error === 'string' ? error : error.message
  return (
    <div role="alert" className="flex items-start gap-3 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">
      <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
      <div className="min-w-0 flex-1">
        <p className="font-medium">{title}</p>
        <p className="mt-0.5 break-words text-red-700">{msg}</p>
      </div>
      {onRetry && <Button size="sm" onClick={onRetry}>Retry</Button>}
    </div>
  )
}
