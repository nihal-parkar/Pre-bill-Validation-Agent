-- Migration 003: collections source data tables. Parents (customers, invoices) already exist from 001.
IF OBJECT_ID(N'dbo.customer_replies', N'U') IS NULL
CREATE TABLE dbo.customer_replies (
  reply_id NVARCHAR(64) NOT NULL CONSTRAINT PK_customer_replies PRIMARY KEY,
  customer_id NVARCHAR(64) NOT NULL CONSTRAINT FK_customer_replies_customers REFERENCES dbo.customers(customer_id),
  invoice_id NVARCHAR(64) NOT NULL CONSTRAINT FK_customer_replies_invoices REFERENCES dbo.invoices(invoice_id),
  received_date DATE NOT NULL,
  subject NVARCHAR(500) NOT NULL,
  body NVARCHAR(MAX) NOT NULL
);
-- GO
IF OBJECT_ID(N'dbo.customer_contacts', N'U') IS NULL
CREATE TABLE dbo.customer_contacts (
  customer_id NVARCHAR(64) NOT NULL CONSTRAINT PK_customer_contacts PRIMARY KEY
    CONSTRAINT FK_customer_contacts_customers REFERENCES dbo.customers(customer_id),
  contact_name NVARCHAR(200) NOT NULL,
  email NVARCHAR(320) NOT NULL
);
-- GO
IF OBJECT_ID(N'dbo.released_invoices', N'U') IS NULL
CREATE TABLE dbo.released_invoices (
  invoice_id NVARCHAR(64) NOT NULL CONSTRAINT PK_released_invoices PRIMARY KEY
    CONSTRAINT FK_released_invoices_invoices REFERENCES dbo.invoices(invoice_id)
);
-- GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'idx_replies_customer' AND object_id = OBJECT_ID(N'dbo.customer_replies'))
CREATE INDEX idx_replies_customer ON dbo.customer_replies(customer_id);
