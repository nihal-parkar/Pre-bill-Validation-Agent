-- Migration 006 (Azure SQL): continuous learning tables. Same meaning as SQLite migration 005.
-- NOT yet run against a live Azure SQL database; review before applying. Additive only.
IF OBJECT_ID(N'dbo.invoice_model_versions', N'U') IS NULL
CREATE TABLE dbo.invoice_model_versions (
  model_version_id NVARCHAR(64) NOT NULL PRIMARY KEY,
  name NVARCHAR(128) NOT NULL,
  kind NVARCHAR(128) NOT NULL CHECK (kind IN ('rules', 'llm_prompt', 'fine_tuned')),
  provider NVARCHAR(128) NOT NULL DEFAULT 'none',
  deployment NVARCHAR(128),
  prompt_version NVARCHAR(128),
  rules_version NVARCHAR(128),
  training_dataset_id NVARCHAR(64),
  status NVARCHAR(128) NOT NULL DEFAULT 'candidate'
    CHECK (status IN ('candidate', 'active', 'retired', 'rejected')),
  replaced_model_version_id NVARCHAR(64),
  created_by NVARCHAR(128) NOT NULL,
  created_at NVARCHAR(128) NOT NULL,
  decided_by NVARCHAR(128),
  decided_at NVARCHAR(128),
  decision_note NVARCHAR(MAX)
);
-- GO
IF OBJECT_ID(N'dbo.invoice_model_predictions', N'U') IS NULL
CREATE TABLE dbo.invoice_model_predictions (
  prediction_id NVARCHAR(64) NOT NULL PRIMARY KEY,
  invoice_id NVARCHAR(64) NOT NULL REFERENCES dbo.invoices(invoice_id),
  validation_id NVARCHAR(64) NOT NULL REFERENCES dbo.validation_results(validation_id),
  customer_id NVARCHAR(64) NOT NULL,
  engine NVARCHAR(128) NOT NULL,
  model_name NVARCHAR(256) NOT NULL,
  model_version_id NVARCHAR(64) REFERENCES dbo.invoice_model_versions(model_version_id),
  prompt_version NVARCHAR(128),
  rules_version NVARCHAR(128),
  deterministic_decision NVARCHAR(MAX) NOT NULL,
  predicted_decision NVARCHAR(MAX) NOT NULL,
  severity NVARCHAR(128),
  discrepancy_codes_json NVARCHAR(MAX) NOT NULL,
  evidence_refs_json NVARCHAR(MAX) NOT NULL,
  retrieved_case_ids_json NVARCHAR(MAX) NOT NULL,
  confidence FLOAT,
  routing_json NVARCHAR(MAX) NOT NULL,
  evidence_hash NVARCHAR(128) NOT NULL,
  latency_ms INT,
  created_at NVARCHAR(128) NOT NULL
);
-- GO
IF OBJECT_ID(N'dbo.invoice_feedback', N'U') IS NULL
CREATE TABLE dbo.invoice_feedback (
  invoice_feedback_id NVARCHAR(64) NOT NULL PRIMARY KEY,
  prediction_id NVARCHAR(64) NOT NULL REFERENCES dbo.invoice_model_predictions(prediction_id),
  invoice_id NVARCHAR(64) NOT NULL REFERENCES dbo.invoices(invoice_id),
  validation_id NVARCHAR(64) NOT NULL REFERENCES dbo.validation_results(validation_id),
  customer_id NVARCHAR(64) NOT NULL,
  owner NVARCHAR(128) NOT NULL,
  owner_decision NVARCHAR(128) NOT NULL CHECK (owner_decision IN ('agrees', 'disagrees')),
  final_outcome NVARCHAR(128) NOT NULL CHECK (final_outcome IN ('valid', 'discrepancy')),
  corrected_codes_json NVARCHAR(MAX) NOT NULL,
  explanation NVARCHAR(MAX),
  verification_status NVARCHAR(128) NOT NULL DEFAULT 'owner_verified'
    CHECK (verification_status IN ('owner_verified', 'revoked')),
  created_at NVARCHAR(128) NOT NULL,
  updated_at NVARCHAR(128) NOT NULL
);
-- GO
IF OBJECT_ID(N'dbo.invoice_learning_features', N'U') IS NULL
CREATE TABLE dbo.invoice_learning_features (
  feature_id NVARCHAR(64) NOT NULL PRIMARY KEY,
  prediction_id NVARCHAR(64) NOT NULL UNIQUE REFERENCES dbo.invoice_model_predictions(prediction_id),
  invoice_id NVARCHAR(64) NOT NULL REFERENCES dbo.invoices(invoice_id),
  customer_id NVARCHAR(64) NOT NULL,
  features_json NVARCHAR(MAX) NOT NULL,
  feature_hash NVARCHAR(128) NOT NULL,
  created_at NVARCHAR(128) NOT NULL
);
-- GO
IF OBJECT_ID(N'dbo.invoice_token_usage', N'U') IS NULL
CREATE TABLE dbo.invoice_token_usage (
  usage_id NVARCHAR(64) NOT NULL PRIMARY KEY,
  prediction_id NVARCHAR(64) REFERENCES dbo.invoice_model_predictions(prediction_id),
  invoice_id NVARCHAR(64) NOT NULL REFERENCES dbo.invoices(invoice_id),
  deployment NVARCHAR(128) NOT NULL,
  tier NVARCHAR(128),
  purpose NVARCHAR(128) NOT NULL,
  attempt_number INT NOT NULL DEFAULT 1,
  input_tokens INT,
  cached_input_tokens INT,
  output_tokens INT,
  latency_ms INT,
  estimated_cost_usd FLOAT,
  cost_kind NVARCHAR(128) NOT NULL DEFAULT 'estimated',
  pricing_source NVARCHAR(128),
  created_at NVARCHAR(128) NOT NULL
);
-- GO
IF OBJECT_ID(N'dbo.invoice_training_datasets', N'U') IS NULL
CREATE TABLE dbo.invoice_training_datasets (
  dataset_id NVARCHAR(64) NOT NULL PRIMARY KEY,
  version NVARCHAR(128) NOT NULL UNIQUE,
  content_hash NVARCHAR(128) NOT NULL UNIQUE,
  manifest_json NVARCHAR(MAX) NOT NULL,
  label_provenance NVARCHAR(128) NOT NULL DEFAULT 'owner_verified' CHECK (label_provenance = 'owner_verified'),
  train_count INT NOT NULL,
  validation_count INT NOT NULL,
  test_count INT NOT NULL,
  location NVARCHAR(128),
  created_by NVARCHAR(128) NOT NULL,
  created_at NVARCHAR(128) NOT NULL
);
-- GO
IF OBJECT_ID(N'dbo.invoice_evaluation_results', N'U') IS NULL
CREATE TABLE dbo.invoice_evaluation_results (
  evaluation_id NVARCHAR(64) NOT NULL PRIMARY KEY,
  model_version_id NVARCHAR(64) NOT NULL REFERENCES dbo.invoice_model_versions(model_version_id),
  dataset_id NVARCHAR(64) NOT NULL REFERENCES dbo.invoice_training_datasets(dataset_id),
  split NVARCHAR(128) NOT NULL CHECK (split IN ('validation', 'test')),
  metrics_json NVARCHAR(MAX) NOT NULL,
  sample_size INT NOT NULL,
  evaluated_by NVARCHAR(128) NOT NULL,
  evaluated_at NVARCHAR(128) NOT NULL
);
-- GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'idx_model_versions_status' AND object_id = OBJECT_ID(N'dbo.invoice_model_versions'))
CREATE INDEX idx_model_versions_status ON dbo.invoice_model_versions(status);
-- GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'ux_prediction_per_validation' AND object_id = OBJECT_ID(N'dbo.invoice_model_predictions'))
CREATE UNIQUE INDEX ux_prediction_per_validation ON dbo.invoice_model_predictions(invoice_id, validation_id);
-- GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'idx_prediction_customer' AND object_id = OBJECT_ID(N'dbo.invoice_model_predictions'))
CREATE INDEX idx_prediction_customer ON dbo.invoice_model_predictions(customer_id);
-- GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'ux_invoice_feedback_once' AND object_id = OBJECT_ID(N'dbo.invoice_feedback'))
CREATE UNIQUE INDEX ux_invoice_feedback_once ON dbo.invoice_feedback(prediction_id, owner);
-- GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'idx_invoice_feedback_customer' AND object_id = OBJECT_ID(N'dbo.invoice_feedback'))
CREATE INDEX idx_invoice_feedback_customer ON dbo.invoice_feedback(customer_id, verification_status);
-- GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'idx_learning_features_customer' AND object_id = OBJECT_ID(N'dbo.invoice_learning_features'))
CREATE INDEX idx_learning_features_customer ON dbo.invoice_learning_features(customer_id);
-- GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'idx_token_usage_prediction' AND object_id = OBJECT_ID(N'dbo.invoice_token_usage'))
CREATE INDEX idx_token_usage_prediction ON dbo.invoice_token_usage(prediction_id);
-- GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'ux_evaluation_once' AND object_id = OBJECT_ID(N'dbo.invoice_evaluation_results'))
CREATE UNIQUE INDEX ux_evaluation_once ON dbo.invoice_evaluation_results(model_version_id, dataset_id, split);
-- GO
