import json

import httpx
import pytest

from integrations.azure_foundry import evaluation, tracing
from integrations.azure_foundry.deployment_config import chat_completions_url, endpoint_style
from integrations.azure_foundry.model_config import FoundryConfig
from integrations.azure_foundry.provider_adapter import FoundryError, FoundryJSONClient, get_adk_model

CFG = FoundryConfig(endpoint="https://res.openai.azure.com", api_key="SECRET-KEY", deployment="dep1")


def test_missing_variables_are_named_and_key_not_in_repr(monkeypatch):
    for name in ("AZURE_AI_FOUNDRY_ENDPOINT", "AZURE_AI_FOUNDRY_API_KEY", "AZURE_AI_FOUNDRY_DEPLOYMENT", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    config = FoundryConfig.from_env()
    assert config.missing() == ["AZURE_AI_FOUNDRY_ENDPOINT", "AZURE_AI_FOUNDRY_API_KEY", "AZURE_AI_FOUNDRY_DEPLOYMENT"]
    assert "SECRET-KEY" not in repr(CFG)


def test_check_not_configured_makes_no_network_call():
    ok, report = evaluation.check(FoundryConfig())
    assert not ok and report["result"] == "NOT_CONFIGURED"


def test_url_building_and_https_only():
    assert endpoint_style(CFG) == "azure_openai"
    assert "/openai/deployments/dep1/chat/completions" in chat_completions_url(CFG)
    with pytest.raises(ValueError):
        chat_completions_url(FoundryConfig(endpoint="http://insecure", api_key="k", deployment="d"))


def test_complete_json_parses_and_records_usage():
    def handler(request):
        assert request.headers["api-key"] == "SECRET-KEY"
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"a": 1})}}],
                                         "usage": {"prompt_tokens": 10, "completion_tokens": 5}})
    client = FoundryJSONClient(CFG, transport=httpx.MockTransport(handler))
    assert client.complete_json("s", "u", purpose="t") == {"a": 1}
    assert client.usage_records[0]["prompt_tokens"] == 10


@pytest.mark.parametrize("status", [401, 429, 500])
def test_http_errors_are_safe(status):
    client = FoundryJSONClient(CFG, transport=httpx.MockTransport(lambda r: httpx.Response(status, text="SECRET-KEY leaked")))
    with pytest.raises(FoundryError) as error:
        client.complete_json("s", "u")
    assert "SECRET-KEY" not in str(error.value)


def test_check_pass_with_mock_and_cost_helper():
    client = FoundryJSONClient(CFG, transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"choices": [{"message": {"content": "pong"}}]})))
    ok, report = evaluation.check(CFG, client)
    assert ok and report["result"] == "PASS"
    assert evaluation.cost_per_invoice([{"prompt_tokens": 1000, "completion_tokens": 1000}], 2, 1.0, 2.0) == 1.5
    assert evaluation.cost_per_invoice([{"prompt_tokens": None}], 2, 1.0, 2.0) is None


def test_adk_model_requires_config_and_builds_litellm():
    with pytest.raises(FoundryError):
        get_adk_model(FoundryConfig())
    model = get_adk_model(CFG)
    assert type(model).__name__ == "LiteLlm"


def test_redaction():
    assert "SECRET" not in tracing.redact("api_key=SECRET failed")
