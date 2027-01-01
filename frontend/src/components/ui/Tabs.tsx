import type { ReactNode } from 'react'

export interface TabDef { id: string; label: string; count?: number | null; icon?: ReactNode }
export function Tabs({ tabs, value, onChange }: { tabs: TabDef[]; value: string; onChange: (id: string) => void }) {
  return (
    <div role="tablist" className="no-print mb-4 flex gap-1 overflow-x-auto border-b border-line">
      {tabs.map((t) => {
        const active = t.id === value
        return (
          <button
            key={t.id} role="tab" aria-selected={active} type="button" onClick={() => onChange(t.id)}
            className={`-mb-px flex items-center gap-2 whitespace-nowrap border-b-2 px-3.5 py-2.5 text-sm font-medium transition-colors ${active ? 'border-brand-600 text-brand-700' : 'border-transparent text-ink-soft hover:text-ink'}`}
          >
            {t.label}
            {t.count !== undefined && t.count !== null && (
              <span className={`num rounded-full px-1.5 py-px text-xs ${active ? 'bg-brand-100 text-brand-700' : 'bg-slate-100 text-ink-soft'}`}>{t.count}</span>
            )}
          </button>
        )
      })}
    </div>
  )
}
