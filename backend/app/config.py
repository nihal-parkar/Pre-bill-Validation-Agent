import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

try:  # local convenience: read the project-root .env (real environment variables win)
    from dotenv import load_dotenv

    load_dotenv(PROJECT_ROOT / ".env", override=False)
except ImportError:  # python-dotenv is optional
    pass


try:  # optional: fill unset secrets from Azure Key Vault when AZURE_KEY_VAULT_URL is set
    from app.keyvault import load_key_vault_secrets

    load_key_vault_secrets()
except ImportError:
    pass

def _project_path(name: str, default: str) -> Path:
    """Resolve relative data paths from the project root, not the shell's cwd."""
    path = Path(os.getenv(name, default))
    return path if path.is_absolute() else PROJECT_ROOT / path


DATA_DIR = _project_path("DATA_DIR", "data_improved")
DATABASE_PATH = _project_path(
    "DATABASE_PATH", str(DATA_DIR / "runtime" / "billguard.db")
)
APPROVAL_OWNER_EMAIL = os.getenv("APPROVAL_OWNER_EMAIL", "owner@example.test")
API_KEY = os.getenv("BILLGUARD_API_KEY")
AGENT_API_KEY = os.getenv("BILLGUARD_AGENT_API_KEY")
OWNER_PASSWORD = os.getenv("OWNER_PASSWORD")
SESSION_SECRET = os.getenv("BILLGUARD_SESSION_SECRET")
SESSION_TTL_MINUTES = int(os.getenv("BILLGUARD_SESSION_TTL_MINUTES", "480"))
# Fixed "today" for the synthetic dataset (see docs/workflows/collections_data_note.md).
AS_OF_DATE = os.getenv("BILLGUARD_AS_OF_DATE", "2026-05-10")
AUTO_VALIDATE = os.getenv("BILLGUARD_AUTO_VALIDATE", "1") == "1"


class FoundryConfigurationError(RuntimeError):
    """Raised when required Azure AI Foundry settings are missing."""


@dataclass(frozen=True)
class FoundrySettings:
    endpoint: str
    api_key: str = field(repr=False)
    high_deployment: str
    low_deployment: str


def get_foundry_settings() -> FoundrySettings:
    """Load the canonical two-deployment Azure AI Foundry v1 settings on demand.

    Reads AZURE_AI_FOUNDRY_ENDPOINT / _KEY / _HIGH_DEPLOYMENT / _LOW_DEPLOYMENT
    (real environment variables, .env, or Key Vault-filled values). No network access.
    """
    required_variables = (
        "AZURE_AI_FOUNDRY_ENDPOINT",
        "AZURE_AI_FOUNDRY_KEY",
        "AZURE_AI_FOUNDRY_HIGH_DEPLOYMENT",
        "AZURE_AI_FOUNDRY_LOW_DEPLOYMENT",
    )

    values: dict[str, str] = {}
    missing: list[str] = []

    for name in required_variables:
        value = os.getenv(name)
        if value and value.strip():
            values[name] = value.strip()
        else:
            missing.append(name)

    if missing:
        raise FoundryConfigurationError(
            "Azure AI Foundry configuration is missing: " + ", ".join(missing)
        )

    return FoundrySettings(
        endpoint=values["AZURE_AI_FOUNDRY_ENDPOINT"].rstrip("/") + "/",
        api_key=values["AZURE_AI_FOUNDRY_KEY"],
        high_deployment=values["AZURE_AI_FOUNDRY_HIGH_DEPLOYMENT"],
        low_deployment=values["AZURE_AI_FOUNDRY_LOW_DEPLOYMENT"],
    )
