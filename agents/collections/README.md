# Collections agent (Person 3)

- `analytics.py` — ageing buckets, DSO, risk score (0–100), next-action sequence without repeats (deterministic).
- `rules_classifier.py` — reply classification (promise / dispute / already paid / query) with promise-date extraction.
- `sweep_agent.py`, `reminder_generator.py`, `dispute_handler.py`, `payment_tracker.py`, `draft_store.py` — original flow; drafts are stored `pending_approval` and never sent automatically.
- `llm_client.py`, `reply_classifier.py` — optional LLM path.
