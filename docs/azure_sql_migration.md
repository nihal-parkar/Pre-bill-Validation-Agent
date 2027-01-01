# Azure SQL (T-SQL) migration, import and verification status

Target (from the team's brief): server `billguard-sql-dev-mrudula.database.windows.net`, database
`sql-database-prebill_agent`, TLS-encrypted, Microsoft Entra ID auth. These names are **configuration**
(`AZURE_SQL_SERVER`, `AZURE_SQL_DATABASE`), never hard-coded in code.

## Verification status (read this first)

| Item | Status |
|---|---|
| T-SQL migration files are present, ordered parent-before-child, every batch guarded | **Tested locally** (structure tests + `sqlglot` T-SQL syntax parse) |
| SQL translation layer (`backend/app/database/dialect.py`) | **Tested locally** with a fake driver (text and call flow) |
| Connection to the real Azure SQL server | **NOT tested** (no credentials/network in the build environment) |
| Migrations executed on a real SQL Server | **NOT tested** |
| Repository / MCP / approval flows on Azure SQL | **NOT tested**; verified on SQLite only |
| CSV import into Azure SQL | **NOT tested**; the same import code is verified on SQLite (row counts, idempotent re-run) |
| Entra ID authentication modes | **NOT tested** live |

Do not describe Azure SQL as working until the checklist below has been run by someone with access.

## What was implemented

* `backend/app/database/migrations/sqlserver/001-004*.sql`: idempotent T-SQL (OBJECT_ID / sys.indexes / COL_LENGTH guards;
  NVARCHAR, DECIMAL(18,2), DATE, DATETIME2, BIT, INT). Mirrors SQLite migrations 001-003; 004 adds the tables SQLite creates lazily in code
  (draft store, customer state, Document Intelligence cache). Batches are separated by `-- GO` lines; the runner
  (`sqlserver_migrations.py`) executes each file in one transaction and records it in `schema_migrations`.
* Order: `schema_migrations, customers, purchase_orders, invoices, shipments, acceptances, invoice_reviews, audit_events, payments,
  collection_activities, approvals, validation_results, customer_replies, customer_contacts, released_invoices, drafts, draft events,
  customer state, document_extractions`. Note that the SQLite 001 file creates `payments` before `invoices`, which only works
  because SQLite does not check foreign keys at CREATE time; the T-SQL files fix the order.
* Circular/optional links left without a foreign key on purpose: `invoices.shipment_id`, `invoices.acceptance_id`, `acceptances.invoice_id`
  (the seeder sets it to `''` when no invoice references a certificate). They were never constrained in SQLite either.
* New FKs not present in SQLite: purchase_orders/invoices -> customers, invoices -> purchase_orders, shipments -> purchase_orders, invoice_reviews -> invoices,
  customer_replies/contacts/released_invoices -> parents, draft events -> drafts. The CSV validator checks that the synthetic data satisfies all of them.
* `invoice_number` is **not** unique: the synthetic dataset deliberately repeats 10 invoice numbers to test duplicate detection (a business rule).
* No `IDENTITY(1,1)` columns: every table is keyed by the business string ids already used by the API (INV-0001...). Adding surrogate identity keys would change
  the API/repository contract.
* `payments.paid_at`, `payments.created_at`, `collection_activities.scheduled_at/created_at` are `NVARCHAR(40)` because the application stores either a date or a
  timezone-aware timestamp there. All other timestamps are `DATETIME2`; business dates are `DATE`.
* Money columns are `DECIMAL(18,2)`; the adapter returns them as strings with at least two decimals, as SQLite did. Values with more than two decimals would be
  rounded by SQL Server; the CSV validator rejects such values.
* `DATABASE_PROVIDER=sqlserver` makes `Repository`, `DraftStore` and `PaymentTracker` use SQL Server; it never falls back to SQLite.
* Auth modes (`AZURE_SQL_AUTHENTICATION`): `managed_identity`, `active_directory_default`, `active_directory_interactive`,
  `active_directory_service_principal` (needs `AZURE_SQL_CLIENT_ID` / `AZURE_SQL_CLIENT_SECRET`; prefer Key Vault for the secret). Always `Encrypt=yes;TrustServerCertificate=no`.
  Connection pooling uses the driver's pool (`AZURE_SQL_POOL_MAX_SIZE`).

## Manual verification checklist (needs Azure access)

```powershell
pip install -r backend/requirements.txt
$env:DATABASE_PROVIDER="sqlserver"
$env:AZURE_SQL_SERVER="billguard-sql-dev-mrudula.database.windows.net"
$env:AZURE_SQL_DATABASE="sql-database-prebill_agent"
$env:AZURE_SQL_AUTHENTICATION="active_directory_default"   # or managed_identity / active_directory_interactive
python scripts/check_azure_sql_connection.py     # 1. confirms the server-reported database name
python scripts/init_azure_sql.py                 # 2. applies migrations 001-004 (safe to repeat)
python scripts/check_azure_sql_connection.py     # 3. all expected tables exist
python scripts/import_csv_to_azure_sql.py --dry-run
python scripts/import_csv_to_azure_sql.py        # 4. expect counts: customers 15, purchase_orders 300, invoices 410, shipments 300,
                                                 #    acceptances 290, payments 323, collection_activities 18, customer_replies 25,
                                                 #    customer_contacts 15, released_invoices 352
python -m uvicorn --app-dir backend app.main:app --port 8000     # 5. exercise login, dashboard, validate, approve
```
The Entra user/identity needs at least `db_datareader`, `db_datawriter` and (for step 2) `db_ddladmin` on the database, and the server firewall must allow your IP.
Record the real results in the migration report; failures are likely to be in the translation layer (`dialect.py`), which is the least-verified piece.

## Known limitations

* Atomic approval on SQL Server relies on `SET TRANSACTION ISOLATION LEVEL SERIALIZABLE` plus the guarded `UPDATE ... WHERE status='passed'`
  (SQLite uses `BEGIN IMMEDIATE`). The unique index `ux_approvals_one_per_invoice` is a second guard. Not load-tested.
* The row-by-row import is one round trip per row; expect minutes, not seconds, over the internet.
* `executemany` batching is not used by the shared seeding code.
* `DocumentIntelligence` cache code (`document_intelligence/cache.py`) still uses SQLite directly; the `document_extractions` table exists in T-SQL for a future switch.

## CSV to SQL schema mismatch report

Generated from `scripts/import_csv_to_azure_sql.py` (`--report` prints it as JSON; the validator fails if a CSV gains a column that is not listed here).

| CSV file | Stored in | Columns folded / transformed | Columns NOT stored (reason) |
|---|---|---|---|
| customers.csv | customers | none | none |
| contracts.csv | merged into purchase_orders | contract_id, payment_terms_days -> `terms` ("N days"), freight_included_in_price -> `freight_included` | customer_id (implied), effective_date, freight_rule, pricing_clause (no column), currency |
| purchase_orders.csv | purchase_orders, acceptances | contract_id, acceptance_certificate_id/path -> acceptances | po_date, requested_delivery_date, currency (no column); subtotal, tax_amount, total_amount (recomputed from lines) |
| purchase_order_lines.csv | purchase_orders.lines_json | product_name->description, uom->unit, etc. | product_id (no column); line_subtotal, tax_amount (recomputed) |
| invoices.csv | invoices | po_id->po_number, payment_terms_days->payment_terms, freight_amount->freight, total_amount->stated_total, acceptance_certificate_id->acceptance_id | contract_id (no column); subtotal, tax_amount (recomputed) |
| invoice_line_items.csv | invoices.lines_json | line_total->amount, product_name->description, uom->unit | product_id (no column); line_subtotal (recomputed) |
| shipment_records.csv | shipments (one row per PO, id `SHIP-<po_id>`, quantities summed per PO line) | po_line_id, shipped_quantity | shipment_id (replaced), customer_id, shipment_date, uom, shipment_status (no column) |
| payments.csv | payments | amount_paid->amount, payment_date->paid_at/created_at; currency from invoice; method/reference/status filled by seeder | customer_id (implied) |
| collection_history.csv | collection_activities | history_id->activity_id, action_type->activity_type, action_date->scheduled_at/created_at, note->notes; status/created_by filled by seeder | none |
| customer_replies.csv | customer_replies | none | true_category, true_promised_date, split (evaluation labels, deliberately never loaded) |
| customer_contacts.csv | customer_contacts | none | none |
| released_invoices.csv | released_invoices | none | none |

Other findings: 10 invoices have no acceptance certificate id (stored as NULL, flagged by the rules engine); 10 invoice numbers repeat (kept, see above);
290 acceptance certificates for 300 purchase orders (POs without a certificate id create no acceptance row). The mismatches mean the Azure schema is a
**denormalised application schema**, not a 1:1 image of the CSVs; this is how the existing SQLite application already worked and was preserved.
