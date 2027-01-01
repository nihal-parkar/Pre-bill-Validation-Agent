"""Fine-tuning support check. This module NEVER starts a training job.

What the code can honestly say: whether a human has recorded that a model is verified as fine-tunable for THIS
Azure resource. The advisory table below comes from Microsoft documentation (see docs/continuous_learning.md) and is
not proof for your subscription: availability depends on the model version, the region and the resource.
"""

from __future__ import annotations

import os
from typing import Any

# Advisory only (Microsoft Foundry fine-tuning docs, checked 2026-12-29). Region and version limits apply.
DOCUMENTED = {
    "gpt-4.1-nano": {"documented": True, "version": "2025-04-14", "methods": ["SFT", "DPO"],
                     "regions": ["North Central US", "Sweden Central"],
                     "source": "https://learn.microsoft.com/azure/foundry/openai/how-to/fine-tuning"},
}


def fine_tuning_status(base_model: str, deployment_region: str | None = None) -> dict[str, Any]:
    """Status for a BASE MODEL name (not a deployment name, which is just a label you chose).

    supported: True only if a human listed it in FOUNDRY_FINETUNE_VERIFIED_MODELS (comma separated,
    e.g. "gpt-4.1-nano"); None means "not verified"; nothing is assumed.
    """
    verified = {m.strip() for m in os.getenv("FOUNDRY_FINETUNE_VERIFIED_MODELS", "").split(",") if m.strip()}
    doc = DOCUMENTED.get(base_model)
    if base_model in verified:
        return {"base_model": base_model, "supported": True, "verified_by_human": True, "documentation": doc,
                "note": "Verified for this resource by a person. This code still never starts a training job."}
    reason = ("documented as fine-tunable in some regions, but not verified for this resource; check the region and model "
              "version in the Foundry portal, then list it in FOUNDRY_FINETUNE_VERIFIED_MODELS") if doc else (
              "no fine-tuning support is documented for this model; use the exported dataset only for evaluation")
    return {"base_model": base_model, "supported": None, "verified_by_human": False, "documentation": doc,
            "deployment_region": deployment_region, "note": reason}
