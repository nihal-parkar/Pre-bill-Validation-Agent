"""Simple/Frontier routing, fallback and failure handling. No network: fake clients only."""

import pytest

from agents.collections.llm_client import FakeLLMClient, LLMError, LLMUnavailableError, get_client
from agents.prebill.llm_agent import LLMPrebillAgent
from integrations.azure_foundry.model_config import ModelsConfig, TierConfig
from integrations.azure_foundry.model_router import ModelRouter, ModelRouterError, choose_tier

ANSWER = {"ok": True}
ENV_NAMES = [f"{t}_MODEL_{s}" for t in ("SIMPLE", "FRONTIER")
             for s in ("ENDPOINT", "API_KEY", "DEPLOYMENT", "API_VERSION", "TIMEOUT_SECONDS",
                       "PRICE_INPUT_PER_1K", "PRICE_OUTPUT_PER_1K")]
ENV_NAMES += ["AZURE_AI_FOUNDRY_ENDPOINT", "AZURE_AI_FOUNDRY_API_KEY", "AZURE_AI_FOUNDRY_DEPLOYMENT",
              "LLM_ENDPOINT", "LLM_API_KEY", "LLM_MODEL", "MODEL_FALLBACK_TO_FRONTIER", "MODEL_MAX_RETRIES"]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


class Client:
    def __init__(self, results, usage=None):
        self.results, self.calls, self.last_usage = list(results), 0, usage or {}

    def complete_json(self, system, user, purpose="x"):
        self.calls += 1
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def router(simple=None, frontier=None, **config):
    cfg = ModelsConfig(TierConfig("simple"), TierConfig("frontier", price_input_per_1k=1.0, price_output_per_1k=2.0),
                       **config)
    return ModelRouter({"simple": simple, "frontier": frontier}, cfg, sleep=lambda _s: None)


def test_simple_task_goes_to_simple_and_complex_to_frontier():
    s, f = Client([ANSWER]), Client([ANSWER, ANSWER, ANSWER])
    r = router(s, f)
    r.complete_json("a", "b", purpose="reply_classification")
    assert (s.calls, f.calls) == (1, 0)
    r.complete_json("a", "b", task="customer_dispute")
    r.complete_json("a", "b", purpose="prebill", risk="high")
    r.complete_json("a", "b", purpose="never-heard-of-it")  # unknown task -> Frontier, never guessed cheap
    assert (s.calls, f.calls) == (1, 3)


def test_choose_tier_reasons():
    from integrations.azure_foundry.model_router import TaskProfile
    assert choose_tier(TaskProfile("routine_collections_draft"))[0] == "simple"
    assert choose_tier(TaskProfile("conflicting_evidence"))[0] == "frontier"
    assert choose_tier(TaskProfile("collections_summary", complexity="high"))[0] == "frontier"


def test_transient_failure_is_retried_on_same_tier():
    s = Client([LLMUnavailableError("busy"), ANSWER])
    r = router(s, Client([]), max_retries=1)
    assert r.complete_json("a", "b", purpose="prebill") == ANSWER
    assert s.calls == 2 and r.counters["retries"] == 1 and r.counters["fallbacks"] == 0


def test_simple_failure_falls_back_to_frontier_and_is_logged():
    s, f = Client([LLMError("rejected")]), Client([ANSWER], usage={"prompt_tokens": 1000, "completion_tokens": 500})
    r = router(s, f)
    assert r.complete_json("a", "b", purpose="reply_classification", correlation_id="INV-1") == ANSWER
    assert r.counters["fallbacks"] == 1
    ok = [e for e in r.events if e["status"] == "ok"][0]
    assert ok["tier"] == "frontier" and ok["fallback"] is True and ok["correlation_id"] == "INV-1"
    assert ok["usage"]["cost"] == pytest.approx(2.0)  # 1000*1/1000 + 500*2/1000
    assert r.usage_records[0]["tier"] == "frontier"


def test_fallback_can_be_disabled():
    r = router(Client([LLMError("x")]), Client([ANSWER]), fallback_to_frontier=False)
    with pytest.raises(ModelRouterError):
        r.complete_json("a", "b", purpose="prebill")


def test_both_unavailable_raises_safe_error_without_fabricating():
    r = router(Client([LLMError("x")]), Client([RuntimeError("boom secret-key")]))
    with pytest.raises(ModelRouterError) as caught:
        r.complete_json("a", "b", purpose="prebill")
    assert "secret-key" not in str(caught.value) and "human review" in str(caught.value)
    assert r.counters["failures"] == 1


def test_missing_config_for_every_tier_fails_closed():
    r = router(None, None)
    with pytest.raises(ModelRouterError):
        r.complete_json("a", "b", purpose="prebill")
    assert isinstance(ModelRouterError("x"), LLMError)  # existing handlers still catch it


def test_frontier_only_task_with_no_frontier_does_not_use_simple():
    s = Client([ANSWER])
    r = router(s, None)
    with pytest.raises(ModelRouterError):
        r.complete_json("a", "b", task="contract_interpretation")
    assert s.calls == 0


def test_timeout_style_errors_are_retried_then_fall_back():
    s = Client([LLMUnavailableError("t"), LLMUnavailableError("t")])
    f = Client([ANSWER])
    r = router(s, f, max_retries=1)
    assert r.complete_json("a", "b", purpose="prebill") == ANSWER
    assert s.calls == 2 and f.calls == 1


def test_invalid_levels_rejected():
    with pytest.raises(ValueError):
        router(Client([ANSWER])).complete_json("a", "b", complexity="extreme")


def test_config_precedence_and_secret_not_in_repr(monkeypatch):
    monkeypatch.setenv("LLM_ENDPOINT", "https://x.example")
    monkeypatch.setenv("LLM_API_KEY", "legacy-key")
    monkeypatch.setenv("LLM_MODEL", "legacy-dep")
    monkeypatch.setenv("FRONTIER_MODEL_ENDPOINT", "https://f.openai.azure.com")
    monkeypatch.setenv("FRONTIER_MODEL_API_KEY", "frontier-key")
    monkeypatch.setenv("FRONTIER_MODEL_DEPLOYMENT", "frontier-dep")
    cfg = ModelsConfig.from_env()
    assert cfg.simple.api_key == "legacy-key" and cfg.simple.deployment == "legacy-dep"
    assert cfg.simple.missing() == ["SIMPLE_MODEL_ENDPOINT"]  # LLM_ENDPOINT is a full URL, not a Foundry base
    assert cfg.frontier.configured and "frontier-key" not in repr(cfg)
    monkeypatch.setenv("SIMPLE_MODEL_ENDPOINT", "https://s.openai.azure.com")
    monkeypatch.setenv("SIMPLE_MODEL_DEPLOYMENT", "simple-dep")
    assert ModelsConfig.from_env().simple.deployment == "simple-dep"


def test_bad_numbers_are_reported(monkeypatch):
    monkeypatch.setenv("SIMPLE_MODEL_PRICE_INPUT_PER_1K", "abc")
    with pytest.raises(ValueError):
        ModelsConfig.from_env()
    with pytest.raises(LLMError):
        get_client()


def test_get_client_unconfigured_fails_closed():
    with pytest.raises(LLMError, match="not configured"):
        get_client()


def test_get_client_builds_router_from_tier_vars(monkeypatch):
    for tier in ("SIMPLE", "FRONTIER"):
        monkeypatch.setenv(f"{tier}_MODEL_ENDPOINT", "https://r.openai.azure.com")
        monkeypatch.setenv(f"{tier}_MODEL_API_KEY", "k")
        monkeypatch.setenv(f"{tier}_MODEL_DEPLOYMENT", f"{tier.lower()}-dep")
    client = get_client()
    assert isinstance(client, ModelRouter) and set(client.clients) == {"simple", "frontier"}


def test_get_client_legacy_llm_vars_still_work(monkeypatch):
    monkeypatch.setenv("LLM_ENDPOINT", "https://x.example/chat")
    monkeypatch.setenv("LLM_API_KEY", "k")
    client = get_client()
    assert isinstance(client, ModelRouter) and set(client.clients) == {"simple"}


# --- Pre-Bill single-call mode -------------------------------------------------
from tests.unit.prebill.test_llm_prebill_agent import answer as _answer, valid_invoice  # noqa: E402


def _complete_invoice():
    record = valid_invoice()
    record.update(acceptance_id="ACC-1", shipment_id="SHIP-1")  # evidence the rules engine requires
    return record


def test_adaptive_mode_uses_one_call_when_model_matches_rules():
    client = FakeLLMClient([_answer()])
    result = LLMPrebillAgent(client, mode="adaptive").run(_complete_invoice())
    assert len(client.calls) == 1 and result.decision == "passed"


def test_adaptive_mode_holds_when_model_disagrees_with_rules():
    record = _complete_invoice()
    record["stated_total"] = "25.00"  # rules engine sees a total_mismatch; model says passed
    client = FakeLLMClient([_answer()])
    result = LLMPrebillAgent(client, mode="adaptive").run(record)
    assert result.decision == "needs_review" and len(client.calls) == 1


def test_double_call_remains_default():
    client = FakeLLMClient([_answer(), _answer()])
    LLMPrebillAgent(client).run(valid_invoice())
    assert len(client.calls) == 2


def test_prebill_rejects_unknown_mode():
    with pytest.raises(ValueError):
        LLMPrebillAgent(mode="turbo")


def test_router_never_returns_approval_fields():
    """The router only passes model JSON through; it has no approve/release/send API."""
    for name in dir(ModelRouter):
        assert not any(w in name for w in ("approve", "reject", "release", "send"))
