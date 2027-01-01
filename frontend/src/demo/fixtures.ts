// DEMO FIXTURES — invented sample data used only when the user chooses "Explore demo data" on the login screen.
// Nothing here comes from the backend, and demo mode disables every approve/reject/send action.
import type { Account, ApprovalHistoryItem, AuditEvent, Customer, DashboardSummary, Draft, PrebillItem, Reply, Review } from '../api/types'

export const DEMO_AS_OF = '2026-05-10'
export const customers: Customer[] = [
  { customer_id: 'DEMO-C1', customer_name: 'Demo Industries Ltd', region: 'West', city: 'Mumbai', country: 'India', currency: 'INR', historical_avg_days_to_pay: 41 },
  { customer_id: 'DEMO-C2', customer_name: 'Sample Traders Pvt Ltd', region: 'South', city: 'Chennai', country: 'India', currency: 'INR', historical_avg_days_to_pay: 58 },
]
export const accounts: Account[] = [
  { customer_id: 'DEMO-C1', customer_name: 'Demo Industries Ltd', region: 'West', risk_level: 'high', risk_score: 78, priority_rank: 1, total_outstanding: '1250000.00', overdue_amount: '900000.00', oldest_days_overdue: 72, open_invoices: 3, overdue_invoices: 2, dso_days: '63.2', next_action: 'escalation', next_action_reason: 'Two reminders already sent; 72 days overdue', dispute_open: false, promise_date: null },
  { customer_id: 'DEMO-C2', customer_name: 'Sample Traders Pvt Ltd', region: 'South', risk_level: 'low', risk_score: 22, priority_rank: 2, total_outstanding: '300000.00', overdue_amount: '100000.00', oldest_days_overdue: 12, open_invoices: 1, overdue_invoices: 1, dso_days: '38.0', next_action: 'reminder', next_action_reason: 'First reminder due', dispute_open: false, promise_date: null },
]
export const ageing = [
  { bucket: 'current', amount: '550000.00', invoices: 2 }, { bucket: '1-30', amount: '100000.00', invoices: 1 },
  { bucket: '31-60', amount: '0.00', invoices: 0 }, { bucket: '61-90', amount: '900000.00', invoices: 2 }, { bucket: '90+', amount: '0.00', invoices: 0 },
]
export const prebill: PrebillItem[] = [
  { invoice_id: 'DEMO-INV-1', invoice_number: 'DEMO-0001', customer_id: 'DEMO-C1', customer_name: 'Demo Industries Ltd', po_number: 'DEMO-PO-1', amount: '118000.00', currency: 'INR', status: 'held', decision: 'HOLD', severity: 'high', validated_at: '2026-05-10T09:00:00Z', invoice_date: '2026-05-01', due_date: '2026-06-15' },
  { invoice_id: 'DEMO-INV-2', invoice_number: 'DEMO-0002', customer_id: 'DEMO-C2', customer_name: 'Sample Traders Pvt Ltd', po_number: 'DEMO-PO-2', amount: '59000.00', currency: 'INR', status: 'passed', decision: 'PASS', severity: 'none', validated_at: '2026-05-10T09:00:00Z', invoice_date: '2026-05-02', due_date: '2026-06-16' },
]
export const summary: DashboardSummary = {
  as_of_date: DEMO_AS_OF, data_source: 'demo fixtures (not live)',
  invoices: { total: 2, passed: 1, flagged: 0, held: 1, needs_review: 0, pending: 0, released: 0 },
  pending_approvals: { invoices: 1, drafts: 1 },
  receivables: { total_outstanding: '1550000.00', overdue_amount: '1000000.00', dso_days: '55.4', open_invoices: 4, overdue_invoices: 3, customers_with_balance: 2 },
  ageing, high_risk_customers: [{ customer_id: 'DEMO-C1', customer_name: 'Demo Industries Ltd', risk_score: 78, total_outstanding: '1250000.00' }],
  collection_performance: { collected_last_30d: '200000.00', payments_last_30d: 2, on_time_rate: 0.5, promises_open: 0, drafts_pending: 1 },
  recent_activity: [], alerts: [{ severity: 'high', title: 'Demo alert', detail: 'Sample held invoice', entity_type: 'invoice', entity_id: 'DEMO-INV-1' }],
}
export const drafts: Draft[] = [{ draft_id: 'DEMO-D1', customer_id: 'DEMO-C2', customer_name: 'Sample Traders Pvt Ltd', invoice_ids: ['DEMO-INV-3'], action: 'reminder', tone: 'polite', subject: 'Payment reminder (demo)', body: 'Dear team, this is a sample reminder.', to_email: 'test-inbox@example.test', status: 'pending', review_reason: 'Demo draft', created_at: '2026-05-10T09:00:00Z', decided_by: null, decided_at: null }]
export const replies: Reply[] = [{ reply_id: 'DEMO-R1', customer_id: 'DEMO-C1', customer_name: 'Demo Industries Ltd', invoice_id: 'DEMO-INV-3', received_date: '2026-05-09', subject: 'Re: reminder', body: 'We will pay by 20 May.', category: 'promise_to_pay', promised_date: '2026-05-20', dispute_reason: null, payment_verified: null, verification_note: '', recommended_action: 'track_promise_and_wait', classifier: 'demo', needs_human_review: false, processed: false }]
export const history: ApprovalHistoryItem[] = []
export const audit: AuditEvent[] = [{ event_id: 'DEMO-A1', actor: 'prebill_agent', action: 'validate_invoice', entity_type: 'invoice', entity_id: 'DEMO-INV-1', created_at: '2026-05-10T09:00:00Z', detail: { previous_status: 'pending', new_status: 'held' } }]
export const review = (id: string): Review => ({
  invoice: { invoice_id: id, customer_id: 'DEMO-C1', invoice_number: 'DEMO-0001', invoice_date: '2026-05-01', due_date: '2026-06-15', payment_terms: 'Net 45', po_number: 'DEMO-PO-1', freight: '0.00', stated_total: '118000.00', currency: 'INR', lines: [] },
  customer: customers[0], purchase_order: null, shipment: null, acceptance: null,
  status: 'held', decision: 'HOLD', severity: 'high', confidence: null, engine: 'demo', validated_at: null, line_comparison: [],
  variances: [{ code: 'demo_variance', description: 'Sample variance (demo data)', expected: '100000.00', actual: '118000.00', amount: '18000.00', severity: 'high', evidence: [] }],
  financials: null, explanation: 'Demo data only.', recommended_correction: null, evidence: [], approval: null, release_allowed: false,
})
