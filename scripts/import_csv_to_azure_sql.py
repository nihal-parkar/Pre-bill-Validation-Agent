"""Import the synthetic datasets in data_improved/*.csv into the BillGuard database.

Intended target: Azure SQL (DATABASE_PROVIDER=sqlserver). The import re-uses the project's own
seeding code (Repository.seed_from_files + CollectionsService.seed), so the CSV -> table mapping
is identical to what the application does with SQLite. It adds:

  * a validation pass (required columns/values, decimals, dates, duplicate keys, parent references)
  * a schema-mismatch report: every CSV column is either stored, transformed or *explicitly*
    listed as not stored (with the reason); unknown columns are reported, never dropped silently
  * dry-run (validate only, nothing touches any database)
  * parent-to-child order, one transaction per phase, before/after row counts

Usage (project root):
    python scripts/import_csv_to_azure_sql.py --dry-run
    python scripts/import_csv_to_azure_sql.py                 # needs DATABASE_PROVIDER=sqlserver + AZURE_SQL_*
    python scripts/import_csv_to_azure_sql.py --allow-sqlite  # same import into the local SQLite database

Re-running is safe: existing rows are kept (seeding skips already-loaded data).
Real Azure SQL runs have NOT been performed by the authors of this repository: see
docs/azure_sql_migration.md.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT))

# file -> primary key columns, required columns, money columns (<= 2 dp), date columns, and the
# column disposition. "stored" = kept as a column; "folded" = kept inside a JSON/derived column;
# "not_stored" = intentionally not loaded (reason given).
SPEC: dict[str, dict] = {
    "customers.csv": {
        "table": "customers", "pk": ["customer_id"], "money": [], "dates": [],
        "stored": ["customer_id", "customer_name", "region", "city", "country", "currency", "historical_avg_days_to_pay"],
        "folded": {}, "not_stored": {},
    },
    "contracts.csv": {
        "table": "(merged into purchase_orders)", "pk": ["contract_id"], "money": [], "dates": ["effective_date"],
        "stored": [],
        "folded": {"contract_id": "used to look up terms for each PO", "payment_terms_days": "purchase_orders.terms ('N days')",
                   "freight_included_in_price": "purchase_orders.freight_included"},
        "not_stored": {"customer_id": "implied by the PO's customer", "effective_date": "no column in schema",
                       "freight_rule": "no column in schema (free text)", "pricing_clause": "no column in schema (free text)",
                       "currency": "invoice currency is taken from invoices.csv"},
    },
    "purchase_orders.csv": {
        "table": "purchase_orders / acceptances", "pk": ["po_id"], "money": ["subtotal", "tax_amount", "total_amount"],
        "dates": ["po_date", "requested_delivery_date"],
        "stored": ["po_id", "customer_id"],
        "folded": {"contract_id": "purchase_orders.terms + freight_included (via contracts.csv)",
                   "acceptance_certificate_id": "acceptances.acceptance_id", "acceptance_certificate_path": "acceptances.document_path / signed"},
        "not_stored": {"po_date": "no column in schema", "requested_delivery_date": "no column in schema",
                       "currency": "no column on purchase_orders", "subtotal": "recomputed from lines by the rules engine",
                       "tax_amount": "recomputed from lines by the rules engine", "total_amount": "recomputed from lines by the rules engine"},
    },
    "purchase_order_lines.csv": {
        "table": "(folded into purchase_orders.lines_json)", "pk": ["po_line_id"], "money": ["unit_price"], "dates": [],
        "stored": [],
        "folded": {"po_line_id": "lines_json[].po_line_id", "po_id": "groups lines per PO", "product_name": "lines_json[].description",
                   "quantity": "lines_json[].quantity", "uom": "lines_json[].unit", "unit_price": "lines_json[].unit_price",
                   "tax_rate": "lines_json[].tax_rate"},
        "not_stored": {"product_id": "no column in schema", "line_subtotal": "recomputed", "tax_amount": "recomputed"},
    },
    "invoices.csv": {
        "table": "invoices", "pk": ["invoice_id"], "money": ["freight_amount", "subtotal", "tax_amount", "total_amount"],
        "dates": ["invoice_date", "due_date"],
        "stored": ["invoice_id", "invoice_number", "customer_id", "invoice_date", "due_date", "currency"],
        "folded": {"po_id": "invoices.po_number", "payment_terms_days": "invoices.payment_terms ('N days')",
                   "freight_amount": "invoices.freight", "total_amount": "invoices.stated_total",
                   "acceptance_certificate_id": "invoices.acceptance_id (+ acceptance_received from PDF presence)"},
        "not_stored": {"contract_id": "no column on invoices (reachable via the PO)", "subtotal": "recomputed from lines",
                       "tax_amount": "recomputed from lines"},
    },
    "invoice_line_items.csv": {
        "table": "(folded into invoices.lines_json)", "pk": ["invoice_line_id"], "money": ["unit_price", "line_subtotal", "tax_amount", "line_total"],
        "dates": [], "stored": [],
        "folded": {"invoice_line_id": "(row identity only)", "invoice_id": "groups lines per invoice", "po_line_id": "lines_json[].po_line_id",
                   "product_name": "lines_json[].description", "quantity": "lines_json[].quantity", "uom": "lines_json[].unit",
                   "unit_price": "lines_json[].unit_price", "tax_rate": "lines_json[].tax_rate", "tax_amount": "lines_json[].tax_amount",
                   "line_total": "lines_json[].amount"},
        "not_stored": {"product_id": "no column in schema", "line_subtotal": "recomputed"},
    },
    "shipment_records.csv": {
        "table": "(aggregated into shipments)", "pk": ["shipment_id"], "money": [], "dates": ["shipment_date"],
        "stored": [],
        "folded": {"po_id": "shipments.po_number (shipment id becomes SHIP-<po_id>)", "po_line_id": "lines_json[].po_line_id",
                   "shipped_quantity": "lines_json[].quantity (summed per PO line)"},
        "not_stored": {"shipment_id": "replaced by SHIP-<po_id> (several CSV rows share a PO)", "customer_id": "implied by PO",
                       "shipment_date": "no column in schema", "uom": "no column in schema", "shipment_status": "no column in schema"},
    },
    "payments.csv": {
        "table": "payments", "pk": ["payment_id"], "money": ["amount_paid"], "dates": ["payment_date"],
        "stored": ["payment_id", "invoice_id"],
        "folded": {"amount_paid": "payments.amount", "payment_date": "payments.paid_at / created_at"},
        "not_stored": {"customer_id": "implied by the invoice"},
        "constants": "currency (from invoice), method='bank_transfer', reference=payment_id, status='completed' are filled in by the seeder",
    },
    "collection_history.csv": {
        "table": "collection_activities", "pk": ["history_id"], "money": [], "dates": ["action_date"],
        "stored": ["invoice_id"],
        "folded": {"history_id": "activity_id", "action_type": "activity_type", "action_date": "scheduled_at / created_at", "note": "notes"},
        "not_stored": {"customer_id": "implied by the invoice"},
        "constants": "status='completed', created_by='historical-seed' are filled in by the seeder",
    },
    "customer_replies.csv": {
        "table": "customer_replies", "pk": ["reply_id"], "money": [], "dates": ["received_date"],
        "stored": ["reply_id", "customer_id", "invoice_id", "received_date", "subject", "body"], "folded": {},
        "not_stored": {"true_category": "evaluation label, must never reach the application", "true_promised_date": "evaluation label",
                       "split": "evaluation split marker"},
    },
    "customer_contacts.csv": {
        "table": "customer_contacts", "pk": ["customer_id"], "money": [], "dates": [],
        "stored": ["customer_id", "contact_name", "email"], "folded": {}, "not_stored": {},
    },
    "released_invoices.csv": {
        "table": "released_invoices", "pk": ["invoice_id"], "money": [], "dates": [],
        "stored": ["invoice_id"], "folded": {}, "not_stored": {},
    },
}
# parent -> child import order (also the order validation reports in)
ORDER = ["customers.csv", "contracts.csv", "purchase_orders.csv", "purchase_order_lines.csv", "invoices.csv",
         "invoice_line_items.csv", "shipment_records.csv", "payments.csv", "collection_history.csv",
         "customer_replies.csv", "customer_contacts.csv", "released_invoices.csv"]
# (file, column, parent file, parent key)
REFERENCES = [
    ("purchase_orders.csv", "customer_id", "customers.csv", "customer_id"),
    ("purchase_orders.csv", "contract_id", "contracts.csv", "contract_id"),
    ("purchase_order_lines.csv", "po_id", "purchase_orders.csv", "po_id"),
    ("invoices.csv", "customer_id", "customers.csv", "customer_id"),
    ("invoices.csv", "po_id", "purchase_orders.csv", "po_id"),
    ("invoice_line_items.csv", "invoice_id", "invoices.csv", "invoice_id"),
    ("invoice_line_items.csv", "po_line_id", "purchase_order_lines.csv", "po_line_id"),
    ("shipment_records.csv", "po_id", "purchase_orders.csv", "po_id"),
    ("payments.csv", "invoice_id", "invoices.csv", "invoice_id"),
    ("collection_history.csv", "invoice_id", "invoices.csv", "invoice_id"),
    ("customer_replies.csv", "invoice_id", "invoices.csv", "invoice_id"),
    ("customer_replies.csv", "customer_id", "customers.csv", "customer_id"),
    ("customer_contacts.csv", "customer_id", "customers.csv", "customer_id"),
    ("released_invoices.csv", "invoice_id", "invoices.csv", "invoice_id"),
]
# CSV-only fields where an empty value is legitimate
OPTIONAL_EMPTY = {"acceptance_certificate_id", "acceptance_certificate_path", "note", "freight_rule", "pricing_clause"}
TABLE_COUNTS = ["customers", "purchase_orders", "invoices", "shipments", "acceptances", "payments",
                "collection_activities", "customer_replies", "customer_contacts", "released_invoices"]
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def validate(data_dir: Path) -> dict:
    """Pure validation of the CSV files. Returns {'files': {...}, 'errors': [...], 'warnings': [...]}."""
    errors: list[str] = []
    warnings: list[str] = []
    files: dict[str, dict] = {}
    tables: dict[str, list[dict[str, str]]] = {}
    for name in ORDER:
        path = data_dir / name
        spec = SPEC[name]
        if not path.is_file():
            errors.append(f"{name}: file not found")
            continue
        header, rows = read_csv(path)
        tables[name] = rows
        known = set(spec["stored"]) | set(spec["folded"]) | set(spec["not_stored"])
        unmapped = [c for c in header if c not in known]
        if unmapped:
            errors.append(f"{name}: columns with no documented mapping: {', '.join(unmapped)}")
        absent = [c for c in known if c not in header]
        if absent:
            errors.append(f"{name}: expected columns missing: {', '.join(absent)}")
        seen: set[tuple] = set()
        duplicates = bad = 0
        for number, row in enumerate(rows, start=2):
            key = tuple(row.get(k, "") for k in spec["pk"])
            if key in seen:
                duplicates += 1
                errors.append(f"{name} line {number}: duplicate key {key}")
            seen.add(key)
            for col in header:
                value = (row.get(col) or "").strip()
                if not value and col not in OPTIONAL_EMPTY and col not in ("split", "true_promised_date"):
                    bad += 1
                    errors.append(f"{name} line {number}: required value '{col}' is empty")
            for col in spec["money"]:
                try:
                    amount = Decimal(row.get(col, ""))
                    if not amount.is_finite() or -amount.as_tuple().exponent > (4 if col == "unit_price" else 2):
                        raise InvalidOperation
                except (InvalidOperation, TypeError):
                    bad += 1
                    errors.append(f"{name} line {number}: '{col}' is not a valid amount with the allowed decimals")
            for col in spec["dates"]:
                value = (row.get(col) or "").strip()
                try:
                    if not _DATE.match(value):
                        raise ValueError
                    date.fromisoformat(value)
                except ValueError:
                    bad += 1
                    errors.append(f"{name} line {number}: '{col}' is not an ISO date (YYYY-MM-DD)")
        files[name] = {"table": spec["table"], "rows": len(rows), "duplicate_keys": duplicates, "invalid_values": bad}
    for child, col, parent, pkey in REFERENCES:
        if child in tables and parent in tables:
            parents = {r[pkey] for r in tables[parent]}
            orphans = [r[col] for r in tables[child] if r.get(col) not in parents]
            if orphans:
                errors.append(f"{child}: {len(orphans)} rows reference a missing {parent}.{pkey} (e.g. {orphans[0]})")
    if "invoices.csv" in tables:
        numbers: dict[str, int] = {}
        for row in tables["invoices.csv"]:
            numbers[row["invoice_number"]] = numbers.get(row["invoice_number"], 0) + 1
        repeated = sum(1 for count in numbers.values() if count > 1)
        if repeated:
            warnings.append(f"invoices.csv: {repeated} invoice numbers are used by more than one invoice. This is "
                            "intentional test data for duplicate detection, so invoice_number is not unique in the schema.")
    return {"files": files, "errors": errors, "warnings": warnings}


def mismatch_report() -> list[dict]:
    """Every CSV column and what happens to it (the CSV <-> SQL schema mismatch report)."""
    report = []
    for name in ORDER:
        spec = SPEC[name]
        report.append({"file": name, "target": spec["table"], "stored_as_column": spec["stored"],
                       "folded_or_transformed": spec["folded"], "not_stored": spec["not_stored"],
                       "filled_by_seeder": spec.get("constants")})
    return report


def count_rows(repo) -> dict[str, int]:
    with repo.connection() as conn:
        return {table: int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]) for table in TABLE_COUNTS}


def run_import(data_dir: Path) -> dict:
    from app.services.collections_service import CollectionsService
    from app.services.repository import Repository

    repo = Repository()  # applies T-SQL (or SQLite) migrations first
    before = count_rows(repo)
    repo.seed_from_files(data_dir)       # customers -> POs -> invoices -> shipments -> acceptances (one transaction)
    CollectionsService(repo).seed(data_dir)  # payments, history, replies, contacts, released (one transaction)
    after = count_rows(repo)
    return {"before": before, "after": after,
            "imported": {t: after[t] - before[t] for t in TABLE_COUNTS}}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--data-dir", default=str(ROOT / "data_improved"))
    parser.add_argument("--dry-run", action="store_true", help="validate the CSV files only; touch no database")
    parser.add_argument("--allow-sqlite", action="store_true", help="allow importing into the local SQLite database")
    parser.add_argument("--report", action="store_true", help="print the CSV/schema mismatch report as JSON and exit")
    args = parser.parse_args(argv)
    data_dir = Path(args.data_dir)

    if args.report:
        print(json.dumps(mismatch_report(), indent=2))
        return 0
    result = validate(data_dir)
    for name, info in result["files"].items():
        print(f"{name:28s} rows={info['rows']:5d} duplicate_keys={info['duplicate_keys']} invalid_values={info['invalid_values']}")
    for warning in result["warnings"]:
        print("WARNING:", warning)
    for error in result["errors"][:50]:
        print("ERROR:", error, file=sys.stderr)
    if len(result["errors"]) > 50:
        print(f"... {len(result['errors']) - 50} more errors", file=sys.stderr)
    if result["errors"]:
        print(f"Validation failed: {len(result['errors'])} problem(s). Nothing was imported.", file=sys.stderr)
        return 1
    if args.dry_run:
        print("Dry run OK: CSV files are valid. No database was touched.")
        return 0

    from app.database.config import DatabaseConfigurationError, DatabaseProvider, DatabaseSettings
    from app.database.connection import DatabaseConnectionError

    try:
        provider = DatabaseSettings.from_environment().provider
        if provider is DatabaseProvider.SQLITE and not args.allow_sqlite:
            print("DATABASE_PROVIDER is sqlite. Set DATABASE_PROVIDER=sqlserver for Azure SQL, or pass "
                  "--allow-sqlite to import into the local SQLite database.", file=sys.stderr)
            return 1
        outcome = run_import(data_dir)
    except (DatabaseConfigurationError, DatabaseConnectionError) as error:
        print(f"Import failed: {error}", file=sys.stderr)
        return 1
    except Exception as error:  # noqa: BLE001 - the transaction was rolled back; show a safe summary
        print(f"Import failed and was rolled back: {type(error).__name__}", file=sys.stderr)
        return 1
    print(f"{'table':24s}{'before':>8s}{'after':>8s}{'imported':>10s}")
    for table in TABLE_COUNTS:
        print(f"{table:24s}{outcome['before'][table]:8d}{outcome['after'][table]:8d}{outcome['imported'][table]:10d}")
    print("Rows already present are skipped (re-running is safe). Failed rows: 0 (any failure rolls the phase back).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
