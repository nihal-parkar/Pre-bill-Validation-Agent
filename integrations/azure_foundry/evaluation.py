"""Connectivity check and cost helper.   python -m integrations.azure_foundry.evaluation --check

Makes ONE tiny completion. If configuration is missing it prints exactly which
variables are needed and exits 2 without any network call.
"""

from __future__ import annotations

import argparse
import json
import sys

from .deployment_config import describe
from .model_config import FoundryConfig
from .provider_adapter import FoundryError, FoundryJSONClient


def check(config: FoundryConfig | None = None, client: FoundryJSONClient | None = None) -> tuple[bool, dict]:
    config = config or FoundryConfig.from_env()
    info = describe(config)
    if not config.configured:
        return False, {**info, "result": "NOT_CONFIGURED"}
    try:
        reply = (client or FoundryJSONClient(config)).ping()
    except FoundryError as error:
        return False, {**info, "result": "FAIL", "error": str(error)}
    return True, {**info, "result": "PASS", "reply": reply[:40]}


def cost_per_invoice(usage_records: list[dict], invoices: int, input_price_per_1k: float | None,
                     output_price_per_1k: float | None) -> float | None:
    """Cost per invoice from real recorded token usage; None when prices/usage are unknown."""
    if not invoices or input_price_per_1k is None or output_price_per_1k is None:
        return None
    if any(r.get("prompt_tokens") is None for r in usage_records):
        return None
    total = sum(r["prompt_tokens"] * input_price_per_1k + r["completion_tokens"] * output_price_per_1k
                for r in usage_records) / 1000
    return total / invoices


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="run the connectivity test")
    parser.parse_args()
    ok, report = check()
    print(json.dumps(report, indent=2))
    if report["result"] == "NOT_CONFIGURED":
        return 2
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
