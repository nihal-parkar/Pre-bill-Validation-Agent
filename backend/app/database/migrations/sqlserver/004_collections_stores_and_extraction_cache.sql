-- Migration 004: tables that SQLite creates lazily in code (DraftStore, PaymentTracker, DI cache).
-- On Azure SQL they are created here, not by application code.
IF OBJECT_ID(N'dbo.collections_message_drafts', N'U') IS NULL
CREATE TABLE dbo.collections_message_drafts (
  draft_id NVARCHAR(64) NOT NULL CONSTRAINT PK_collections_message_drafts PRIMARY KEY,
  draft_json NVARCHAR(MAX) NOT NULL CONSTRAINT CK_drafts_json CHECK (ISJSON(draft_json) = 1),
  status NVARCHAR(32) NOT NULL,
  created_at NVARCHAR(40) NOT NULL,
  updated_at NVARCHAR(40) NOT NULL
);
-- GO
IF OBJECT_ID(N'dbo.collections_message_draft_events', N'U') IS NULL
CREATE TABLE dbo.collections_message_draft_events (
  event_id NVARCHAR(64) NOT NULL CONSTRAINT PK_collections_message_draft_events PRIMARY KEY,
  draft_id NVARCHAR(64) NOT NULL
    CONSTRAINT FK_draft_events_drafts REFERENCES dbo.collections_message_drafts(draft_id),
  action NVARCHAR(64) NOT NULL,
  actor NVARCHAR(320) NOT NULL,
  created_at NVARCHAR(40) NOT NULL
);
-- GO
IF OBJECT_ID(N'dbo.collections_customer_state', N'U') IS NULL
CREATE TABLE dbo.collections_customer_state (
  customer_id NVARCHAR(64) NOT NULL CONSTRAINT PK_collections_customer_state PRIMARY KEY,
  state_json NVARCHAR(MAX) NOT NULL CONSTRAINT CK_customer_state_json CHECK (ISJSON(state_json) = 1),
  updated_at NVARCHAR(40) NOT NULL
);
-- GO
IF OBJECT_ID(N'dbo.document_extractions', N'U') IS NULL
CREATE TABLE dbo.document_extractions (
  document_id NVARCHAR(64) NOT NULL CONSTRAINT PK_document_extractions PRIMARY KEY,
  sha256 CHAR(64) NOT NULL,
  original_filename NVARCHAR(200) NOT NULL,
  extraction_model NVARCHAR(100) NOT NULL,
  extractor_version NVARCHAR(32) NOT NULL,
  status NVARCHAR(16) NOT NULL CONSTRAINT CK_document_extractions_status CHECK (status = N'complete'),
  extracted_json NVARCHAR(MAX) NOT NULL CONSTRAINT CK_document_extractions_json CHECK (ISJSON(extracted_json) = 1),
  overall_confidence FLOAT NULL,
  error_details NVARCHAR(MAX) NULL,
  extraction_seconds FLOAT NULL,
  extracted_at DATETIME2(3) NOT NULL CONSTRAINT DF_document_extractions_at DEFAULT SYSUTCDATETIME(),
  CONSTRAINT UQ_document_extractions UNIQUE (sha256, extraction_model, extractor_version)
);
-- GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'idx_draft_events_draft' AND object_id = OBJECT_ID(N'dbo.collections_message_draft_events'))
CREATE INDEX idx_draft_events_draft ON dbo.collections_message_draft_events(draft_id);
