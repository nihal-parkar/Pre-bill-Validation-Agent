"""Reproducible accuracy report for the deterministic Pre-Bill rules.

    python -m scripts.evaluation_report [--holdout-seed 777001]

Measures, per defect category and overall: accuracy, precision, recall, F1, false-positive and
false-negative rates and the confusion matrix, on (a) the shipped sample dataset and (b) a HOLDOUT
dataset generated fresh from a different random seed.

Honest limits, repeated in every report:
* Labels come from the synthetic data generator that injected the defects. They are NOT independent
  human labels, and the holdout comes from the same generator, so it checks overfitting to the
  shipped examples, not real-world accuracy.
* Only the 6 labelled defect types are measured; other rule codes have no labels here.
* The LLM, dispute-classification, collections and RAG-grounding accuracy need live model calls or
  separate labelled data and are NOT measured by this script.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import subprocess
import sys
import tempfile
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "backend"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from agents.prebill.context import add_related_invoices  # noqa: E402
from agents.prebill.rules_engine import evaluate  # noqa: E402
from app.services.repository import Repository  # noqa: E402
from scripts.evaluate_prebill import LABEL_TO_CODE  # noqa: E402


LIMITS = [
    "Labels come from the synthetic data generator that injected the defects. They are NOT independent human labels.",
    "The holdout comes from the same generator with another seed, so it checks overfitting to the shipped examples, not real-world accuracy.",
    "Only the 6 labelled defect types are measured; other rule codes have no labels in this dataset.",
    "LLM, dispute-classification, collections and RAG-grounding accuracy need live model calls or separate labelled data and are NOT measured here.",
    "quantity_overbilled precision is lowered because the rule checks CUMULATIVE quantity on a PO line, so it also flags the later invoice that pushes a line over its PO quantity, while the label marks only the invoice where the generator injected the excess (verified for INV-0016 vs INV-0015). Whether that extra flag is right is a business-rule question, not a measured error.",
]


def binary_metrics(tp: int, fp: int, fn: int, tn: int) -> dict:
    """Standard classification metrics; a ratio with no cases is None (not 0 or 1)."""
    def ratio(num: int, den: int) -> float | None:
        return round(num / den, 4) if den else None

    precision, recall = ratio(tp, tp + fp), ratio(tp, tp + fn)
    f1 = round(2 * precision * recall / (precision + recall), 4) if precision and recall else (0.0 if precision == 0 or recall == 0 else None)
    return {"confusion_matrix": {"tp": tp, "fp": fp, "fn": fn, "tn": tn}, "support_positive": tp + fn,
            "accuracy": ratio(tp + tn, tp + fp + fn + tn), "precision": precision, "recall": recall, "f1": f1,
            "false_positive_rate": ratio(fp, fp + tn), "false_negative_rate": ratio(fn, fn + tp)}


def evaluate_dataset(data_dir: Path) -> dict:
    labels: dict[str, set[str]] = defaultdict(set)
    with open(data_dir / "evaluation" / "ground_truth_labels.csv", newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            labels[row["invoice_id"]].add(LABEL_TO_CODE[row["defect_label"]])
    counts = {code: dict(tp=0, fp=0, fn=0, tn=0) for code in LABEL_TO_CODE.values()}
    overall = dict(tp=0, fp=0, fn=0, tn=0)
    with tempfile.TemporaryDirectory() as tmp:
        repo = Repository(Path(tmp) / "eval.db")
        repo.seed_from_files(data_dir)
        invoices = [item["invoice_id"] for item in repo.list_invoices(limit=1_000_000)]
        for invoice_id in invoices:
            result = evaluate(add_related_invoices(repo, repo.get_invoice(invoice_id)))
            flagged = {v["code"] for v in result["variances"]} & set(counts)
            truth = labels.get(invoice_id, set())
            for code, cell in counts.items():
                key = ("tp" if code in truth else "fp") if code in flagged else ("fn" if code in truth else "tn")
                cell[key] += 1
            key = ("tp" if truth else "fp") if flagged else ("fn" if truth else "tn")
            overall[key] += 1
    return {"dataset": str(data_dir.name), "invoices": len(invoices),
            "labelled_defect_invoices": sum(1 for v in labels.values() if v),
            "overall_defect_detection": binary_metrics(**overall),
            "per_category": {code: binary_metrics(**cell) for code, cell in counts.items()}}


def rules_version() -> str:
    return hashlib.sha256((ROOT / "agents" / "prebill" / "rules_engine.py").read_bytes()).hexdigest()[:12]


def build_report(holdout_seed: int, holdout_dir: Path | None = None) -> dict:
    datasets = {"shipped_sample": evaluate_dataset(ROOT / "data_improved")}
    with tempfile.TemporaryDirectory() as tmp:
        target = holdout_dir or Path(tmp) / "holdout"
        subprocess.run([sys.executable, str(ROOT / "scripts" / "generate_dataset.py"), "--seed", str(holdout_seed),
                        "--output-dir", str(target)], check=True, capture_output=True, text=True)
        datasets["holdout_generated"] = {**evaluate_dataset(target), "seed": holdout_seed,
                                         "reproduce": f"python scripts/generate_dataset.py --seed {holdout_seed} --output-dir <dir>"}
    return {"evaluated_on": datetime.now(UTC).isoformat(), "engine": "deterministic rules (no LLM)",
            "rules_version": rules_version(), "datasets": datasets,
            "limits": LIMITS}


def to_markdown(report: dict) -> str:
    out = ["# Pre-Bill rules evaluation", "", f"Evaluated: {report['evaluated_on']}  |  Rules version: `{report['rules_version']}`", ""]
    for name, data in report["datasets"].items():
        m = data["overall_defect_detection"]
        out += [f"## {name} ({data['invoices']} invoices, {data['labelled_defect_invoices']} with labelled defects)", "",
                f"Overall: accuracy {m['accuracy']}, precision {m['precision']}, recall {m['recall']}, F1 {m['f1']}, "
                f"FPR {m['false_positive_rate']}, FNR {m['false_negative_rate']}, confusion {m['confusion_matrix']}", "",
                "| Category | Support | Accuracy | Precision | Recall | F1 | FPR | FNR | Confusion (tp/fp/fn/tn) |", "|---|---|---|---|---|---|---|---|---|"]
        for code, c in data["per_category"].items():
            cm = c["confusion_matrix"]
            out.append(f"| {code} | {c['support_positive']} | {c['accuracy']} | {c['precision']} | {c['recall']} | {c['f1']} | "
                       f"{c['false_positive_rate']} | {c['false_negative_rate']} | {cm['tp']}/{cm['fp']}/{cm['fn']}/{cm['tn']} |")
        out.append("")
    out += ["## Limits", ""] + [f"- {line}" for line in report["limits"]]
    return "\n".join(out) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--holdout-seed", type=int, default=777001)
    parser.add_argument("--out", default=str(ROOT / "reports" / "evaluation"))
    args = parser.parse_args()
    report = build_report(args.holdout_seed)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "prebill_evaluation.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (out / "prebill_evaluation.md").write_text(to_markdown(report), encoding="utf-8")
    print(to_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
