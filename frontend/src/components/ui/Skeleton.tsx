export function Skeleton({ className = '' }: { className?: string }) {
  return <div className={`skeleton rounded ${className}`} aria-hidden />
}
export function TableSkeleton({ rows = 8, cols = 6 }: { rows?: number; cols?: number }) {
  return (
    <div role="status" aria-label="Loading" className="space-y-2 p-4">
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} className="grid gap-3" style={{ gridTemplateColumns: `repeat(${cols}, minmax(0,1fr))` }}>
          {Array.from({ length: cols }).map((__, j) => <Skeleton key={j} className="h-5" />)}
        </div>
      ))}
    </div>
  )
}
export function CardsSkeleton({ n = 4 }: { n?: number }) {
  return (
    <div role="status" aria-label="Loading" className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
      {Array.from({ length: n }).map((_, i) => <Skeleton key={i} className="h-[92px]" />)}
    </div>
  )
}
