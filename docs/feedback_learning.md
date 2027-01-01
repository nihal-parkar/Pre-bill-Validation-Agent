# Feedback and learning loop (beginner guide)

BillGuard can learn from the people who review its work, **without ever changing itself
behind your back**. Everything below runs on your own machine. No Azure service and no
model is called.

## The flow in plain words

1. **Validate.** BillGuard checks an invoice and stores the result (`validation_results`).
2. **Review.** The signed-in **owner** looks at the result and gives feedback per rule:
   * `confirmed_discrepancy` - the rule was right;
   * `false_positive` - the rule fired but was wrong;
   * `missed_issue` - BillGuard missed a problem.
3. **Store.** Feedback is saved forever with the owner, time and the exact validation it is
   about. It is never edited or deleted.
4. **Analyse.** `POST /api/v1/learning/proposals/generate` finds repeated patterns
   (default: 3 or more answers) and creates **pending proposals**:
   * `evaluation_example` - owner-labelled cases to add to the regression examples;
   * `rule_review` - "a person should check this rule" (advice, not an edit).
5. **Evaluate.** `POST /api/v1/learning/proposals/{id}/evaluate` replays the evidence through
   the current rules and records the score on the labelled sample dataset.
6. **Decide.** Only the owner can approve or reject. A proposal that could make validation
   *more lenient* needs `acknowledge_weakening: true` and a written reason.
7. **Audit.** Every step is written to the audit trail (ids only, no note text).

## What approval does and does not do

Approval records a decision and makes approved labelled examples available at
`GET /api/v1/learning/approved-examples`. A developer can add them to the regression tests.
It does **not** change the rules engine, any threshold, any model, release an invoice or
send an email. Changing a rule stays a normal, reviewed code change.

## Safety rules (enforced in code and covered by tests)

| Rule | How |
|---|---|
| Only a signed-in human owner gives feedback and decides proposals | `APPROVE` capability **and** a human user; the admin API key and agent key get 403 |
| The agent cannot approve its own proposals | proposals are created by `system:feedback-analyzer`; deciders starting with `system:` or `agent` are refused |
| No duplicate feedback | unique key on validation + type + rule + owner (409) |
| Feedback points at the right record | the validation must belong to the invoice; the rule must match the type |
| Original results are kept | validation results and feedback are append-only |
| No sensitive data spread around | proposals and audit entries hold ids and counts, not notes or customer data |
| Two people cannot decide at once | the database update only succeeds while the proposal is still pending |

## Using it in the web app

Open a validated invoice in **Pre-Bill Validation**. Under *Discrepancies* you will find
**Was this result correct?** Choose the kind of feedback and the rule (both required),
optionally add a short note (up to 500 characters, no customer data), then press
**Send feedback**. You see a loading state, then a success or an error message. The form is
disabled in demo mode, and only the signed-in owner can submit it. The proposal list and
approvals are available through the API above; there is no screen for them yet.

## Settings (both optional)

| Variable | Default | Meaning |
|---|---|---|
| `LEARNING_MIN_EVIDENCE` | `3` | owner answers needed before a proposal is created |
| `LEARNING_FALSE_POSITIVE_RATIO` | `0.5` | share of false-positive answers that triggers a rule review |

## Endpoints

| Method and path | Who |
|---|---|
| `POST /api/v1/feedback` | signed-in owner |
| `GET /api/v1/feedback` | any reader |
| `GET /api/v1/learning/proposals` | any reader |
| `POST /api/v1/learning/proposals/generate` | writer (agent allowed; creates pending only) |
| `POST /api/v1/learning/proposals/{id}/evaluate` | writer |
| `POST /api/v1/learning/proposals/{id}/approve` or `/reject` | signed-in owner |
| `GET /api/v1/learning/approved-examples` | any reader |

## Azure SQL

The tables are created by `migrations/004_validation_feedback_learning.sql` (SQLite) and
`migrations/sqlserver/005_validation_feedback_learning.sql` (Azure SQL). The Azure SQL file
has **not been run against a live database**; review it before applying.

## Run the tests

```
python -m pytest tests/unit/backend/test_feedback_learning.py tests/integration/backend/test_feedback_api.py
```
