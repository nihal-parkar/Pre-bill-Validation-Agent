# Final test report (run 2026-12-20, this build environment)
| Check | Result |
|---|---|
| Backend/agents/MCP/orchestration `python -m pytest -q` | **460 passed, 0 failed, 2 skipped** (24 subtests passed) |
| Skipped | 2 live Azure Document Intelligence/Blob tests (need `RUN_AZURE_INTEGRATION_TESTS=1` and real credentials) |
| `python -m compileall` (backend agents integrations mcp scripts document_intelligence) | OK |
| Frontend `npm run typecheck` | OK |
| Frontend `npm test` | 7 passed |
| Frontend `npm run build` | OK (chunk-size warning only) |
| `pip check` | 2 third-party conflicts in the build machine's environment (camelot-py wants pypdf<6, litellm wants certifi>=2026.10.19); neither package is in requirements.txt |
| CSV import dry-run on real CSVs | OK (warns: 10 repeated invoice numbers, intentional) |
| CSV import real run on temporary SQLite | Counts: customers 15, POs 300, invoices 410, shipments 300, acceptances 290, payments 323, collection_activities 18, replies 25, contacts 15, released 352; second run imports 0 |
| T-SQL syntax parse (sqlglot, dev check) | all batches parse; **not executed** |
Existing tests whose expectations changed (requirements changed, reasons in test docstrings/diff): `test_repository_never_falls_back_to_sqlite_for_sqlserver`, `test_cli_reports_success_for_a_mocked_connection`. No test was deleted or skipped to pass.
## Not tested (needs real resources)
Azure SQL connection/migrations/repository/import; Entra auth; Graph; Key Vault; Simple/Frontier live calls; live Document Intelligence; Docker build/compose; adaptive Pre-Bill accuracy and cost.
