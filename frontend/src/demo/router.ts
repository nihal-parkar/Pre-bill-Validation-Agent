import * as f from './fixtures'

type Query = Record<string, string | number | boolean | null | undefined> | undefined

/** Serves read-only demo fixtures. Any write is refused: demo mode can never approve, reject or send. */
export async function demoRequest<T>(method: string, path: string, query?: Query): Promise<T> {
  if (method !== 'GET') throw Object.assign(new Error('Disabled in demo mode.'), { status: 403 })
  const list = <X,>(items: X[]) => ({ items, count: items.length, limit: 500, offset: 0 })
  let out: unknown
  if (path === '/me') out = { kind: 'demo', identity: 'demo-viewer (read-only)', capabilities: ['read'] }
  else if (path === '/dashboard/summary') out = f.summary
  else if (path === '/prebill/invoices') out = list(query?.status ? f.prebill.filter((i) => i.status === query.status) : f.prebill)
  else if (path.startsWith('/prebill/invoices/')) out = f.review(path.split('/')[3])
  else if (path === '/collections/overview') out = { as_of_date: f.DEMO_AS_OF, totals: f.summary.receivables, ageing: f.ageing, accounts: f.accounts }
  else if (path === '/collections/overdue-invoices') out = list([])
  else if (path.startsWith('/collections/customers/')) {
    const id = path.split('/')[3]
    const account = f.accounts.find((a) => a.customer_id === id) ?? f.accounts[0]
    out = { account, invoices: [], payments: [], history: [], replies: f.replies.filter((r) => r.customer_id === id), drafts: f.drafts.filter((d) => d.customer_id === id), state: {} }
  }
  else if (path === '/replies') out = list(f.replies)
  else if (path === '/approvals/pending') out = { invoices: f.prebill.filter((i) => i.status === 'passed'), drafts: f.drafts }
  else if (path === '/approvals/history') out = list(f.history)
  else if (path === '/customers') out = list(f.customers)
  else if (path === '/audit') out = list(f.audit)
  else throw Object.assign(new Error(`No demo data for ${path}`), { status: 404 })
  return out as T
}
