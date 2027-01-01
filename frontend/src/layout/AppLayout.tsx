import { PRODUCT_NAME } from '../config/brand'
import { useState } from 'react'
import { NavLink, Outlet, useNavigate } from 'react-router-dom'
import { BarChart3, CheckSquare, ClipboardCheck, FileText, LayoutDashboard, LogOut, Mail, Menu, ScrollText, Search, Settings, ShieldCheck, Users, Wallet, X } from 'lucide-react'
import { useAuth } from '../auth/AuthContext'
import { useQuery } from '../api/hooks'
import type { DashboardSummary } from '../api/types'
import { fmtDate } from '../lib/format'

const NAV = [
  { to: '/', label: 'Overview', icon: LayoutDashboard, end: true },
  { to: '/prebill', label: 'Pre-Bill Validation', icon: ClipboardCheck },
  { to: '/collections', label: 'Collections', icon: Wallet },
  { to: '/replies', label: 'Customer Replies', icon: Mail },
  { to: '/approvals', label: 'Approvals', icon: CheckSquare },
  { to: '/invoices', label: 'Invoice Management', icon: FileText },
  { to: '/customers', label: 'Customers', icon: Users },
  { to: '/audit', label: 'Audit Logs', icon: ScrollText },
  { to: '/reports', label: 'Reports', icon: BarChart3 },
  { to: '/quality', label: 'Quality', icon: ShieldCheck },
  { to: '/settings', label: 'Settings', icon: Settings },
]

export function AppLayout() {
  const { email, demo, logout } = useAuth()
  const [open, setOpen] = useState(false)
  const [q, setQ] = useState('')
  const nav = useNavigate()
  const { data } = useQuery<DashboardSummary>('/dashboard/summary')

  const sidebar = (
    <nav aria-label="Main" className="flex h-full flex-col">
      <div className="flex items-center gap-2.5 px-5 py-5">
        <span className="flex h-8 w-8 items-center justify-center rounded-md bg-brand-500"><ShieldCheck className="h-5 w-5 text-white" aria-hidden /></span>
        <div className="leading-tight">
          <p className="text-[15px] font-semibold text-white">{PRODUCT_NAME}</p>
          <p className="text-[11px] text-slate-400">Order-to-Cash control</p>
        </div>
      </div>
      <ul className="flex-1 space-y-0.5 overflow-y-auto px-3 pb-4">
        {NAV.map(({ to, label, icon: Icon, end }) => (
          <li key={to}>
            <NavLink to={to} end={end} onClick={() => setOpen(false)}
              className={({ isActive }) => `flex items-center gap-3 rounded-md px-3 py-2 text-sm transition-colors ${isActive ? 'bg-navy-700 font-medium text-white shadow-[inset_3px_0_0_#4F8DF0]' : 'text-slate-300 hover:bg-navy-800 hover:text-white'}`}>
              <Icon className="h-[18px] w-[18px] shrink-0" aria-hidden />{label}
            </NavLink>
          </li>
        ))}
      </ul>
      <div className="border-t border-navy-700 px-5 py-3 text-[11px] leading-snug text-slate-400">
        AI agents prepare and recommend. Only the signed-in owner approves or sends.
      </div>
    </nav>
  )

  return (
    <div className="flex h-full flex-col">
      {demo && (
        <div role="status" className="no-print z-40 flex items-center justify-center gap-2 bg-amber-400 px-4 py-1.5 text-center text-sm font-semibold text-amber-950">
          DEMO DATA — not live backend data
        </div>
      )}
      <div className="flex min-h-0 flex-1">
        <aside className="hidden w-60 shrink-0 bg-navy-900 lg:block">{sidebar}</aside>
        {open && (
          <div className="fixed inset-0 z-50 lg:hidden">
            <div className="absolute inset-0 bg-navy-950/60" onClick={() => setOpen(false)} />
            <aside className="relative h-full w-64 bg-navy-900">
              <button aria-label="Close menu" className="absolute right-3 top-4 text-slate-300" onClick={() => setOpen(false)}><X className="h-5 w-5" /></button>
              {sidebar}
            </aside>
          </div>
        )}
        <div className="flex min-w-0 flex-1 flex-col">
          <header className="flex items-center gap-3 border-b border-line bg-white px-4 py-2.5 lg:px-6">
            <button aria-label="Open menu" className="rounded p-1.5 text-ink-soft hover:bg-slate-100 lg:hidden" onClick={() => setOpen(true)}><Menu className="h-5 w-5" /></button>
            <form className="relative max-w-md flex-1" role="search" onSubmit={(e) => { e.preventDefault(); if (q.trim()) nav(`/invoices?q=${encodeURIComponent(q.trim())}`) }}>
              <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-ink-mute" aria-hidden />
              <input aria-label="Search invoices, customers or PO numbers" className="field w-full pl-8" placeholder="Search invoice, customer or PO…" value={q} onChange={(e) => setQ(e.target.value)} />
            </form>
            <div className="ml-auto flex items-center gap-4 text-sm">
              <div className="hidden text-right leading-tight md:block">
                <p className="text-[11px] text-ink-mute">Data as of</p>
                <p className="num font-medium">{data ? fmtDate(data.as_of_date) : '—'}</p>
              </div>
              <div className="hidden text-right leading-tight sm:block">
                <p className="text-[11px] text-ink-mute">Signed in as owner</p>
                <p className="max-w-[200px] truncate font-medium" title={email ?? ''}>{email}</p>
              </div>
              <button onClick={logout} className="flex items-center gap-1.5 rounded-md border border-slate-300 px-2.5 py-1.5 text-sm text-ink-soft hover:bg-slate-50"><LogOut className="h-4 w-4" aria-hidden />Log out</button>
            </div>
          </header>
          <main className="min-h-0 flex-1 overflow-y-auto px-4 py-6 lg:px-8">
            <div className="mx-auto max-w-[1360px]"><Outlet /></div>
          </main>
        </div>
      </div>
    </div>
  )
}
