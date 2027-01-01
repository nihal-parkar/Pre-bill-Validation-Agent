"""Optional Azure Key Vault support. Local development never needs it.

Set AZURE_KEY_VAULT_URL (https://<vault>.vault.azure.net) to have load_key_vault_secrets() copy
secrets into os.environ *only for variables that are not already set* (real environment variables
always win). The secret name is the variable name with '_' replaced by '-' (Key Vault names do not
allow underscores), e.g. BILLGUARD-API-KEY -> BILLGUARD_API_KEY.

Authentication is DefaultAzureCredential (managed identity in Azure, `az login` locally). Requires
the optional packages azure-identity and azure-keyvault-secrets (see requirements-azure.txt).
NOT verified against a real vault in this repository: tests use a fake client.
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger("billguard.secrets")

MANAGED_NAMES = (
    "BILLGUARD_API_KEY", "BILLGUARD_AGENT_API_KEY", "OWNER_PASSWORD", "BILLGUARD_SESSION_SECRET",
    "SIMPLE_MODEL_API_KEY", "FRONTIER_MODEL_API_KEY", "AZURE_AI_FOUNDRY_API_KEY", "AZURE_AI_FOUNDRY_KEY", "LLM_API_KEY",
    "AZURE_DOCUMENT_INTELLIGENCE_KEY", "AZURE_STORAGE_CONNECTION_STRING",
    "GRAPH_CLIENT_SECRET", "AZURE_SQL_CLIENT_SECRET",
)


class KeyVaultError(RuntimeError):
    """Key Vault was requested but could not be used. Messages never contain secret values."""


def load_key_vault_secrets(client=None, names: tuple[str, ...] = MANAGED_NAMES, environ=None) -> list[str]:
    """Return the variable names that were filled from Key Vault (no values)."""
    env = os.environ if environ is None else environ
    url = (env.get("AZURE_KEY_VAULT_URL") or "").strip()
    if client is None:
        if not url:
            return []  # not configured: local development path
        if not url.startswith("https://"):
            raise KeyVaultError("AZURE_KEY_VAULT_URL must start with https://")
        try:
            from azure.identity import DefaultAzureCredential
            from azure.keyvault.secrets import SecretClient
        except ImportError:
            raise KeyVaultError("Key Vault needs the optional packages azure-identity and azure-keyvault-secrets") from None
        client = SecretClient(vault_url=url, credential=DefaultAzureCredential())
    loaded: list[str] = []
    for name in names:
        if env.get(name):
            continue  # an explicit environment variable always wins
        try:
            value = client.get_secret(name.replace("_", "-")).value
        except Exception as error:  # noqa: BLE001 - missing secret / no permission: continue without it
            logger.info("key_vault_secret_unavailable name=%s reason=%s", name, type(error).__name__)
            continue
        if value:
            env[name] = value
            loaded.append(name)
    logger.info("key_vault_loaded count=%d", len(loaded))
    return loaded
