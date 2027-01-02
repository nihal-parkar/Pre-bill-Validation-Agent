"""BillGuard agents (Pre-Bill, Collections, ADK, orchestration).

The shared FastAPI package lives in ``backend/app`` and is imported as ``app``.
Importing any ``agents.*`` module makes sure ``backend/`` is importable so the
agents work no matter which directory the process was started from.
"""

import sys
from pathlib import Path

_BACKEND = str(Path(__file__).resolve().parents[1] / "backend")
if _BACKEND not in sys.path:
    sys.path.append(_BACKEND)
