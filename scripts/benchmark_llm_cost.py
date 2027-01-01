"""LLM cost benchmark for BillGuard.   python scripts/benchmark_llm_cost.py [--usage-log FILE]

Two honest parts:
1. PROMPT SIZE (always runs, no Azure): builds the real prompts BillGuard sends for representative
   cases from the sample dataset and ESTIMATES input tokens (about 4 characters per token). Output
   tokens are an ASSUMPTION you can change. Nothing here is measured usage.
2. MEASURED USAGE (only with --usage-log): real provider-reported tokens from a log written by live
   runs with LLM_USAGE_LOG_PATH set. Cached tokens, per-invoice cost, retry overhead and latency come
   only from this part.
Cache savings are NOT estimated unless a verified cached-input price exists in config/llm_pricing.json.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "backend"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from integrations.azure_foundry.cost import PriceBook, PricingError, compute_cost, estimate_tokens_from_text  # noqa: E402
from integrations.azure_foundry.usage_log import read_records  # noqa: E402
from integrations.azure_foundry.usage_report import summarize  # noqa: E402

AZURE_MIN_CACHEABLE_PREFIX_TOKENS = 1024  # documented minimum prompt size for Azure OpenAI prompt caching
ASSUMED_OUTPUT_TOKENS = {"prebill_simple": 400, "prebill_complex": 900, "discrepancy_analysis": 900,
                         "collections_draft": 350, "reply_classification": 120}


def build_cases() -> tuple[list[dict], list[dict]]:
    """Real prompts from real builders. Returns (cases, not_benchmarked)."""
    from agents.collections.reminder_generator import SYSTEM_PROMPT as DRAFT_SYSTEM, DraftPurpose, DraftRequest, ReminderGenerator
    from agents.collections.schemas import ActionType
    from agents.collections.reply_classifier import SYSTEM_PROMPT as CLASSIFY_SYSTEM, CustomerReply, CustomerReplyClassifier
    from agents.prebill.context import add_related_invoices
    from agents.prebill.llm_agent import PROMPT, LLMAnswer, model_input
    from agents.prebill.rules_engine import evaluate
    from app.services.repository import Repository

    cases: list[dict] = []
    skipped: list[dict] = []
    with tempfile.TemporaryDirectory() as tmp:
        repo = Repository(Path(tmp) / "bench.db")
        repo.seed_from_files(ROOT / "data_improved")
        records = []
        for item in repo.list_invoices(limit=100000):
            record = add_related_invoices(repo, repo.get_invoice(item["invoice_id"]))
            records.append((record, evaluate(record)["variances"]))
        clean = min((r for r in records if not r[1]), key=lambda r: len(r[0].get("lines") or []))
        biggest = max(records, key=lambda r: len(r[0].get("lines") or []))
        flagged = max((r for r in records if r[1]), key=lambda r: len(r[1]))
        system = PROMPT + json.dumps(LLMAnswer.model_json_schema())
        for name, (record, _variances) in (("prebill_simple", clean), ("prebill_complex", biggest), ("discrepancy_analysis", flagged)):
            cases.append({"case": name, "system": system, "user": model_input(record)})
    request = DraftRequest(customer_id="CUST-0001", invoice_ids=["INV-0001"], recipient_email="billguard.test@example.com",
                           purpose=DraftPurpose.COLLECTION_REMINDER, action=ActionType.REMINDER, context="Invoice INV-0001 for INR 33510.40 was due on 2026-04-18 and is 12 days overdue.")
    cases.append({"case": "collections_draft", "system": DRAFT_SYSTEM, "user": ReminderGenerator._build_user_prompt(request)})
    reply = CustomerReply(reply_id="R-1", customer_id="CUST-0001", invoice_id="INV-0001", received_date=date(2026, 5, 1),
                          subject="Re: Invoice INV-0001", body="We dispute line 2; the price does not match our PO. Please send a credit note.")
    cases.append({"case": "reply_classification", "system": CLASSIFY_SYSTEM, "user": CustomerReplyClassifier._build_user_prompt(reply)})
    skipped.append({"case": "document_extraction", "reason": "Azure Document Intelligence is billed per page, not per LLM token; it makes no LLM call"})
    skipped.append({"case": "rag_retrieval", "reason": "evidence/guardrail retrieval makes no LLM call; retrieved text only adds to the prebill prompt sizes above"})
    return cases, skipped


def benchmark(book: PriceBook, deployments: list[str]) -> dict:
    cases, skipped = build_cases()
    rows = []
    for case in cases:
        system_tokens = estimate_tokens_from_text(case["system"])
        user_tokens = estimate_tokens_from_text(case["user"])
        out_tokens = ASSUMED_OUTPUT_TOKENS[case["case"]]
        per_model = {}
        for deployment in deployments:
            try:
                cost = compute_cost(book.price_for(deployment), system_tokens + user_tokens, out_tokens)
            except PricingError as error:
                per_model[deployment] = {"error": str(error)}
                continue
            per_model[deployment] = {"estimated_cost_usd": cost.total, "estimated_cost_inr": book.to_inr(cost.total)}
        rows.append({
            "case": case["case"], "estimated_input_tokens": system_tokens + user_tokens,
            "static_prefix_tokens_estimate": system_tokens, "assumed_output_tokens": out_tokens,
            "static_prefix_share": round(system_tokens / (system_tokens + user_tokens), 3),
            "prefix_meets_azure_1024_token_cache_minimum": system_tokens >= AZURE_MIN_CACHEABLE_PREFIX_TOKENS,
            "cost_by_deployment": per_model,
        })
    return {"kind": "ESTIMATE (characters/4 and assumed output); not measured usage", "cases": rows, "not_benchmarked": skipped}


def render_markdown(report: dict) -> str:
    lines = ["# LLM cost benchmark", "", f"Generated: {report['generated_at']}", "",
             f"**{report['prompt_size_benchmark']['kind']}**", "",
             "| Case | Est. input tokens | Static prefix tokens | Prefix >= 1024 (cacheable) | Assumed output | " + " | ".join(report["deployments"]) + " |",
             "|---|---|---|---|---|" + "---|" * len(report["deployments"])]
    for row in report["prompt_size_benchmark"]["cases"]:
        costs = []
        for dep in report["deployments"]:
            cell = row["cost_by_deployment"].get(dep, {})
            costs.append("n/a (" + cell["error"] + ")" if "error" in cell else f"${cell['estimated_cost_usd']:.6f} (Rs {cell['estimated_cost_inr']:.4f})")
        lines.append(f"| {row['case']} | {row['estimated_input_tokens']} | {row['static_prefix_tokens_estimate']} | "
                     f"{'yes' if row['prefix_meets_azure_1024_token_cache_minimum'] else 'no'} | {row['assumed_output_tokens']} | " + " | ".join(costs) + " |")
    lines += ["", "Not benchmarked: " + "; ".join(f"{s['case']} ({s['reason']})" for s in report["prompt_size_benchmark"]["not_benchmarked"]), "",
              "## Prompt caching", "", report["prompt_caching"], "", "## Measured usage", ""]
    measured = report["measured_usage"]
    lines.append(measured if isinstance(measured, str) else "```json\n" + json.dumps(measured, indent=2) + "\n```")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--usage-log", help="JSONL written by live runs (LLM_USAGE_LOG_PATH)")
    parser.add_argument("--invoices-per-month", type=int, help="your real monthly volume (never guessed)")
    parser.add_argument("--deployments", nargs="+", default=["gpt-4.1-nano", "gpt-6-luna"])
    parser.add_argument("--out", default=str(ROOT / "reports" / "benchmarks"))
    args = parser.parse_args(argv)
    book = PriceBook.load()
    report = {
        "generated_at": datetime.now(UTC).isoformat(), "deployments": args.deployments,
        "pricing": {d: {k: v for k, v in vars(book.price_for(d)).items()} for d in args.deployments},
        "prompt_size_benchmark": benchmark(book, args.deployments),
        "prompt_caching": ("NOT MEASURED. Cache savings need real usage from a deployment that supports prompt caching "
                           "(cached_tokens in the provider response) and a verified cached-input price. Neither is in this repository, "
                           "so no saving is claimed. Run live calls with LLM_USAGE_LOG_PATH set, then pass --usage-log."),
        "measured_usage": "No usage log supplied: nothing measured.",
    }
    if args.usage_log:
        report["measured_usage"] = summarize(read_records(args.usage_log), book, invoices_per_month=args.invoices_per_month)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "llm_cost_benchmark.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (out / "llm_cost_benchmark.md").write_text(render_markdown(report), encoding="utf-8")
    print(render_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
