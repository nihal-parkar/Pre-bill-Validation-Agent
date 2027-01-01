"""Token cost maths and the usage log. No network, no Azure."""

import json
from types import SimpleNamespace

import pytest

from integrations.azure_foundry import usage_log
from integrations.azure_foundry.cost import (
    PriceBook, PricingError, Price, compute_cost, estimate_tokens_from_text,
)

PRICE = Price("d", "m", "azure_openai", 0.10, 0.40, None, "test-source", "2026-12-29")
PRICE_WITH_CACHE = Price("d", "m", "azure_openai", 0.10, 0.40, 0.025, "test-source", "2026-12-29")


def test_cost_uses_per_million_prices_for_input_and_output():
    cost = compute_cost(PRICE, 1_000_000, 500_000)
    assert cost.input_cost == pytest.approx(0.10)
    assert cost.output_cost == pytest.approx(0.20)
    assert cost.total == pytest.approx(0.30)
    assert cost.kind == "estimated"


def test_cached_tokens_are_not_double_counted_when_cached_price_is_known():
    cost = compute_cost(PRICE_WITH_CACHE, 1_000_000, 0, cached_input_tokens=400_000)
    assert cost.uncached_input_tokens == 600_000 and cost.cached_input_tokens == 400_000
    assert cost.input_cost == pytest.approx(0.06)        # 600k at $0.10/M
    assert cost.cached_input_cost == pytest.approx(0.01)  # 400k at $0.025/M
    assert cost.total == pytest.approx(0.07)
    assert cost.assumptions == ()


def test_unknown_cached_price_is_priced_as_input_and_flagged_as_an_upper_bound():
    cost = compute_cost(PRICE, 1_000_000, 0, cached_input_tokens=400_000)
    assert cost.total == pytest.approx(0.10)  # same as no caching: nothing is guessed
    assert "upper bound" in cost.assumptions[0]


@pytest.mark.parametrize("args", [(None, 1, 0), (1, None, 0), (-1, 1, 0), (1, -1, 0), (10, 1, 11), (1.5, 1, 0), (True, 1, 0)])
def test_invalid_or_unknown_token_counts_are_rejected(args):
    with pytest.raises(PricingError):
        compute_cost(PRICE, *args)


def test_zero_tokens_cost_nothing():
    assert compute_cost(PRICE, 0, 0).total == 0


def test_price_book_loads_sourced_prices_and_refuses_unknown_deployments():
    book = PriceBook.load()
    nano = book.price_for("gpt-4.1-nano")
    assert nano.input_per_million == 0.10 and nano.output_per_million == 0.40
    assert nano.source and nano.verified_on == "2026-12-29" and nano.cached_input_per_million is None
    with pytest.raises(PricingError, match="no price configured"):
        book.price_for("some-unpriced-deployment")
    assert book.to_inr(1.0) == pytest.approx(95.0)


def test_price_book_rejects_an_entry_without_a_source():
    book = PriceBook({"deployments": {"x": {"input_per_million": 1, "output_per_million": 1, "verified_on": "2026-01-01"}}})
    with pytest.raises(PricingError, match="source"):
        book.price_for("x")


def test_missing_pricing_file_is_reported_without_a_traceback_leak(tmp_path):
    with pytest.raises(PricingError, match="could not be read"):
        PriceBook.load(tmp_path / "nope.json")


def test_token_estimate_is_only_a_rough_size():
    assert estimate_tokens_from_text("") == 0
    assert estimate_tokens_from_text("abcd") == 1 and estimate_tokens_from_text("a" * 41) == 11


def test_usage_log_is_off_by_default_and_never_stores_text(tmp_path, monkeypatch):
    monkeypatch.delenv("LLM_USAGE_LOG_PATH", raising=False)
    assert usage_log.record_call(deployment="d", tier="low", purpose="p", input_tokens=1,
                                 cached_input_tokens=0, output_tokens=1, latency_seconds=0.1) is None
    path = tmp_path / "u.jsonl"
    monkeypatch.setenv("LLM_USAGE_LOG_PATH", str(path))
    monkeypatch.setenv("LLM_USAGE_HASH_SALT", "salt")
    with usage_log.reference_context("INV-0001"), usage_log.attempt_context(2):
        usage_log.record_call(deployment="gpt-4.1-nano", tier="low", purpose="prebill", input_tokens=100,
                              cached_input_tokens=20, output_tokens=30, latency_seconds=0.5)
    row = json.loads(path.read_text().splitlines()[0])
    assert row["total_tokens"] == 130 and row["attempt_number"] == 2 and row["cached_input_tokens"] == 20
    assert row["reference"] == usage_log.safe_reference("INV-0001") and "INV-0001" not in json.dumps(row)
    assert set(row) >= {"timestamp", "deployment", "provider", "purpose", "latency_seconds"}


def test_a_log_write_failure_never_breaks_the_model_call(tmp_path, monkeypatch):
    blocked = tmp_path / "file"
    blocked.write_text("x")
    monkeypatch.setenv("LLM_USAGE_LOG_PATH", str(blocked / "sub" / "u.jsonl"))  # parent is a file
    assert usage_log.record_call(deployment="d", tier=None, purpose="p", input_tokens=1,
                                 cached_input_tokens=None, output_tokens=1, latency_seconds=0.0) is None


def test_foundry_client_records_cached_tokens(tmp_path, monkeypatch):
    from integrations.azure_foundry.client import FoundryClient, FoundryOptions
    from app.config import FoundrySettings

    monkeypatch.setenv("LLM_USAGE_LOG_PATH", str(tmp_path / "u.jsonl"))
    response = SimpleNamespace(
        status="completed", id="r1", output_text='{"ok": true}', incomplete_details=None,
        usage=SimpleNamespace(input_tokens=2000, output_tokens=50, input_tokens_details=SimpleNamespace(cached_tokens=1536)),
    )
    sdk = SimpleNamespace(responses=SimpleNamespace(create=lambda **_k: response))
    client = FoundryClient(FoundrySettings("https://x/openai/v1/", "k", "high-dep", "low-dep"), FoundryOptions.from_env({}), sdk_client=sdk)
    result = client.respond("system", "user", tier="low", purpose="unit-test")
    assert (result.input_tokens, result.cached_input_tokens, result.output_tokens) == (2000, 1536, 50)
    row = json.loads((tmp_path / "u.jsonl").read_text().splitlines()[0])
    assert row["deployment"] == "low-dep" and row["cached_input_tokens"] == 1536
