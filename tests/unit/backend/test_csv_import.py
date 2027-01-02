"""CSV import script: validation, mismatch coverage and an SQLite round trip (no Azure needed)."""

from __future__ import annotations

import csv
import shutil
from pathlib import Path

import pytest

from scripts import import_csv_to_azure_sql as imp

DATA = Path(__file__).resolve().parents[3] / "data_improved"


def test_real_dataset_is_valid_and_warns_about_repeated_invoice_numbers():
    result = imp.validate(DATA)
    assert result["errors"] == []
    assert result["files"]["invoices.csv"]["rows"] == 410
    assert any("invoice numbers" in w for w in result["warnings"])


def test_every_csv_column_has_a_documented_disposition():
    for name in imp.ORDER:
        header, _ = imp.read_csv(DATA / name)
        spec = imp.SPEC[name]
        known = set(spec["stored"]) | set(spec["folded"]) | set(spec["not_stored"])
        assert set(header) == known, name


def test_validation_detects_problems(tmp_path):
    shutil.copytree(DATA, tmp_path / "d", ignore=shutil.ignore_patterns("runtime", "acceptance_certificates", "evaluation"))
    d = tmp_path / "d"
    header, rows = imp.read_csv(d / "payments.csv")
    rows[0]["amount_paid"] = "12.345"          # too many decimals
    rows[1]["payment_date"] = "05/01/2026"     # not ISO
    rows[2]["invoice_id"] = "INV-NOPE"         # orphan
    rows[3] = dict(rows[4])                    # duplicate key
    with (d / "payments.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=header)
        w.writeheader()
        w.writerows(rows)
    text = "\n".join(imp.validate(d)["errors"])
    for needle in ("amount_paid", "payment_date", "missing invoices.csv.invoice_id", "duplicate key"):
        assert needle in text


def test_unknown_column_is_reported_not_dropped(tmp_path):
    shutil.copytree(DATA, tmp_path / "d", ignore=shutil.ignore_patterns("runtime", "acceptance_certificates", "evaluation"))
    path = tmp_path / "d" / "customers.csv"
    header, rows = imp.read_csv(path)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=header + ["surprise"])
        w.writeheader()
        w.writerows({**r, "surprise": "x"} for r in rows)
    assert any("no documented mapping: surprise" in e for e in imp.validate(tmp_path / "d")["errors"])


def test_dry_run_touches_no_database(monkeypatch, capsys):
    monkeypatch.setattr(imp, "run_import", lambda *_: pytest.fail("must not import in dry-run"))
    assert imp.main(["--dry-run", "--data-dir", str(DATA)]) == 0
    assert "No database was touched" in capsys.readouterr().out


def test_refuses_sqlite_without_flag(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("DATABASE_PROVIDER", "sqlite")
    assert imp.main(["--data-dir", str(DATA)]) == 1
    assert "--allow-sqlite" in capsys.readouterr().err


def test_import_into_sqlite_loads_expected_counts_and_is_idempotent(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_PROVIDER", "sqlite")
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "t.db"))
    first = imp.run_import(DATA)["imported"]
    assert first == {"customers": 15, "purchase_orders": 300, "invoices": 410, "shipments": 300, "acceptances": 290,
                     "payments": 323, "collection_activities": 18, "customer_replies": 25,
                     "customer_contacts": 15, "released_invoices": 352}
    assert set(imp.run_import(DATA)["imported"].values()) == {0}
