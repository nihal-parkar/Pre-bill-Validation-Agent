import { useCallback, useEffect, useRef, useState } from 'react'
import { get, post, ApiError } from './client'

export interface QueryState<T> { data: T | null; loading: boolean; error: ApiError | null; refetch: () => void }

type Query = Record<string, string | number | boolean | null | undefined>

/** Small useQuery-style hook: GET `path` with `query`; pass path=null to skip. */
export function useQuery<T>(path: string | null, query?: Query): QueryState<T> {
  const [data, setData] = useState<T | null>(null)
  const [loading, setLoading] = useState<boolean>(path !== null)
  const [error, setError] = useState<ApiError | null>(null)
  const [tick, setTick] = useState(0)
  const key = path === null ? null : path + '?' + JSON.stringify(query ?? {})
  const queryRef = useRef(query)
  queryRef.current = query

  useEffect(() => {
    if (key === null || path === null) { setLoading(false); return }
    const ctl = new AbortController()
    setLoading(true)
    setError(null)
    get<T>(path, queryRef.current, ctl.signal)
      .then((d) => { if (!ctl.signal.aborted) { setData(d); setLoading(false) } })
      .catch((e: unknown) => {
        if (ctl.signal.aborted || (e as Error).name === 'AbortError') return
        setError(e instanceof ApiError ? e : new ApiError(String((e as Error).message ?? e), 0))
        setLoading(false)
      })
    return () => ctl.abort()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, tick])

  const refetch = useCallback(() => setTick((t) => t + 1), [])
  return { data, loading, error, refetch }
}

/** POST helper that tracks pending/error state. */
export function useMutation<TBody, TResult>(path: (b: TBody) => string) {
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<ApiError | null>(null)
  const run = useCallback(async (body: TBody, query?: Query): Promise<TResult> => {
    setPending(true); setError(null)
    try { return await post<TResult>(path(body), body, query) }
    catch (e) { const err = e instanceof ApiError ? e : new ApiError(String(e), 0); setError(err); throw err }
    finally { setPending(false) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  return { run, pending, error, reset: () => setError(null) }
}
