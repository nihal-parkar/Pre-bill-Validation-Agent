CREATE TABLE IF NOT EXISTS customer_replies (
  reply_id TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL,
  invoice_id TEXT NOT NULL,
  received_date TEXT NOT NULL,
  subject TEXT NOT NULL,
  body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS customer_contacts (
  customer_id TEXT PRIMARY KEY,
  contact_name TEXT NOT NULL,
  email TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS released_invoices (
  invoice_id TEXT PRIMARY KEY
);
CREATE INDEX IF NOT EXISTS idx_replies_customer ON customer_replies(customer_id);
