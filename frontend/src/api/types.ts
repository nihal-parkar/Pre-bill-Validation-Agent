// Types mirror docs/contracts/frontend_api.md. Money is always a string.
export type Money = string
export type Decision = 'PASS' | 'FLAG' | 'HOLD' | 'NEEDS_REVIEW'
export type Severity = 'none' | 'low' | 'medium' | 'high'
export type ReviewStatus = 'pending' | 'passed' | 'flagged' | 'held' | 'needs_review' | 'released' | 'rejected'
export type RiskLevel = 'low' | 'medium' | 'high'
export type NextAction = 'none' | 'reminder' | 'firm_reminder' | 'escalation' | 'call_task' | 'human_review'

export interface List<T> { items: T[]; limit?: number; offset?: number; count?: number }

export interface LoginResponse { token: string; owner_email: string; expires_at: number | string }
export interface Me { kind: string; identity: string; subject?: string; capabilities: string[]; roles?: string[]; scopes?: string[] }

export interface DashboardSummary {
  as_of_date: string
  data_source: string
  invoices: { total: number; passed: number; flagged: number; held: number; needs_review: number; pending: number; released: number }
  pending_approvals: { invoices: number; drafts: number }
  receivables: { total_outstanding: Money; overdue_amount: Money; dso_days: string; open_invoices: number; overdue_invoices: number; customers_with_balance?: number }
  ageing: { bucket: string; amount: Money; invoices: number }[]
  high_risk_customers: { customer_id: string; customer_name: string; risk_score: number; total_outstanding: Money }[]
  collection_performance: { collected_last_30d: Money; payments_last_30d: number; on_time_rate: number; promises_open: number; drafts_pending: number }
  recent_activity: { timestamp: string; actor: string; action: string; entity_type: string; entity_id: string }[]
  alerts: { severity: 'high' | 'medium' | 'low'; title: string; detail: string; entity_type: string; entity_id: string }[]
}

export interface PrebillItem {
  invoice_id: string; invoice_number: string; customer_id: string; customer_name: string; po_number: string
  amount: Money; currency: string; status: ReviewStatus; decision: Decision | null; severity: Severity | null
  validated_at: string | null; invoice_date: string; due_date: string
}
export interface PrebillList { items: PrebillItem[]; count: number; limit?: number; offset?: number }

export interface InvoiceLine { po_line_id: string; description: string; quantity: string; unit: string; unit_price: string; amount: Money; tax_rate: string; tax_amount: Money }
export interface LineComparison {
  description: string; po_line_id: string; po_quantity: string; invoiced_quantity: string; shipped_quantity: string
  po_unit_price: string; invoiced_unit_price: string; quantity_variance: string; price_variance: Money; line_amount_variance: Money
  status: 'match' | 'variance'
}
export interface Variance { code: string; description: string; expected: string; actual: string; amount: Money; severity: Severity; evidence: string[] }
export interface ModelAttemptMetadata {
  tier?: 'low' | 'high' | null
  deployment?: string | null
  outcome?: string | null
}
export interface ModelCallMetadata {
  provider?: string | null
  tier?: 'low' | 'high' | null
  deployment?: string | null
  escalated?: boolean | null
  attempts?: ModelAttemptMetadata[] | null
}
export interface ModelMetadata { calls?: ModelCallMetadata[] | null }
export interface Review {
  invoice: {
    invoice_id: string; customer_id: string; invoice_number: string; invoice_date: string; due_date: string; payment_terms: string
    po_number: string; freight: Money; stated_total: Money; shipment_id?: string; acceptance_id?: string; acceptance_received?: boolean
    currency: string; lines: InvoiceLine[]
  }
  customer: { customer_id: string; customer_name: string; region?: string; city?: string; country?: string; currency?: string; historical_avg_days_to_pay?: number } | null
  purchase_order: { po_number: string; terms?: string; freight_included?: number | boolean; lines: { po_line_id: string; description: string; quantity: string; unit: string; unit_price: string; tax_rate?: string; total_invoiced_quantity?: string }[] } | null
  shipment: { shipment_id: string; po_number?: string; lines: { po_line_id: string; quantity: string }[] } | null
  acceptance: { acceptance_id: string; signed: boolean; received: boolean; document_path?: string } | null
  status: ReviewStatus; decision: Decision | null; severity: Severity | null; confidence: number | null; engine: string | null; validated_at: string | null
  model_metadata?: ModelMetadata | null
  line_comparison: LineComparison[]; variances: Variance[]
  financials: { calculated_total: Money; stated_total: Money; total_variance: Money; working: string } | null
  explanation: string | null; recommended_correction: string | null
  evidence: { source: string; detail: string }[]
  approval: { approved: boolean; approval_id: string; owner_email: string; created_at: string } | null
  release_allowed: boolean
}

export interface Account {
  customer_id: string; customer_name: string; region: string; risk_level: RiskLevel; risk_score: number; priority_rank: number
  total_outstanding: Money; overdue_amount: Money; oldest_days_overdue: number; open_invoices: number; overdue_invoices: number
  dso_days: string; next_action: NextAction; next_action_reason: string; dispute_open: boolean; promise_date: string | null
  last_action?: string | null; last_action_date?: string | null
}
export interface CollectionsOverview {
  as_of_date: string
  totals: { total_outstanding: Money; overdue_amount: Money; dso_days: string; open_invoices: number; overdue_invoices: number; customers_with_balance?: number }
  ageing?: { bucket: string; amount: Money; invoices: number }[]
  accounts: Account[]
}
export interface OverdueInvoice {
  invoice_id: string; invoice_number: string; customer_id: string; customer_name: string; due_date: string; days_overdue: number
  ageing_bucket: string; amount_outstanding: Money; currency: string; next_action: NextAction; status?: string
}
export interface Reply {
  reply_id: string; customer_id: string; customer_name: string; invoice_id: string; received_date: string; subject: string; body: string
  category: 'promise_to_pay' | 'dispute' | 'already_paid' | 'query' | 'other'; promised_date: string | null; dispute_reason: string | null
  payment_verified: boolean | null; verification_note: string; recommended_action: string; classifier: string
  needs_human_review: boolean; processed?: boolean; summary?: string
}
export type DraftStatus = 'pending' | 'approved' | 'rejected' | 'sent'
export interface Draft {
  draft_id: string; customer_id: string; customer_name: string; invoice_ids: string[]; action: string; tone: string
  subject: string; body: string; to_email: string; status: DraftStatus; review_reason: string; created_at: string
  decided_by: string | null; decided_at: string | null
}
export interface CustomerAccount {
  account: Account
  invoices: OverdueInvoice[]
  payments: { payment_id: string; invoice_id: string; payment_date: string; amount_paid: Money }[]
  history: { history_id: string; invoice_id: string; action_type: string; action_date: string; note: string }[]
  replies: Reply[]; drafts: Draft[]
  state: { steps_taken?: string[]; promise_date?: string | null; dispute_open?: boolean; [k: string]: unknown }
}
export interface SweepResult { as_of_date: string; drafts_created: number; skipped_already_done: number; escalations: { customer_id: string; reason: string }[]; draft_ids: string[] }
export interface ProcessReplyResult { reply: Reply; state_changes: string[]; draft_id: string | null }
export interface ApprovalsPending { invoices: PrebillItem[]; drafts: Draft[] }
export interface ApprovalHistoryItem {
  type: 'invoice_release' | 'invoice_rejected' | 'draft_approved' | 'draft_rejected' | 'draft_sent'
  reference: string; entity_id: string; customer_id: string | null; decided_by: string; note: string; timestamp: string; reason: string
}
export interface Customer { customer_id: string; customer_name: string; region: string; city: string; country: string; currency: string; historical_avg_days_to_pay: number }
export interface AuditEvent {
  event_id: string; actor: string; action: string; entity_type: string; entity_id: string; created_at: string
  detail: { previous_status?: string; new_status?: string; approval_reference?: string; customer_id?: string; [k: string]: unknown }
}
export interface EvaluationReport {
  generated_at?: string; dataset?: string; engine?: string
  prebill?: {
    invoices_evaluated: number; labelled_defect_instances: number; detected_instances: number; defect_detection_rate: number
    per_defect?: Record<string, { labelled: number; detected: number }>
    clean_invoices: number; falsely_flagged_clean_invoices: number; false_flag_rate: number
    variance_accuracy: number; variance_checked: number; decision_counts?: Record<string, number>
    false_flag_examples?: [string, string[], string][]
  }
  collections?: {
    as_of_date?: string
    ageing?: { invoices: number; days_overdue_correct: number; bucket_correct: number; amount_correct: number; all_fields_correct: number; accuracy: number }
    dso?: { customers: number; correct_within_0_01: number; accuracy: number }
    reply_classification?: { replies: number; category_correct: number; accuracy: number; promise_date_correct: number; promise_dates: number; promise_date_accuracy: number; confusion?: Record<string, number> }
  }
  cost_per_invoice?: Record<string, string>
  notes?: string[]
}
