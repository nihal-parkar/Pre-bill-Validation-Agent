-- Migration 005: continuous learning (predictions, owner-verified outcomes, token usage, datasets, model registry).
-- Additive only: nothing here changes or deletes existing tables or rows.
CREATE TABLE IF NOT EXISTS invoice_model_versions (
  model_version_id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('rules', 'llm_prompt', 'fine_tuned')),
  provider TEXT NOT NULL DEFAULT 'none',
  deployment TEXT,
  prompt_version TEXT,
  rules_version TEXT,
  training_dataset_id TEXT,
  status TEXT NOT NULL DEFAULT 'candidate'
    CHECK (status IN ('candidate', 'active', 'retired', 'rejected')),
  replaced_model_version_id TEXT,
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL,
  decided_by TEXT,
  decided_at TEXT,
  decision_note TEXT
);
CREATE INDEX IF NOT EXISTS idx_model_versions_status ON invoice_model_versions(status);

CREATE TABLE IF NOT EXISTS invoice_model_predictions (
  prediction_id TEXT PRIMARY KEY,
  invoice_id TEXT NOT NULL REFERENCES invoices(invoice_id),
  validation_id TEXT NOT NULL REFERENCES validation_results(validation_id),
  customer_id TEXT NOT NULL,
  engine TEXT NOT NULL,
  model_name TEXT NOT NULL,
  model_version_id TEXT REFERENCES invoice_model_versions(model_version_id),
  prompt_version TEXT,
  rules_version TEXT,
  deterministic_decision TEXT NOT NULL,
  predicted_decision TEXT NOT NULL,
  severity TEXT,
  discrepancy_codes_json TEXT NOT NULL,
  evidence_refs_json TEXT NOT NULL,
  retrieved_case_ids_json TEXT NOT NULL,
  confidence REAL,
  routing_json TEXT NOT NULL,
  evidence_hash TEXT NOT NULL,
  latency_ms INTEGER,
  created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_prediction_per_validation ON invoice_model_predictions(invoice_id, validation_id);
CREATE INDEX IF NOT EXISTS idx_prediction_customer ON invoice_model_predictions(customer_id);

CREATE TABLE IF NOT EXISTS invoice_feedback (
  invoice_feedback_id TEXT PRIMARY KEY,
  prediction_id TEXT NOT NULL REFERENCES invoice_model_predictions(prediction_id),
  invoice_id TEXT NOT NULL REFERENCES invoices(invoice_id),
  validation_id TEXT NOT NULL REFERENCES validation_results(validation_id),
  customer_id TEXT NOT NULL,
  owner TEXT NOT NULL,
  owner_decision TEXT NOT NULL CHECK (owner_decision IN ('agrees', 'disagrees')),
  final_outcome TEXT NOT NULL CHECK (final_outcome IN ('valid', 'discrepancy')),
  corrected_codes_json TEXT NOT NULL,
  explanation TEXT,
  verification_status TEXT NOT NULL DEFAULT 'owner_verified'
    CHECK (verification_status IN ('owner_verified', 'revoked')),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_invoice_feedback_once ON invoice_feedback(prediction_id, owner);
CREATE INDEX IF NOT EXISTS idx_invoice_feedback_customer ON invoice_feedback(customer_id, verification_status);

CREATE TABLE IF NOT EXISTS invoice_learning_features (
  feature_id TEXT PRIMARY KEY,
  prediction_id TEXT NOT NULL UNIQUE REFERENCES invoice_model_predictions(prediction_id),
  invoice_id TEXT NOT NULL REFERENCES invoices(invoice_id),
  customer_id TEXT NOT NULL,
  features_json TEXT NOT NULL,
  feature_hash TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_learning_features_customer ON invoice_learning_features(customer_id);

CREATE TABLE IF NOT EXISTS invoice_token_usage (
  usage_id TEXT PRIMARY KEY,
  prediction_id TEXT REFERENCES invoice_model_predictions(prediction_id),
  invoice_id TEXT NOT NULL REFERENCES invoices(invoice_id),
  deployment TEXT NOT NULL,
  tier TEXT,
  purpose TEXT NOT NULL,
  attempt_number INTEGER NOT NULL DEFAULT 1,
  input_tokens INTEGER,
  cached_input_tokens INTEGER,
  output_tokens INTEGER,
  latency_ms INTEGER,
  estimated_cost_usd REAL,
  cost_kind TEXT NOT NULL DEFAULT 'estimated',
  pricing_source TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_token_usage_prediction ON invoice_token_usage(prediction_id);

CREATE TABLE IF NOT EXISTS invoice_training_datasets (
  dataset_id TEXT PRIMARY KEY,
  version TEXT NOT NULL UNIQUE,
  content_hash TEXT NOT NULL UNIQUE,
  manifest_json TEXT NOT NULL,
  label_provenance TEXT NOT NULL DEFAULT 'owner_verified' CHECK (label_provenance = 'owner_verified'),
  train_count INTEGER NOT NULL,
  validation_count INTEGER NOT NULL,
  test_count INTEGER NOT NULL,
  location TEXT,
  created_by TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS invoice_evaluation_results (
  evaluation_id TEXT PRIMARY KEY,
  model_version_id TEXT NOT NULL REFERENCES invoice_model_versions(model_version_id),
  dataset_id TEXT NOT NULL REFERENCES invoice_training_datasets(dataset_id),
  split TEXT NOT NULL CHECK (split IN ('validation', 'test')),
  metrics_json TEXT NOT NULL,
  sample_size INTEGER NOT NULL,
  evaluated_by TEXT NOT NULL,
  evaluated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_evaluation_once ON invoice_evaluation_results(model_version_id, dataset_id, split);
