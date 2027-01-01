"""Offline benchmark: how many prompt tokens does the optional history context add?

    python scripts/benchmark_learning_context.py [--out reports/benchmarks/learning_context_benchmark.json]

Builds the REAL Pre-Bill model input (agents.prebill.llm_agent.model_input) for sample invoices with 0 and with N
verified cases of the same customer, and ESTIMATES tokens (about 4 characters per token). No Azure or model call is
made and nothing here is measured provider usage. It also counts how many invoices the deterministic rules clear
without any model call, which is the real token saving of the routing design.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "backend"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from agents.prebill.context import add_related_invoices  # noqa: E402
from agents.prebill.llm_agent import model_input  # noqa: E402
from agents.prebill.rules_engine import evaluate  # noqa: E402
from app.services.repository import Repository  # noqa: E402
from integrations.azure_foundry.cost import estimate_tokens_from_text  # noqa: E402


def case(n: int) -> dict:
    return {"kind": "verified_historical_case", "case_ref": f"case-{n}", "trust": "supporting_reference_only",
            "final_outcome": "discrepancy", "verified_discrepancy_codes": ["price_mismatch"], "amount_band": "10k-100k",
            "owner_note": "Customer agreed a new price in writing."}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / "reports" / "benchmarks" / "learning_context_benchmark.json"))
    parser.add_argument("--sample", type=int, default=60)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        repo = Repository(Path(tmp) / "bench.db")
        repo.seed_from_files(ROOT / "data_improved")
        ids = [row["invoice_id"] for row in repo.list_invoices(limit=args.sample, offset=0)]
        records = [add_related_invoices(repo, repo.get_invoice(i)) for i in ids]
    decisions = [evaluate(r)["decision"] for r in records]
    cleared = sum(d == "passed" for d in decisions)
    base = [estimate_tokens_from_text(model_input(r)) for r in records]
    rows = {"invoices_sampled": len(records), "cleared_by_rules_without_any_model_call": cleared,
            "needs_model_review": len(records) - cleared, "estimated": True, "chars_per_token": 4, "scenarios": {}}
    for n in (0, 1, 3):
        evidence = [case(i) for i in range(n)] or None
        toks = [estimate_tokens_from_text(model_input(r, invoice_evidence=evidence)) for r in records]
        rows["scenarios"][f"{n}_historical_cases"] = {
            "mean_input_tokens": round(statistics.mean(toks), 1), "added_vs_no_history": round(statistics.mean(t - b for t, b in zip(toks, base)), 1)}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(rows, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
