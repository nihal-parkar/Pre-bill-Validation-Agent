# Pending configuration (nothing below was verified live)
1. Azure SQL (`billguard-sql-dev-mrudula.database.windows.net` / `sql-database-prebill_agent`): firewall/network, Entra admin or login, ODBC Driver 18; run `scripts/check_azure_sql_connection.py`, `init_azure_sql.py`, `import_csv_to_azure_sql.py`; then run the backend and the manual checklist in `docs/azure_sql_migration.md`.
2. `SIMPLE_MODEL_*` and `FRONTIER_MODEL_*` endpoints, keys, deployments, API versions; run the Foundry check.
3. Azure Document Intelligence endpoint/key; run live tests with `RUN_AZURE_INTEGRATION_TESTS=1`.
4. Optional Graph: app registration, permissions, test mailbox (`docs/email_graph.md`).
5. Optional Key Vault: URL + managed identity/`az login`; `requirements-azure.txt`.
6. Entra token auth settings if used instead of API keys.
7. Production secrets (`BILLGUARD_API_KEY`, `BILLGUARD_AGENT_API_KEY`, session secret, owner password) and `CORS_ALLOWED_ORIGINS`.
8. Docker: `docker compose build` and run a smoke test.
