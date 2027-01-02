"""Evaluate the deterministic Pre-Bill rules engine against ground-truth labels.

Usage: python -m scripts.evaluate_prebill [--output reports/prebill_evaluation.json]
Uses a temporary database; labels are read only here, never by the engine.
"""
import argparse
import csv
import json
import tempfile
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import agents  # noqa: F401  (puts backend/ on sys.path)
from agents.prebill.context import add_related_invoices
from agents.prebill.rules_engine import evaluate
from app.config import DATA_DIR
from app.services.repository import Repository

LABEL_TO_CODE = {
    "Price mismatch": "price_mismatch",
    "Quantity over-billed": "quantity_overbilled",
    "Freight charged when contract includes freight": "freight_when_included",
    "Missing acceptance certificate": "missing_acceptance",
    "Wrong payment terms": "wrong_payment_terms",
    "Duplicate invoice": "duplicate_invoice",
}


def run(data_dir: Path = DATA_DIR) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        repo = Repository(Path(tmp) / "eval.db")
        repo.seed_from_files(data_dir)
        labels = defaultdict(set)
        expected_values = {}
        with open(data_dir / "evaluation" / "ground_truth_labels.csv", newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                code = LABEL_TO_CODE[row["defect_label"]]
                labels[row["invoice_id"]].add(code)
                expected_values[(row["invoice_id"], code)] = row
        invoices = repo.list_invoices(limit=100000)
        per_code = defaultdict(lambda: {"labelled": 0, "detected": 0})
        clean = flagged_clean = 0
        missed, extra_flags = [], []
        decisions = defaultdict(int)
        variance_ok = variance_total = 0
        for summary in invoices:
            rec = add_related_invoices(repo, repo.get_invoice(summary["invoice_id"]))
            res = evaluate(rec)
            decisions[res["decision"]] += 1
            found = {v["code"] for v in res["variances"]}
            truth = labels.get(summary["invoice_id"], set())
            for code in truth:
                per_code[code]["labelled"] += 1
                if code in found:
                    per_code[code]["detected"] += 1
                else:
                    missed.append((summary["invoice_id"], code))
            if truth:
                # variance accuracy: price/quantity money amounts vs ground truth values
                for code in truth & {"price_mismatch", "quantity_overbilled"}:
                    row = expected_values[(summary["invoice_id"], code)]
                    po_line = next((l for l in rec["po"]["lines"] if l["po_line_id"] == row["po_line_id"]), None)
                    inv_line = next((l for l in rec["lines"] if l["po_line_id"] == row["po_line_id"]), None)
                    if not po_line or not inv_line:
                        continue
                    variance_total += 1
                    if code == "price_mismatch":
                        want = (Decimal(row["actual_incorrect_value"]) - Decimal(row["expected_correct_value"])) * Decimal(inv_line["quantity"])
                    else:
                        want = (Decimal(row["actual_incorrect_value"]) - Decimal(row["expected_correct_value"])) * Decimal(po_line["unit_price"])
                    got = next((Decimal(v["amount"]) for v in res["variances"] if v["code"] == code), None)
                    if got is not None and abs(got - want) <= Decimal("0.01"):
                        variance_ok += 1
            else:
                clean += 1
                if res["decision"] != "passed":
                    flagged_clean += 1
                    extra_flags.append((summary["invoice_id"], sorted(found), res["decision"]))
        labelled_invoices = len(labels)
        detected_instances = sum(v["detected"] for v in per_code.values())
        total_instances = sum(v["labelled"] for v in per_code.values())
        return {
            "invoices_evaluated": len(invoices),
            "labelled_defect_instances": total_instances,
            "detected_instances": detected_instances,
            "defect_detection_rate": round(detected_instances / total_instances, 4) if total_instances else None,
            "per_defect": {k: dict(v) for k, v in sorted(per_code.items())},
            "clean_invoices": clean,
            "falsely_flagged_clean_invoices": flagged_clean,
            "false_flag_rate": round(flagged_clean / clean, 4) if clean else None,
            "variance_accuracy": round(variance_ok / variance_total, 4) if variance_total else None,
            "variance_checked": variance_total,
            "decision_counts": dict(decisions),
            "missed": missed[:50],
            "false_flag_examples": extra_flags[:50],
            "engine": "rules (deterministic, no LLM cost)",
            "cost_per_invoice": "0.00 (no model calls)",
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="reports/prebill_evaluation.json")
    args = parser.parse_args()
    report = run()
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k not in ("missed", "false_flag_examples")}, indent=2))
