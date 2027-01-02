# Orchestration

`workflow.py` (`WorkflowRunner`: `pre_bill`, `collections`, `customer_reply`), `routing.py`, `state_manager.py` (JSON state in `data_improved/runtime/workflows`), `error_handler.py`.
Every workflow ends in `awaiting_owner_approval`; nothing is released or sent. Errors become exceptions for human review.
Tests: `tests/unit/orchestration`, `tests/integration/orchestration`.
