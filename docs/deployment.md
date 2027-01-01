# Deploying BillGuard to Azure Container Apps

Everything here is for a **person** to run. Nothing in the repository deploys by itself except the
`main`-only workflow `.github/workflows/deploy.yml`, which waits for your approval of the
`production` environment.

## What gets deployed (smallest practical setup)

```
GitHub (main) --OIDC--> Azure
   |                       |
   |  build images ------> Container Registry (existing)
   |                       |
   |  bicep deploy ------> Container Apps environment + Log Analytics (new)
   |                         |- billguard-api  (FastAPI, port 8000, non-root)
   |                         |- billguard-web  (nginx unprivileged, port 8080)
   |                         '- billguard-migrate (manual job, its own identity)
   |
   '-- reuses, never creates: Azure SQL, AI Foundry, Document Intelligence, Key Vault, Storage
```

* The API reads its secrets from Key Vault through a managed identity. No secret is in an image or in git.
* Azure SQL access uses managed identity (`AZURE_SQL_AUTHENTICATION=managed_identity`), no password.
* Email stays **simulated** (`emailProvider=simulated`) until you deliberately change it.
* Monitoring today = container console logs in Log Analytics (`ContainerAppConsoleLogs_CL`). The app does
  **not** yet send telemetry to Application Insights; the project has no App Insights SDK, so none is claimed.
* Blob Storage and Document Intelligence are used only by the optional document-extraction feature; the template
  does not provision them. Add their settings (see `.env.example`) only if you enable that feature.

## One-time setup (a human runs these; replace the UPPERCASE placeholders)

1. **Image registry, Key Vault, SQL**: use the existing ones. Note their names.
2. **Key Vault secrets**: only if Foundry is used: `az keyvault secret set --vault-name KV --name AZURE-AI-FOUNDRY-KEY --value "<key>"`.
3. **GitHub OIDC app** (no stored Azure secret):
   ```
   az ad app create --display-name billguard-github-deploy
   az ad sp create --id <appId>
   az ad app federated-credential create --id <appId> --parameters '{"name":"main-production","issuer":"https://token.actions.githubusercontent.com","subject":"repo:OWNER/REPO:environment:production","audiences":["api://AzureADTokenExchange"]}'
   az role assignment create --assignee <appId> --role Contributor --scope /subscriptions/SUB/resourceGroups/RG
   az role assignment create --assignee <appId> --role "User Access Administrator" --scope /subscriptions/SUB/resourceGroups/RG   # needed because the template creates role assignments
   ```
   The subject limits sign-in to the `production` environment of your repository.
4. **GitHub settings**: Settings > Environments > `production` > add *required reviewers*. Settings > Branches: protect
   `main` and require the **CI** checks. Add *repository variables* (not secrets): `AZURE_CLIENT_ID`,
   `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, `AZURE_RESOURCE_GROUP`, `ACR_NAME`, `KEY_VAULT_NAME`, `NAME_PREFIX`,
   `SQL_SERVER_FQDN`, `SQL_DATABASE_NAME`, `ENTRA_TENANT_ID`, `ENTRA_API_CLIENT_ID`, `API_PUBLIC_URL`,
   `PRODUCT_NAME` and optionally `FOUNDRY_ENDPOINT`, `FOUNDRY_HIGH_DEPLOYMENT`, `FOUNDRY_LOW_DEPLOYMENT`.
5. **Database users** (run as an Entra admin of the SQL server, once). Names come from the template outputs
   (`<prefix>-id` and `<prefix>-migrate-id`):
   ```sql
   CREATE USER [billguard-id] FROM EXTERNAL PROVIDER;           -- the API: data only
   ALTER ROLE db_datareader ADD MEMBER [billguard-id];
   ALTER ROLE db_datawriter ADD MEMBER [billguard-id];
   CREATE USER [billguard-migrate-id] FROM EXTERNAL PROVIDER;   -- the job: may change the schema
   ALTER ROLE db_ddladmin ADD MEMBER [billguard-migrate-id];
   ALTER ROLE db_datareader ADD MEMBER [billguard-migrate-id];
   ALTER ROLE db_datawriter ADD MEMBER [billguard-migrate-id];
   ```
   The first deployment creates the identities; run this after it, then start the migration job once and restart the API revision.
6. **Entra**: the API app registration and app roles (see `docs/setup/entra_authentication.md`).

## Manual first deployment (without GitHub), to learn the steps

```
az deployment group what-if --resource-group RG --template-file deploy/bicep/main.bicep --parameters @deploy/bicep/main.parameters.json
az deployment group create  --resource-group RG --template-file deploy/bicep/main.bicep --parameters @deploy/bicep/main.parameters.json
az containerapp job start --name billguard-migrate --resource-group RG
```
Copy `main.parameters.example.json` to `main.parameters.json` (git-ignored by your own habit; it holds no secrets) and fill it in.
Always run `what-if` first: it shows what would change without changing anything.

## Deployment checklist

- [ ] CI is green on the commit (tests, coverage gate, frontend, image scan, Bicep build).
- [ ] `what-if` shows only expected changes.
- [ ] Key Vault secrets exist; database users created (step 5).
- [ ] `emailProvider` is `simulated` unless Graph was approved (`docs/email_graph.md`).
- [ ] Migration job ran successfully **before** traffic moved.
- [ ] `/api/health` and `/api/v1/health/ready` return 200; sign in as the owner works.

## Rollback

Revision mode is `Multiple`, so the previous version is still there:
```
az containerapp revision list --name billguard-api --resource-group RG -o table
az containerapp ingress traffic set --name billguard-api --resource-group RG --revision-weight <PREVIOUS_REVISION>=100
```
Or redeploy the previous Git commit's image tag (`apiImageTag=<old sha>`). Database migrations are additive and
guarded (`IF NOT EXISTS`), so rolling the app back does not require undoing them.

## Known gaps (not done here)

* The Bicep file compiles (`az bicep build`) but has **not been deployed** to a real subscription.
* Dockerfiles and workflows were not run in this environment (no Docker daemon, no GitHub runner): CI will be their first real run.
* Pin the Python and nginx base images by digest before production.
