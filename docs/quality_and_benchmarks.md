# Quality, accuracy, cost and coverage: what is measured and how to reproduce it

| Question | Command | Output |
|---|---|---|
| Do the tests pass, and how much code do they cover? | `python -m scripts.quality_report --environment development` | `reports/quality/development.json` |
| How accurate are the Pre-Bill rules? | `python -m scripts.evaluation_report` | `reports/evaluation/prebill_evaluation.{json,md}` |
| What would the prompts cost? | `python scripts/benchmark_llm_cost.py` | `reports/benchmarks/llm_cost_benchmark.{json,md}` |
| What did live calls really cost? | set `LLM_USAGE_LOG_PATH`, run real work, then `python scripts/benchmark_llm_cost.py --usage-log <file> --invoices-per-month <N>` | measured section of the benchmark |
| Is coverage above the floor? | `python -m scripts.check_coverage_gate reports/quality/testing.json` | pass/fail |

The **Quality** page (`/quality`, API `GET /api/v1/quality`) shows only what those report files contain.
An environment with no report is "unavailable". Production can never be filled from a test run.

## Rules this project follows

* **No invented numbers.** Prices are in `config/llm_pricing.json` with a source and a verification date; an unknown
  price is `null` and is never guessed. Costs are *estimates from list prices*; the real bill is in Azure Cost Management.
* **Cached tokens are counted once.** `input_tokens` includes cached tokens; only the uncached part is charged at the
  input price. If the cached price is unknown, cached tokens are priced as normal input (an upper bound).
* **Prompt caching is not claimed.** The prompts already put the fixed instructions before the invoice data, but the
  fixed part is about 823 estimated tokens, below Azure's 1,024-token caching minimum, so caching would probably not
  apply today. Do not pad prompts to force it. Measure with a real usage log (`cached_input_tokens`).
* **Accuracy labels are synthetic.** They come from the data generator that injected the defects. The "holdout" is a second
  dataset from another seed: it checks overfitting, not real-world accuracy. LLM, dispute-classification, collections and
  RAG-grounding accuracy need live model calls or separate labelled data and are not measured by these scripts.
* **Coverage floors vs targets.** Targets are 95% line / 90% branch. `config/quality_gate.json` holds *floors* just
  under today's measured values so quality cannot slip. Raise floors as coverage improves; never lower them to pass a build.
