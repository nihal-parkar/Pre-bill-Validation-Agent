import pytest

from integrations.azure_foundry.cost import PriceBook
from integrations.azure_foundry.usage_report import summarize

BOOK = PriceBook.load()


def row(deployment="gpt-4.1-nano", purpose="prebill", inp=1000, out=200, cached=0, attempt=1, ref="r1", latency=1.0):
    return {"deployment": deployment, "purpose": purpose, "input_tokens": inp, "output_tokens": out,
            "cached_input_tokens": cached, "attempt_number": attempt, "reference": ref, "latency_seconds": latency}


def test_summary_aggregates_cost_by_model_task_and_invoice():
    report = summarize([row(ref="a"), row(ref="a"), row(deployment="gpt-6-luna", purpose="risk", ref="b", out=1000)], BOOK)
    nano_cost = 1000 / 1e6 * 0.10 + 200 / 1e6 * 0.40
    assert report["calls"] == 3
    assert report["by_model"]["gpt-4.1-nano"]["estimated_cost_usd"] == pytest.approx(2 * nano_cost)
    assert report["by_task"]["risk"]["output_tokens"] == 1000
    assert report["invoices_with_reference"] == 2 and report["cost_per_invoice_usd"] is not None
    assert report["average_latency_seconds"] == 1.0 and report["kind"].startswith("estimated")


def test_retry_overhead_and_monthly_estimate():
    report = summarize([row(ref="a"), row(ref="a", attempt=2)], BOOK, invoices_per_month=1000)
    assert report["totals"]["retry_calls"] == 1
    assert report["retry_overhead_share"] == pytest.approx(0.5)
    assert report["monthly_estimate_usd"] == pytest.approx(report["cost_per_invoice_usd"] * 1000)
    assert summarize([row()], BOOK)["monthly_estimate_usd"] is None  # no volume given: nothing invented


def test_cached_tokens_are_reported_separately_and_unpriced_models_are_left_out():
    report = summarize([row(inp=2000, cached=1500), row(deployment="mystery-model")], BOOK)
    assert report["totals"]["cached_input_tokens"] == 1500 and report["totals"]["input_tokens"] == 2000
    assert "mystery-model" in report["skipped_unpriced"] and report["calls"] == 1


def test_missing_token_counts_are_skipped_not_guessed():
    report = summarize([row(inp=None)], BOOK)
    assert report["calls"] == 0 and "gpt-4.1-nano" in report["skipped_unpriced"]


def test_benchmark_builds_real_prompts_and_never_claims_cache_savings():
    from scripts.benchmark_llm_cost import benchmark
    result = benchmark(BOOK, ["gpt-4.1-nano", "gpt-6-luna"])
    names = {c["case"] for c in result["cases"]}
    assert names == {"prebill_simple", "prebill_complex", "discrepancy_analysis", "collections_draft", "reply_classification"}
    assert all(c["estimated_input_tokens"] > c["static_prefix_tokens_estimate"] > 0 for c in result["cases"])
    complex_case = next(c for c in result["cases"] if c["case"] == "prebill_complex")
    simple_case = next(c for c in result["cases"] if c["case"] == "prebill_simple")
    assert complex_case["estimated_input_tokens"] > simple_case["estimated_input_tokens"]
    assert {s["case"] for s in result["not_benchmarked"]} == {"document_extraction", "rag_retrieval"}
    assert "ESTIMATE" in result["kind"]
