-- Migration 005 (Azure SQL): owner feedback and learning proposals. Same meaning as the SQLite
-- migration 004. NOT yet run against a live Azure SQL database; review before applying.
IF OBJECT_ID(N'dbo.validation_feedback', N'U') IS NULL
CREATE TABLE dbo.validation_feedback (
  feedback_id NVARCHAR(64) NOT NULL CONSTRAINT PK_validation_feedback PRIMARY KEY,
  validation_id NVARCHAR(64) NOT NULL
    CONSTRAINT FK_feedback_validation REFERENCES dbo.validation_results(validation_id),
  invoice_id NVARCHAR(64) NOT NULL
    CONSTRAINT FK_feedback_invoice REFERENCES dbo.invoices(invoice_id),
  feedback_type NVARCHAR(32) NOT NULL
    CONSTRAINT CK_feedback_type CHECK (feedback_type IN ('confirmed_discrepancy', 'false_positive', 'missed_issue')),
  rule_code NVARCHAR(64) NOT NULL,
  note NVARCHAR(600) NULL,
  owner NVARCHAR(320) NOT NULL,
  created_at NVARCHAR(40) NOT NULL
);
-- GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'ux_feedback_once' AND object_id = OBJECT_ID(N'dbo.validation_feedback'))
CREATE UNIQUE INDEX ux_feedback_once ON dbo.validation_feedback(validation_id, feedback_type, rule_code, owner);
-- GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'idx_feedback_rule' AND object_id = OBJECT_ID(N'dbo.validation_feedback'))
CREATE INDEX idx_feedback_rule ON dbo.validation_feedback(rule_code);
-- GO
IF OBJECT_ID(N'dbo.learning_proposals', N'U') IS NULL
CREATE TABLE dbo.learning_proposals (
  proposal_id NVARCHAR(64) NOT NULL CONSTRAINT PK_learning_proposals PRIMARY KEY,
  fingerprint NVARCHAR(64) NOT NULL,
  kind NVARCHAR(32) NOT NULL CONSTRAINT CK_learning_kind CHECK (kind IN ('evaluation_example', 'rule_review')),
  rule_code NVARCHAR(64) NOT NULL,
  title NVARCHAR(300) NOT NULL,
  rationale NVARCHAR(MAX) NOT NULL,
  weakens_validation INT NOT NULL CONSTRAINT DF_learning_weakens DEFAULT 0,
  evidence_json NVARCHAR(MAX) NOT NULL CONSTRAINT CK_learning_evidence CHECK (ISJSON(evidence_json) = 1),
  evaluation_json NVARCHAR(MAX) NULL,
  evaluation_status NVARCHAR(16) NOT NULL CONSTRAINT DF_learning_eval DEFAULT 'not_run'
    CONSTRAINT CK_learning_eval CHECK (evaluation_status IN ('not_run', 'passed', 'failed')),
  status NVARCHAR(16) NOT NULL CONSTRAINT DF_learning_status DEFAULT 'pending'
    CONSTRAINT CK_learning_status CHECK (status IN ('pending', 'approved', 'rejected')),
  proposed_by NVARCHAR(320) NOT NULL,
  created_at NVARCHAR(40) NOT NULL,
  decided_by NVARCHAR(320) NULL,
  decided_at NVARCHAR(40) NULL,
  decision_note NVARCHAR(600) NULL
);
-- GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'ux_learning_fingerprint' AND object_id = OBJECT_ID(N'dbo.learning_proposals'))
CREATE UNIQUE INDEX ux_learning_fingerprint ON dbo.learning_proposals(fingerprint);
