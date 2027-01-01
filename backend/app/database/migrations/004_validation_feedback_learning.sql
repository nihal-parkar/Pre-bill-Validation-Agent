-- Migration 004: owner feedback on validation results and the learning proposals built from it.
-- Feedback rows are never updated or deleted: they are the permanent history.
CREATE TABLE IF NOT EXISTS validation_feedback (
  feedback_id TEXT PRIMARY KEY,
  validation_id TEXT NOT NULL REFERENCES validation_results(validation_id),
  invoice_id TEXT NOT NULL REFERENCES invoices(invoice_id),
  feedback_type TEXT NOT NULL
    CHECK (feedback_type IN ('confirmed_discrepancy', 'false_positive', 'missed_issue')),
  rule_code TEXT NOT NULL,
  note TEXT,
  owner TEXT NOT NULL,
  created_at TEXT NOT NULL
);
-- One owner can give one answer of each type per rule per validation (blocks duplicates).
CREATE UNIQUE INDEX IF NOT EXISTS ux_feedback_once
  ON validation_feedback(validation_id, feedback_type, rule_code, owner);
CREATE INDEX IF NOT EXISTS idx_feedback_rule ON validation_feedback(rule_code);
CREATE INDEX IF NOT EXISTS idx_feedback_invoice ON validation_feedback(invoice_id);

CREATE TABLE IF NOT EXISTS learning_proposals (
  proposal_id TEXT PRIMARY KEY,
  fingerprint TEXT NOT NULL,            -- hash of the evidence; stops the same proposal twice
  kind TEXT NOT NULL CHECK (kind IN ('evaluation_example', 'rule_review')),
  rule_code TEXT NOT NULL,
  title TEXT NOT NULL,
  rationale TEXT NOT NULL,
  weakens_validation INTEGER NOT NULL DEFAULT 0,
  evidence_json TEXT NOT NULL,          -- ids and counts only, no customer data
  evaluation_json TEXT,
  evaluation_status TEXT NOT NULL DEFAULT 'not_run'
    CHECK (evaluation_status IN ('not_run', 'passed', 'failed')),
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending', 'approved', 'rejected')),
  proposed_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  decided_by TEXT,
  decided_at TEXT,
  decision_note TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_learning_fingerprint ON learning_proposals(fingerprint);
CREATE INDEX IF NOT EXISTS idx_learning_status ON learning_proposals(status);
