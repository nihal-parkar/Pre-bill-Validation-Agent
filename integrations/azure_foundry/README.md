# Azure AI Foundry integration (Person 5)

Connects BillGuard to an Azure AI Foundry / Azure OpenAI model deployment. **No endpoint, key or
deployment name is hard-coded**; everything comes from environment variables.

| Variable | Meaning |
|---|---|
| `AZURE_AI_FOUNDRY_ENDPOINT` | `https://<resource>.openai.azure.com` (or Foundry `…services.ai.azure.com`) |
| `AZURE_AI_FOUNDRY_API_KEY` | key from the portal (never commit) |
| `AZURE_AI_FOUNDRY_DEPLOYMENT` | deployment name of the model |
| `AZURE_AI_FOUNDRY_API_VERSION` | default `2024-10-21` |

Fallback: the existing `LLM_API_KEY` / `LLM_MODEL` variables are accepted for key / deployment.

## Files
- `model_config.py` – reads env, reports missing variables (key never printed).
- `deployment_config.py` – endpoint style detection, URL building (https only).
- `provider_adapter.py` – `FoundryJSONClient` (same `complete_json` interface as `agents/collections/llm_client.py`) and `get_adk_model()` (Google ADK via `LiteLlm("azure/<deployment>")`).
- `tracing.py` – structured logging + timing spans, secret redaction.
- `evaluation.py` – connectivity test and cost-per-invoice helper.

## Connectivity test
```powershell
python -m integrations.azure_foundry.evaluation --check
```
Exit 0 = PASS, 1 = FAIL (reason printed), 2 = not configured (lists missing variables, no network call).

## ADK compatibility
ADK has no native Azure OpenAI model class, so the adapter uses ADK's `LiteLlm` wrapper (`azure/<deployment>`).
Construction was tested locally; **a real model call has not been tested** because no Azure credentials were available.
Required manual step: create a model deployment in Foundry, then set the four variables above.
