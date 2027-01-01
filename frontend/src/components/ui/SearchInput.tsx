import { useEffect, useState } from 'react'
import { Search } from 'lucide-react'

/** Debounced search box. */
export function SearchInput({ value, onChange, placeholder = 'Search', delay = 300, className = '' }: { value: string; onChange: (v: string) => void; placeholder?: string; delay?: number; className?: string }) {
  const [local, setLocal] = useState(value)
  useEffect(() => setLocal(value), [value])
  useEffect(() => {
    if (local === value) return
    const t = setTimeout(() => onChange(local), delay)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [local])
  return (
    <div className={`relative ${className}`}>
      <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-ink-mute" aria-hidden />
      <input type="search" aria-label={placeholder} className="field w-full pl-8" placeholder={placeholder} value={local} onChange={(e) => setLocal(e.target.value)} />
    </div>
  )
}
