"""Generate the evaluation report from the ground-truth files (no model, no fabricated numbers).

    python -m scripts.evaluate_all [--output-dir reports]

Measures the deterministic engines that power the app: Pre-Bill rules (detection, false
flags, variance amounts) and Collections analytics (ageing, DSO, reply classification).
LLM-path accuracy and cost are reported as "not measured" because no model credentials
are available here; run scripts/evaluate_collections.py with LLM_* set to measure them.
"""
import argparse
import csv
import json
import tempfile
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import agents  # noqa: F401
from agents.collections.rules_classifier import classify
from app.config import DATA_DIR
from app.services.collections_service import CollectionsService
from app.services.repository import Repository
from scripts import evaluate_prebill


def _csv(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _rate(n, d):
    return round(n / d, 4) if d else None


def collections_metrics(data_dir: Path) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        repo = Repository(Path(tmp) / "eval.db")
        repo.seed_from_files(data_dir)
        svc = CollectionsService(repo)
        svc.seed(data_dir)
        as_of = svc.default_as_of
        built = svc._build(as_of)
        mine = {i["invoice_id"]: i for a in built["accounts"] for i in a["_open"]}
        truth = _csv(data_dir / "evaluation" / "ground_truth_ageing.csv")
        days_ok = bucket_ok = amount_ok = 0
        for row in truth:
            got = mine.get(row["invoice_id"])
            if not got:
                continue
            days_ok += got["days_overdue"] == int(row["days_overdue"])
            bucket_ok += got["ageing_bucket"] == row["ageing_bucket"]
            amount_ok += abs(got["amount_outstanding"] - Decimal(row["amount_outstanding"])) <= Decimal("0.01")
        full_ok = sum(1 for r in truth if (g := mine.get(r["invoice_id"])) and g["days_overdue"] == int(r["days_overdue"])
                      and g["ageing_bucket"] == r["ageing_bucket"]
                      and abs(g["amount_outstanding"] - Decimal(r["amount_outstanding"])) <= Decimal("0.01"))
        by_customer = {a["customer_id"]: a for a in built["accounts"]}
        dso_truth = [r for r in _csv(data_dir / "evaluation" / "ground_truth_dso.csv")]
        dso_ok = 0
        for r in dso_truth:
            a = by_customer.get(r["customer_id"])
            got = Decimal(a["dso_days"]) if a else Decimal("0.00")
            dso_ok += abs(got - Decimal(r["dso_days"])) <= Decimal("0.01")
        replies = _csv(data_dir / "customer_replies.csv")
        cat_ok = date_ok = date_total = 0
        confusion = {}
        for r in replies:
            res = classify(r["body"])
            cat_ok += res["category"] == r["true_category"]
            confusion[(r["true_category"], res["category"])] = confusion.get((r["true_category"], res["category"]), 0) + 1
            if r["true_category"] == "promise_to_pay":
                date_total += 1
                date_ok += str(res["promised_date"]) == r["true_promised_date"]
        return {
            "as_of_date": as_of.isoformat(),
            "ageing": {"invoices": len(truth), "days_overdue_correct": days_ok, "bucket_correct": bucket_ok,
                       "amount_correct": amount_ok, "all_fields_correct": full_ok,
                       "accuracy": _rate(full_ok, len(truth))},
            "dso": {"customers": len(dso_truth), "correct_within_0_01": dso_ok, "accuracy": _rate(dso_ok, len(dso_truth))},
            "reply_classification": {"replies": len(replies), "category_correct": cat_ok,
                                     "accuracy": _rate(cat_ok, len(replies)),
                                     "promise_date_correct": date_ok, "promise_dates": date_total,
                                     "promise_date_accuracy": _rate(date_ok, date_total),
                                     "confusion": {f"{a}->{b}": n for (a, b), n in sorted(confusion.items())}},
        }


def build(data_dir: Path = DATA_DIR) -> dict:
    prebill = evaluate_prebill.run(data_dir)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dataset": str(data_dir.name),
        "engine": "deterministic rules (Python); no LLM used",
        "prebill": {k: prebill[k] for k in (
            "invoices_evaluated", "labelled_defect_instances", "detected_instances", "defect_detection_rate",
            "per_defect", "clean_invoices", "falsely_flagged_clean_invoices", "false_flag_rate",
            "variance_accuracy", "variance_checked", "decision_counts", "false_flag_examples")},
        "collections": collections_metrics(data_dir),
        "cost_per_invoice": {"rules_engine": "0.00 (no model calls)",
                             "llm_path": "not measured: no model credentials were available when this report was generated"},
        "notes": ["Ground-truth labels are read only by this evaluation script, never by the engines.",
                  "The Pre-Bill ground truth has 60 labelled defect instances; counts are small, so rates are coarse.",
                  "Caution: the rules and reply patterns were written after inspecting this synthetic, template-generated dataset, so 100% here is largely in-sample and is not evidence of accuracy on real invoices or free-text replies.",
                  "Held-out split: ground-truth files contain dev and test splits; this report covers all rows."],
    }


def markdown(r: dict) -> str:
    p, c = r["prebill"], r["collections"]
    pct = lambda v: "n/a" if v is None else f"{v * 100:.1f}%"
    lines = [f"# BillGuard evaluation report", "", f"Generated: {r['generated_at']}  ", f"Engine: {r['engine']}", "",
             "## Pre-Bill validation", "",
             f"- Invoices evaluated: {p['invoices_evaluated']}",
             f"- Defect detection rate: **{pct(p['defect_detection_rate'])}** ({p['detected_instances']}/{p['labelled_defect_instances']} labelled defects)",
             f"- False-flag rate: **{pct(p['false_flag_rate'])}** ({p['falsely_flagged_clean_invoices']}/{p['clean_invoices']} clean invoices flagged)",
             f"- Variance accuracy (price and quantity amounts): **{pct(p['variance_accuracy'])}** ({p['variance_checked']} checked)",
             f"- Decisions: {p['decision_counts']}", "", "| Defect | Labelled | Detected |", "|---|---|---|"]
    lines += [f"| {k} | {v['labelled']} | {v['detected']} |" for k, v in p["per_defect"].items()]
    if p["false_flag_examples"]:
        lines += ["", "False-flag examples (invoice, codes, decision): " + "; ".join(str(x) for x in p["false_flag_examples"])]
    lines += ["", "## Collections", "",
              f"- As-of date: {c['as_of_date']}",
              f"- Ageing accuracy (days, bucket, amount all correct): **{pct(c['ageing']['accuracy'])}** ({c['ageing']['all_fields_correct']}/{c['ageing']['invoices']})",
              f"- DSO accuracy (within 0.01 day): **{pct(c['dso']['accuracy'])}** ({c['dso']['correct_within_0_01']}/{c['dso']['customers']} customers)",
              f"- Reply classification accuracy: **{pct(c['reply_classification']['accuracy'])}** ({c['reply_classification']['category_correct']}/{c['reply_classification']['replies']})",
              f"- Promise-date extraction: {pct(c['reply_classification']['promise_date_accuracy'])} ({c['reply_classification']['promise_date_correct']}/{c['reply_classification']['promise_dates']})",
              "", "## Cost per invoice", "", f"- Rules engine: {r['cost_per_invoice']['rules_engine']}",
              f"- LLM path: {r['cost_per_invoice']['llm_path']}", "", "## Notes", ""]
    lines += [f"- {n}" for n in r["notes"]]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", default="reports")
    args = parser.parse_args()
    report = build()
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "evaluation_report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    (out / "evaluation_report.md").write_text(markdown(report), encoding="utf-8")
    print(markdown(report))
