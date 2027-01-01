import { PRODUCT_NAME } from '../config/brand'
import { useState, type FormEvent } from 'react'
import { Navigate, useLocation, useNavigate } from 'react-router-dom'
import { ShieldCheck } from 'lucide-react'
import { useAuth } from '../auth/AuthContext'
import { Button } from '../components/ui/Button'
import { ErrorBanner } from '../components/ui/ErrorBanner'

export function Login() {
  const { authenticated, login, startDemo, sessionExpired } = useAuth()
  const nav = useNavigate()
  const loc = useLocation()
  const from = (loc.state as { from?: string } | null)?.from ?? '/'
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  if (authenticated) return <Navigate to={from} replace />

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true); setError(null)
    try { await login(email.trim(), password); nav(from, { replace: true }) }
    catch (err) { setError((err as Error).message) }
    finally { setBusy(false) }
  }

  return (
    <div className="flex min-h-full flex-col bg-navy-900 lg:flex-row">
      <div className="flex flex-1 flex-col justify-center px-8 py-12 text-white lg:px-16">
        <div className="mb-8 flex items-center gap-3">
          <span className="flex h-11 w-11 items-center justify-center rounded-lg bg-brand-500"><ShieldCheck className="h-6 w-6" aria-hidden /></span>
          <span className="text-2xl font-semibold tracking-tight">{PRODUCT_NAME}</span>
        </div>
        <h1 className="max-w-md text-[32px] font-semibold leading-tight">Catch billing errors before the invoice leaves, and collect what is already due.</h1>
        <ul className="mt-6 max-w-md space-y-2 text-[15px] text-slate-300">
          <li>Pre-bill checks compare each invoice with its PO, shipment and acceptance certificate.</li>
          <li>Collections agents draft reminders and classify replies.</li>
          <li>Nothing is released or sent without the owner&apos;s approval.</li>
        </ul>
      </div>
      <div className="flex items-center justify-center bg-white px-6 py-12 lg:w-[460px]">
        <form onSubmit={submit} className="w-full max-w-sm space-y-4" aria-label="Owner sign in">
          <div>
            <h2 className="text-xl">Owner sign in</h2>
            <p className="mt-1 text-sm text-ink-soft">Use the owner account configured on the backend.</p>
          </div>
          {sessionExpired && <div role="status" className="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-900">Your session ended. Sign in again to continue.</div>}
          {error && <ErrorBanner title="Sign in failed" error={error} />}
          <label className="block text-sm">
            <span className="text-ink-soft">Email</span>
            <input className="field mt-1 w-full" type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} />
          </label>
          <label className="block text-sm">
            <span className="text-ink-soft">Password</span>
            <input className="field mt-1 w-full" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
          </label>
          <Button type="submit" variant="primary" loading={busy} className="w-full">Sign in</Button>
          <div className="border-t border-line pt-4">
            <p className="mb-2 text-xs text-ink-soft">No backend running? Browse a small set of fixture data. Approvals and sends are disabled in demo mode.</p>
            <Button className="w-full" onClick={() => { startDemo(); nav('/', { replace: true }) }}>Use demo data</Button>
          </div>
        </form>
      </div>
    </div>
  )
}
