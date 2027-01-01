# LLM cost benchmark

Generated: 2026-12-29T06:17:04.422293+00:00

**ESTIMATE (characters/4 and assumed output); not measured usage**

| Case | Est. input tokens | Static prefix tokens | Prefix >= 1024 (cacheable) | Assumed output | gpt-4.1-nano | gpt-6-luna |
|---|---|---|---|---|---|---|
| prebill_simple | 1192 | 823 | no | 400 | $0.000279 (Rs 0.0265) | $0.000319 (Rs 0.0303) |
| prebill_complex | 1680 | 823 | no | 900 | $0.000528 (Rs 0.0502) | $0.000618 (Rs 0.0587) |
| discrepancy_analysis | 1487 | 823 | no | 900 | $0.000509 (Rs 0.0483) | $0.000599 (Rs 0.0569) |
| collections_draft | 256 | 130 | no | 350 | $0.000166 (Rs 0.0157) | $0.000201 (Rs 0.0191) |
| reply_classification | 288 | 189 | no | 120 | $0.000077 (Rs 0.0073) | $0.000089 (Rs 0.0084) |

Not benchmarked: document_extraction (Azure Document Intelligence is billed per page, not per LLM token; it makes no LLM call); rag_retrieval (evidence/guardrail retrieval makes no LLM call; retrieved text only adds to the prebill prompt sizes above)

## Prompt caching

NOT MEASURED. Cache savings need real usage from a deployment that supports prompt caching (cached_tokens in the provider response) and a verified cached-input price. Neither is in this repository, so no saving is claimed. Run live calls with LLM_USAGE_LOG_PATH set, then pass --usage-log.

## Measured usage

No usage log supplied: nothing measured.
