-- BillGuard AI - Azure SQL / T-SQL migration 001 (backend entities).
-- Mirrors SQLite schema (Repository.SCHEMA + migrations/001_backend_entities.sql).
-- Idempotent: every object is guarded. Statement batches are separated by lines that
-- contain only "-- GO" (the Python runner splits on them; there is no GO in the driver).
-- Parent tables first: customers -> purchase_orders -> invoices -> (shipments, acceptances,
-- invoice_reviews, payments, collection_activities, approvals, validation_results, audit_events).
-- Circular reference invoices.shipment_id <-> shipments is resolved by creating invoices
-- first and adding no FK from invoices to shipments/acceptances (SQLite never had one;
-- seed data links by convention SHIP-<po>). acceptances.invoice_id may be '' in seed data, so it
-- is deliberately NOT a foreign key either (see docs/azure_sql_migration.md).

IF OBJECT_ID(N'dbo.schema_migrations', N'U') IS NULL
CREATE TABLE dbo.schema_migrations (
  version INT NOT NULL CONSTRAINT PK_schema_migrations PRIMARY KEY,
  applied_at DATETIME2(3) NOT NULL
);
-- GO
IF OBJECT_ID(N'dbo.customers', N'U') IS NULL
CREATE TABLE dbo.customers (
  customer_id NVARCHAR(64) NOT NULL CONSTRAINT PK_customers PRIMARY KEY,
  customer_name NVARCHAR(200) NOT NULL,
  region NVARCHAR(100) NOT NULL,
  city NVARCHAR(100) NOT NULL,
  country NVARCHAR(100) NOT NULL,
  currency NVARCHAR(8) NOT NULL,
  historical_avg_days_to_pay INT NOT NULL
);
-- GO
IF OBJECT_ID(N'dbo.purchase_orders', N'U') IS NULL
CREATE TABLE dbo.purchase_orders (
  po_number NVARCHAR(64) NOT NULL CONSTRAINT PK_purchase_orders PRIMARY KEY,
  customer_id NVARCHAR(64) NOT NULL CONSTRAINT FK_purchase_orders_customers REFERENCES dbo.customers(customer_id),
  terms NVARCHAR(100) NOT NULL,
  lines_json NVARCHAR(MAX) NOT NULL CONSTRAINT CK_purchase_orders_lines_json CHECK (ISJSON(lines_json) = 1),
  freight_included BIT NOT NULL
);
-- GO
IF OBJECT_ID(N'dbo.invoices', N'U') IS NULL
CREATE TABLE dbo.invoices (
  invoice_id NVARCHAR(64) NOT NULL CONSTRAINT PK_invoices PRIMARY KEY,
  customer_id NVARCHAR(64) NOT NULL CONSTRAINT FK_invoices_customers REFERENCES dbo.customers(customer_id),
  invoice_number NVARCHAR(64) NOT NULL,   -- NOT unique: the synthetic data intentionally repeats numbers
  invoice_date DATE NOT NULL,
  due_date DATE NOT NULL,
  payment_terms NVARCHAR(100) NOT NULL,
  po_number NVARCHAR(64) NOT NULL CONSTRAINT FK_invoices_purchase_orders REFERENCES dbo.purchase_orders(po_number),
  lines_json NVARCHAR(MAX) NOT NULL CONSTRAINT CK_invoices_lines_json CHECK (ISJSON(lines_json) = 1),
  freight DECIMAL(18,2) NOT NULL,
  stated_total DECIMAL(18,2) NOT NULL,
  shipment_id NVARCHAR(80) NULL,
  acceptance_id NVARCHAR(64) NULL,
  acceptance_received BIT NOT NULL
);
-- GO
IF OBJECT_ID(N'dbo.shipments', N'U') IS NULL
CREATE TABLE dbo.shipments (
  shipment_id NVARCHAR(80) NOT NULL CONSTRAINT PK_shipments PRIMARY KEY,
  po_number NVARCHAR(64) NOT NULL CONSTRAINT FK_shipments_purchase_orders REFERENCES dbo.purchase_orders(po_number),
  lines_json NVARCHAR(MAX) NOT NULL CONSTRAINT CK_shipments_lines_json CHECK (ISJSON(lines_json) = 1)
);
-- GO
IF OBJECT_ID(N'dbo.acceptances', N'U') IS NULL
CREATE TABLE dbo.acceptances (
  acceptance_id NVARCHAR(64) NOT NULL CONSTRAINT PK_acceptances PRIMARY KEY,
  invoice_id NVARCHAR(64) NOT NULL,       -- '' when no invoice references the certificate yet
  signed BIT NOT NULL,
  document_path NVARCHAR(400) NULL
);
-- GO
IF OBJECT_ID(N'dbo.invoice_reviews', N'U') IS NULL
CREATE TABLE dbo.invoice_reviews (
  invoice_id NVARCHAR(64) NOT NULL CONSTRAINT PK_invoice_reviews PRIMARY KEY
    CONSTRAINT FK_invoice_reviews_invoices REFERENCES dbo.invoices(invoice_id),
  status NVARCHAR(32) NOT NULL CONSTRAINT DF_invoice_reviews_status DEFAULT N'pending',
  prebill_json NVARCHAR(MAX) NULL,
  updated_at DATETIME2(6) NOT NULL
);
-- GO
IF OBJECT_ID(N'dbo.audit_events', N'U') IS NULL
CREATE TABLE dbo.audit_events (
  event_id NVARCHAR(64) NOT NULL CONSTRAINT PK_audit_events PRIMARY KEY,
  actor NVARCHAR(320) NOT NULL,
  action NVARCHAR(100) NOT NULL,
  entity_type NVARCHAR(64) NOT NULL,
  entity_id NVARCHAR(128) NOT NULL,
  detail_json NVARCHAR(MAX) NOT NULL CONSTRAINT CK_audit_events_detail CHECK (ISJSON(detail_json) = 1),
  created_at DATETIME2(6) NOT NULL
);
-- GO
IF OBJECT_ID(N'dbo.payments', N'U') IS NULL
CREATE TABLE dbo.payments (
  payment_id NVARCHAR(64) NOT NULL CONSTRAINT PK_payments PRIMARY KEY,
  invoice_id NVARCHAR(64) NOT NULL CONSTRAINT FK_payments_invoices REFERENCES dbo.invoices(invoice_id),
  amount DECIMAL(18,2) NOT NULL,
  currency NVARCHAR(8) NOT NULL,
  paid_at NVARCHAR(40) NOT NULL,          -- date OR timezone datetime text, kept verbatim (as in SQLite)
  method NVARCHAR(64) NULL,
  reference NVARCHAR(128) NULL,
  status NVARCHAR(32) NOT NULL,
  created_at NVARCHAR(40) NOT NULL        -- seed data stores a date here; API writes ISO datetimes
);
-- GO
IF OBJECT_ID(N'dbo.collection_activities', N'U') IS NULL
CREATE TABLE dbo.collection_activities (
  activity_id NVARCHAR(64) NOT NULL CONSTRAINT PK_collection_activities PRIMARY KEY,
  invoice_id NVARCHAR(64) NOT NULL CONSTRAINT FK_collection_activities_invoices REFERENCES dbo.invoices(invoice_id),
  activity_type NVARCHAR(64) NOT NULL,
  status NVARCHAR(32) NOT NULL,
  scheduled_at NVARCHAR(40) NULL,
  outcome NVARCHAR(MAX) NULL,
  notes NVARCHAR(MAX) NULL,
  created_by NVARCHAR(320) NOT NULL,
  created_at NVARCHAR(40) NOT NULL
);
-- GO
IF OBJECT_ID(N'dbo.approvals', N'U') IS NULL
CREATE TABLE dbo.approvals (
  approval_id NVARCHAR(64) NOT NULL CONSTRAINT PK_approvals PRIMARY KEY,
  invoice_id NVARCHAR(64) NOT NULL CONSTRAINT FK_approvals_invoices REFERENCES dbo.invoices(invoice_id),
  owner_email NVARCHAR(320) NOT NULL,
  note NVARCHAR(MAX) NULL,
  created_at DATETIME2(6) NOT NULL
);
-- GO
IF OBJECT_ID(N'dbo.validation_results', N'U') IS NULL
CREATE TABLE dbo.validation_results (
  validation_id NVARCHAR(64) NOT NULL CONSTRAINT PK_validation_results PRIMARY KEY,
  invoice_id NVARCHAR(64) NOT NULL CONSTRAINT FK_validation_results_invoices REFERENCES dbo.invoices(invoice_id),
  decision NVARCHAR(32) NOT NULL,
  result_json NVARCHAR(MAX) NOT NULL CONSTRAINT CK_validation_results_json CHECK (ISJSON(result_json) = 1),
  created_at DATETIME2(6) NOT NULL
);
-- GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'idx_payments_invoice_id' AND object_id = OBJECT_ID(N'dbo.payments'))
CREATE INDEX idx_payments_invoice_id ON dbo.payments(invoice_id);
-- GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'idx_collections_invoice_id' AND object_id = OBJECT_ID(N'dbo.collection_activities'))
CREATE INDEX idx_collections_invoice_id ON dbo.collection_activities(invoice_id);
-- GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'idx_approvals_invoice_id' AND object_id = OBJECT_ID(N'dbo.approvals'))
CREATE INDEX idx_approvals_invoice_id ON dbo.approvals(invoice_id);
-- GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'idx_validation_results_invoice_id' AND object_id = OBJECT_ID(N'dbo.validation_results'))
CREATE INDEX idx_validation_results_invoice_id ON dbo.validation_results(invoice_id, created_at DESC);
-- GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'idx_invoices_customer_id' AND object_id = OBJECT_ID(N'dbo.invoices'))
CREATE INDEX idx_invoices_customer_id ON dbo.invoices(customer_id);
-- GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'idx_invoices_po_number' AND object_id = OBJECT_ID(N'dbo.invoices'))
CREATE INDEX idx_invoices_po_number ON dbo.invoices(po_number);
-- GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'idx_audit_events_created_at' AND object_id = OBJECT_ID(N'dbo.audit_events'))
CREATE INDEX idx_audit_events_created_at ON dbo.audit_events(created_at DESC);
-- GO
-- One approval per invoice (SQLite enforces this in code; here the database guarantees it too).
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'ux_approvals_one_per_invoice' AND object_id = OBJECT_ID(N'dbo.approvals'))
CREATE UNIQUE INDEX ux_approvals_one_per_invoice ON dbo.approvals(invoice_id);
