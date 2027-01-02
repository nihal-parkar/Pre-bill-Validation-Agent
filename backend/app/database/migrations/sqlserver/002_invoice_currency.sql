-- Migration 002: invoices.currency (SQLite: ALTER TABLE invoices ADD COLUMN currency TEXT NOT NULL DEFAULT '').
IF COL_LENGTH(N'dbo.invoices', N'currency') IS NULL
ALTER TABLE dbo.invoices ADD currency NVARCHAR(8) NOT NULL CONSTRAINT DF_invoices_currency DEFAULT N'';
