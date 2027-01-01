import pytest

from app import config, keyvault
from integrations.azure_foundry.client import base_url_for

NAMES = ("AZURE_AI_FOUNDRY_ENDPOINT", "AZURE_AI_FOUNDRY_KEY",
         "AZURE_AI_FOUNDRY_HIGH_DEPLOYMENT", "AZURE_AI_FOUNDRY_LOW_DEPLOYMENT")


def _clear(monkeypatch):
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)


def test_missing_variables_are_named_without_values(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("AZURE_AI_FOUNDRY_KEY", "SECRET-VALUE")
    with pytest.raises(config.FoundryConfigurationError) as error:
        config.get_foundry_settings()
    text = str(error.value)
    assert "AZURE_AI_FOUNDRY_ENDPOINT" in text and "SECRET-VALUE" not in text


def test_complete_settings_load_and_hide_the_key(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("AZURE_AI_FOUNDRY_ENDPOINT", "https://res.openai.azure.com/openai/v1")
    monkeypatch.setenv("AZURE_AI_FOUNDRY_KEY", "SECRET-VALUE")
    monkeypatch.setenv("AZURE_AI_FOUNDRY_HIGH_DEPLOYMENT", "gpt-6-luna")
    monkeypatch.setenv("AZURE_AI_FOUNDRY_LOW_DEPLOYMENT", "gpt-4.1-nano")
    settings = config.get_foundry_settings()
    assert (settings.high_deployment, settings.low_deployment) == ("gpt-6-luna", "gpt-4.1-nano")
    assert "SECRET-VALUE" not in repr(settings)
    assert base_url_for(settings.endpoint) == "https://res.openai.azure.com/openai/v1/"


def test_key_vault_may_fill_the_canonical_key():
    assert "AZURE_AI_FOUNDRY_KEY" in keyvault.MANAGED_NAMES
