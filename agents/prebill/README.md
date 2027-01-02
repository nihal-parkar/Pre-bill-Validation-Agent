# Pre-Bill agent (Person 2)

- `rules_engine.py` — deterministic validator (default engine): PO/shipment/price/quantity/tax/duplicate/missing-document checks → PASS/FLAG/HOLD/NEEDS_REVIEW with evidence. All arithmetic in Decimal.
- `llm_agent.py`, `validators.py`, `context.py`, `models.py` — original LLM path (select with `engine=llm`; needs LLM credentials).
- `orchestrator.py` — `check_invoice(invoice_id, engine=None)`.
Evaluate: `python -m scripts.evaluate_prebill`.
