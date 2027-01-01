"""Run the backend unit tests with no Azure settings, whatever the shell contains.

    cd backend
    python tests/run_offline.py

Why: Repository reads DATABASE_PROVIDER from the process environment, so a shell that
is configured for Azure SQL makes the SQLite-based tests try Azure SQL. Values are set
to blank (not deleted) so load_dotenv() cannot refill them from the real .env file.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

KNOWN = (
    "AZURE_AI_FOUNDRY_ENDPOINT", "AZURE_AI_FOUNDRY_KEY",
    "AZURE_AI_FOUNDRY_HIGH_DEPLOYMENT", "AZURE_AI_FOUNDRY_LOW_DEPLOYMENT",
    "AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT", "AZURE_DOCUMENT_INTELLIGENCE_KEY",
    "AZURE_STORAGE_CONNECTION_STRING", "AZURE_STORAGE_CONTAINER",
    "AZURE_SQL_SERVER", "AZURE_SQL_DATABASE", "AZURE_SQL_AUTHENTICATION",
    "AZURE_SQL_MANAGED_IDENTITY_CLIENT_ID", "LLM_ENDPOINT", "LLM_API_KEY",
    "BILLGUARD_API_KEY", "BILLGUARD_BEARER_TOKEN",
)


def main() -> int:
    for name in set(KNOWN) | {k for k in os.environ if k.startswith(("AZURE_", "LLM_"))}:
        os.environ[name] = ""
    os.environ["DATABASE_PROVIDER"] = "sqlite"
    os.environ.pop("DATABASE_PATH", None)
    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    sys.path.insert(0, str(here.parent))
    sys.path.insert(1, str(here.parent.parent))
    suite = unittest.defaultTestLoader.discover(str(here), top_level_dir=str(here))
    return 0 if unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
