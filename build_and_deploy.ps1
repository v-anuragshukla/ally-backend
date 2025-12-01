<#  
Combined build & deploy script for Azure Container App via ACR with modern auth patterns.

Usage (PowerShell):
  ./build_and_deploy.ps1
Optional parameters can be passed to override defaults.

Example:
  ./build_and_deploy.ps1 -ACRName fpsandboxallyregistrysc -ImageName fastapi-score -ImageTag latest -KeyVaultName fp-sandbox-ally-akv
#>
[CmdletBinding()]
param(
  [string]$ResourceGroup      = 'rg-clz-prod-gwc-management-mdfc-export',
  [string]$Location           = 'westeurope',
  [string]$ACRName            = 'containerregdatev',
  [string]$ContainerAppName   = 'containerapp-datev',
  [string]$EnvironmentName    = 'container-env',
  [string]$ImageName          = 'fastapi-score',
  [string]$ImageTag           = '',  # Empty by default, will be auto-generated
  [string]$KeyVaultName       = 'datev-key-vault',
  [switch]$HydrateEnvFromKeyVault = $true
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

# Generate a unique tag if not provided
if (-not $ImageTag -or $ImageTag -eq '') {
    $timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $randomId = -join ((48..57) + (97..122) | Get-Random -Count 6 | ForEach-Object { [char]$_ })
    $ImageTag = "v-${timestamp}-${randomId}"
    Write-Host "Auto-generated image tag: $ImageTag" -ForegroundColor Yellow
}

function Info($m){ Write-Host "[INFO] $m" -ForegroundColor Cyan }
function Err ($m){ Write-Host "[ERR ] $m" -ForegroundColor Red }

# Ensure Azure CLI installed
try { az --version > $null } catch { Err 'Azure CLI not found. Install az before running.'; exit 1 }

if (-not (Test-Path './Dockerfile')) { Err 'Dockerfile not found.'; exit 1 }

$imageRef = "${ImageName}:${ImageTag}"
Info "Building image in ACR '$ACRName' with tag '$imageRef'..."
Info "This unique image tag ensures a fresh deployment with no caching issues."
az acr build --registry $ACRName --image $imageRef . | Out-Host

$fullImage = "$ACRName.azurecr.io/${ImageName}:${ImageTag}"
Info "Built image: $fullImage"

# Ensure admin user enabled (fallback)
Info "Enabling ACR admin user if not already..."
az acr update --name $ACRName --admin-enabled true | Out-Null

# Ensure RG exists
if (-not (az group exists --name $ResourceGroup | ConvertFrom-Json)) {
  Err "Resource group '$ResourceGroup' not found"; exit 1
}

$exists = $false
try { if (az containerapp show --name $ContainerAppName --resource-group $ResourceGroup --only-show-errors 2>$null) { $exists = $true } } catch {}

if (-not $exists) {
  Info "Creating Container App with placeholder image..."
  az containerapp create `
    --name $ContainerAppName --resource-group $ResourceGroup --environment $EnvironmentName `
    --image mcr.microsoft.com/azuredocs/containerapps-helloworld:latest `
    --ingress external --target-port 8000 --cpu 0.5 --memory 1Gi --min-replicas 1 --max-replicas 1 | Out-Null

  az containerapp identity assign --name $ContainerAppName --resource-group $ResourceGroup | Out-Null
} else {
  Info "Updating identity for Container App '$ContainerAppName'..."
  az containerapp identity assign --name $ContainerAppName --resource-group $ResourceGroup | Out-Null
}

# Assign managed identity pull permissions
#$principalId = az containerapp show --name $ContainerAppName --resource-group $ResourceGroup --query identity.principalId -o tsv
$acrId = az acr show --name $ACRName --query id -o tsv

# if ($principalId) {
#   Info "Assigning AcrPull role to the container app identity..."
#   #az role assignment create --assignee $principalId --role AcrPull --scope $acrId | Out-Null
#   Info "Waiting for role propagation..."
#   Start-Sleep -Seconds 60
# } else {
#   Err "No principalId found. Skipping managed identity assignment."
# }

# Register the ACR with Container App using identity
Info "Configuring registry config for managed identity access..."
az containerapp registry set --name $ContainerAppName --resource-group $ResourceGroup `
  --server "$ACRName.azurecr.io" --identity system | Out-Null

# Set Intent to use image
Info "Updating Container App to use the new image..."
$revisionSuffix = $ImageTag.Replace(":", "-").Replace(".", "-")
Info "Creating new revision with suffix: $revisionSuffix"
az containerapp update --name $ContainerAppName --resource-group $ResourceGroup --image $fullImage --revision-suffix $revisionSuffix | Out-Null

if ($LASTEXITCODE -ne 0) {
  Err "Managed identity pull failed; falling back to admin credentials"
  $creds = az acr credential show --name $ACRName --query "{username:username,password:passwords[0].value}" | ConvertFrom-Json

  Info "Configuring registry fallback with admin credentials..."
  az containerapp registry set --name $ContainerAppName --resource-group $ResourceGroup `
    --server "$ACRName.azurecr.io" --username $creds.username --password $creds.password | Out-Null

  Info "Retrying image update..."
  az containerapp update --name $ContainerAppName --resource-group $ResourceGroup --image $fullImage --revision-suffix $revisionSuffix | Out-Null
}

# Optionally configure Key Vault
if ($KeyVaultName) {
  $kvUrl = "https://${KeyVaultName}.vault.azure.net/"
  Info "Adding KEYVAULT_URL environment variable..."
  az containerapp update --name $ContainerAppName --resource-group $ResourceGroup --set-env-vars "KEYVAULT_URL=$kvUrl" | Out-Null

  if ($principalId) {
    Info "Giving Key Vault secret access to container identity..."
    az keyvault set-policy --name $KeyVaultName --object-id $principalId --secret-permissions get list | Out-Null
  }

  if ($HydrateEnvFromKeyVault) {
    Info "Hydrating app environment from Key Vault (fallback)..."
    $nameMap = @{
      'SEARCH_ENDPOINT'            = 'search-endpoint'
      'SEARCH_API_KEY'             = 'search-api-key'
      'SEARCH_DOCUMENT_INDEX'      = 'search-document-index'
      'SEARCH_POLICY_INDEX'        = 'search-policy-index'
      'OPENAI_ENDPOINT'            = 'openai-endpoint'
      'OPENAI_API_KEY'             = 'openai-api-key'
      'OPENAI_API_VERSION'         = 'openai-api-version'
      'OPENAI_DEPLOYMENT'          = 'openai-deployment'
      'OPENAI_EMBEDDING_DEPLOYMENT'= 'openai-embedding-deployment'
    }
    $pairs = @()
    foreach ($envName in $nameMap.Keys) {
      $secretName = $nameMap[$envName]
      try { $val = az keyvault secret show --vault-name $KeyVaultName --name $secretName --query value -o tsv 2>$null } catch { $val = $null }
      if ($val) { $pairs += "$envName=$val" }
    }
    if ($pairs.Count -gt 0) {
      az containerapp update --name $ContainerAppName --resource-group $ResourceGroup --set-env-vars $pairs | Out-Null
    }
  }
}

# Output FQDN
try {
  $fqdn = az containerapp show --name $ContainerAppName --resource-group $ResourceGroup --query properties.configuration.ingress.fqdn -o tsv
  if ($fqdn) { Write-Host "FQDN: https://$fqdn" -ForegroundColor Green }
} catch {}

Info "Deployment complete."