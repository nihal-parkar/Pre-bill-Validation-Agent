// BillGuard on Azure Container Apps: the smallest practical setup.
// Creates: Log Analytics workspace, Container Apps environment, one managed identity, the API app,
// the web app and a manual migration job. It REUSES your existing Container Registry, Key Vault,
// Azure SQL, AI Foundry and Document Intelligence; it creates none of those.
// Nothing is deployed by reading this file. A person runs it (see docs/deployment.md).

targetScope = 'resourceGroup'

@description('Azure region, for example centralindia.')
param location string = resourceGroup().location

@description('Short prefix for new resource names (letters and digits).')
@minLength(3)
@maxLength(12)
param namePrefix string = 'billguard'

@description('Existing Azure Container Registry name (without .azurecr.io).')
param acrName string

@description('Existing Key Vault that holds the app secrets.')
param keyVaultName string

@description('Image tags to deploy (use the Git commit SHA so rollback is one parameter).')
param apiImageTag string
param webImageTag string

@description('Existing Azure SQL server host name, for example myserver.database.windows.net.')
param sqlServerFqdn string
param sqlDatabaseName string

@description('Microsoft Entra tenant and API app (client) IDs for sign-in. Leave AUTH_MODE as entra in production.')
param entraTenantId string
param entraApiClientId string

@description('Browser origin of the web app. Leave empty to use the generated web app address.')
param webOriginOverride string = ''

@description('Optional Azure AI Foundry settings (non-secret). The key lives in Key Vault as AZURE-AI-FOUNDRY-KEY. Leave the endpoint empty to run without Foundry.')
param foundryEndpoint string = ''
param foundryHighDeployment string = ''
param foundryLowDeployment string = ''

@description('Keep simulated until Graph is deliberately configured and approved.')
@allowed(['simulated', 'graph'])
param emailProvider string = 'simulated'

@description('Add Log Analytics retention in days (30 is the free-tier friendly minimum).')
param logRetentionDays int = 30

var apiName = '${namePrefix}-api'
var webName = '${namePrefix}-web'
var envName = '${namePrefix}-env'
var identityName = '${namePrefix}-id'
var acrLoginServer = '${acrName}.azurecr.io'
var keyVaultUri = 'https://${keyVaultName}${environment().suffixes.keyvaultDns}'

resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' existing = {
  name: acrName
}

resource keyVault 'Microsoft.KeyVault/vaults@2023-07-01' existing = {
  name: keyVaultName
}

resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: identityName
  location: location
}

// A SEPARATE identity for the migration job, so the running API never holds schema-change rights.
// Give this one (and only this one) permission to create/alter tables in the database.
resource migrateIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${namePrefix}-migrate-id'
  location: location
}

// Let the identity pull images and read secrets (read-only roles only).
var acrPullRole = '7f951dda-4ed3-4680-a7ca-43fe172d538d'
var keyVaultSecretsUserRole = '4633458b-17de-406b-b2ca-7ef8c68a6fa4'

resource acrPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(acr.id, identity.id, acrPullRole)
  scope: acr
  properties: {
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', acrPullRole)
  }
}

resource acrPullMigrate 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(acr.id, migrateIdentity.id, acrPullRole)
  scope: acr
  properties: {
    principalId: migrateIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', acrPullRole)
  }
}

resource kvSecretsUser 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(keyVault.id, identity.id, keyVaultSecretsUserRole)
  scope: keyVault
  properties: {
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', keyVaultSecretsUserRole)
  }
}

resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: '${namePrefix}-logs'
  location: location
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: logRetentionDays
  }
}

resource containerEnv 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: envName
  location: location
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logs.properties.customerId
        sharedKey: logs.listKeys().primarySharedKey
      }
    }
  }
}

var webOrigin = empty(webOriginOverride) ? 'https://${webName}.${containerEnv.properties.defaultDomain}' : webOriginOverride

// Secrets are read from Key Vault by the identity; they are never in this file or the image.
// In entra mode no API keys are needed. The Foundry key is only wired up when Foundry is configured.
var useFoundry = !empty(foundryEndpoint)
var secrets = useFoundry ? [
  {
    name: 'foundry-key'
    keyVaultUrl: '${keyVaultUri}/secrets/AZURE-AI-FOUNDRY-KEY'
    identity: identity.id
  }
] : []

var commonEnv = [
  { name: 'BILLGUARD_ENV', value: 'production' }
  { name: 'AUTH_MODE', value: 'entra' }
  { name: 'ENTRA_TENANT_ID', value: entraTenantId }
  { name: 'ENTRA_API_CLIENT_ID', value: entraApiClientId }
  { name: 'DATABASE_PROVIDER', value: 'sqlserver' }
  { name: 'AZURE_SQL_SERVER', value: sqlServerFqdn }
  { name: 'AZURE_SQL_DATABASE', value: sqlDatabaseName }
  { name: 'AZURE_SQL_AUTHENTICATION', value: 'managed_identity' }
  { name: 'EMAIL_PROVIDER', value: emailProvider }
]

var foundryEnv = useFoundry ? [
  { name: 'AZURE_AI_FOUNDRY_ENDPOINT', value: foundryEndpoint }
  { name: 'AZURE_AI_FOUNDRY_HIGH_DEPLOYMENT', value: foundryHighDeployment }
  { name: 'AZURE_AI_FOUNDRY_LOW_DEPLOYMENT', value: foundryLowDeployment }
  { name: 'AZURE_AI_FOUNDRY_KEY', secretRef: 'foundry-key' }
] : []

resource api 'Microsoft.App/containerApps@2024-03-01' = {
  name: apiName
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identity.id}': {} }
  }
  dependsOn: [acrPull, kvSecretsUser]
  properties: {
    managedEnvironmentId: containerEnv.id
    configuration: {
      activeRevisionsMode: 'Multiple' // keeps the previous revision for one-command rollback
      ingress: { external: true, targetPort: 8000, transport: 'auto', allowInsecure: false }
      registries: [{ server: acrLoginServer, identity: identity.id }]
      secrets: secrets
    }
    template: {
      containers: [
        {
          name: 'api'
          image: '${acrLoginServer}/billguard-api:${apiImageTag}'
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: concat(commonEnv, foundryEnv, [
            { name: 'AZURE_SQL_MANAGED_IDENTITY_CLIENT_ID', value: identity.properties.clientId }
            { name: 'DATABASE_RUN_MIGRATIONS', value: 'false' } // migrations run in the job below, once per release
            { name: 'CORS_ALLOWED_ORIGINS', value: webOrigin }
          ])
          probes: [
            { type: 'Liveness', httpGet: { path: '/api/health', port: 8000 }, periodSeconds: 30 }
            { type: 'Readiness', httpGet: { path: '/api/v1/health/ready', port: 8000 }, periodSeconds: 15 }
          ]
        }
      ]
      scale: { minReplicas: 1, maxReplicas: 2 }
    }
  }
}

resource web 'Microsoft.App/containerApps@2024-03-01' = {
  name: webName
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identity.id}': {} }
  }
  dependsOn: [acrPull]
  properties: {
    managedEnvironmentId: containerEnv.id
    configuration: {
      activeRevisionsMode: 'Multiple'
      ingress: { external: true, targetPort: 8080, transport: 'auto', allowInsecure: false }
      registries: [{ server: acrLoginServer, identity: identity.id }]
    }
    template: {
      containers: [
        {
          name: 'web'
          image: '${acrLoginServer}/billguard-web:${webImageTag}'
          resources: { cpu: json('0.25'), memory: '0.5Gi' }
          probes: [
            { type: 'Liveness', httpGet: { path: '/healthz', port: 8080 }, periodSeconds: 30 }
          ]
        }
      ]
      scale: { minReplicas: 1, maxReplicas: 2 }
    }
  }
}

// Manual job: run once per release BEFORE shifting traffic. Use a database login that may change the schema.
resource migrate 'Microsoft.App/jobs@2024-03-01' = {
  name: '${namePrefix}-migrate'
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${migrateIdentity.id}': {} }
  }
  dependsOn: [acrPullMigrate]
  properties: {
    environmentId: containerEnv.id
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 600
      replicaRetryLimit: 0
      manualTriggerConfig: { parallelism: 1, replicaCompletionCount: 1 }
      registries: [{ server: acrLoginServer, identity: migrateIdentity.id }]
    }
    template: {
      containers: [
        {
          name: 'migrate'
          image: '${acrLoginServer}/billguard-api:${apiImageTag}'
          command: ['python', '-m', 'scripts.migrate']
          resources: { cpu: json('0.25'), memory: '0.5Gi' }
          env: concat(commonEnv, [
            { name: 'AZURE_SQL_MANAGED_IDENTITY_CLIENT_ID', value: migrateIdentity.properties.clientId }
          ])
        }
      ]
    }
  }
}

output apiUrl string = 'https://${api.properties.configuration.ingress.fqdn}'
output webUrl string = 'https://${web.properties.configuration.ingress.fqdn}'
output apiIdentityName string = identity.name
output migrateIdentityName string = migrateIdentity.name
