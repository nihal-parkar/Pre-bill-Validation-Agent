<#
 Deploys BillGuard to Azure Container Apps WITHOUT Docker on your computer.
 `az acr build` uploads the source and Azure builds the images in the cloud.
 Run each step yourself; nothing here runs on its own. Needs: Azure CLI (az login), a resource group,
 an Azure Container Registry, a Key Vault with the secrets listed in docs/deployment.md.
 Models stay in Microsoft Foundry; the app calls them through AZURE_AI_FOUNDRY_ENDPOINT.
#>
param(
  [Parameter(Mandatory)] [string] $ResourceGroup,
  [Parameter(Mandatory)] [string] $AcrName,
  [Parameter(Mandatory)] [string] $ParametersFile,   # copy deploy\bicep\main.parameters.example.json and fill it in
  [switch] $WhatIfOnly                                # preview the Bicep changes without deploying
)
$ErrorActionPreference = "Stop"
$tag = (git rev-parse --short HEAD)
if (-not $tag) { throw "Run this from the repository root (git commit hash is used as the image tag)." }

Write-Host "1/4 Building the API image in Azure (no local Docker)..."
az acr build --registry $AcrName --image "billguard-api:$tag" --file deploy/Dockerfile.backend . 
Write-Host "2/4 Building the web image in Azure..."
az acr build --registry $AcrName --image "billguard-web:$tag" --file deploy/Dockerfile.frontend .

$common = @("--resource-group", $ResourceGroup, "--template-file", "deploy/bicep/main.bicep",
            "--parameters", "@$ParametersFile", "apiImageTag=$tag", "webImageTag=$tag")
if ($WhatIfOnly) {
  Write-Host "3/4 Preview only (nothing is changed)..."
  az deployment group what-if @common
  return
}
Write-Host "3/4 Deploying Container Apps, identity and settings..."
az deployment group create @common
Write-Host "4/4 Running migrations once, then check:"
Write-Host "   az containerapp job start --name billguard-migrate --resource-group $ResourceGroup"
Write-Host "   python scripts\azure_e2e_check.py --api-url https://<api-fqdn>"
