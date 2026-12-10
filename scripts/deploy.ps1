#Requires -Version 7.4
<#
.SYNOPSIS
  Despliega la infraestructura (Bicep) y el código, y guarda el secreto del cliente en el Key Vault.
  Se puede ejecutar varias veces. Antes hay que ejecutar setup-entra.ps1.

.PARAMETER Audiences
  Audiencias que acepta la API. Si se omite, se conservan las que ya tenga la aplicación web
  y, en el primer despliegue, se usan api://<client-id> y <client-id>.

.PARAMETER RotateSecret
  Genera un secreto nuevo para el cliente y sustituye al anterior.
#>
param(
    [Parameter(Mandatory)][string]$Prefix,
    [Parameter(Mandatory)][string]$ResourceGroup,
    [Parameter(Mandatory)][string]$Location,
    [ValidateSet('F1', 'B1')][string]$Sku = 'F1',
    [string[]]$Audiences,
    [switch]$RotateSecret
)
. "$PSScriptRoot/common.ps1"
$repo = Split-Path $PSScriptRoot

$api = Get-EntraApp "$Prefix-api"
$client = Get-EntraApp "$Prefix-client"
if (-not $api -or -not $client) { throw 'Faltan los registros de aplicación: ejecuta antes scripts/setup-entra.ps1.' }

# --- Infraestructura -----------------------------------------------------------
az group create --name $ResourceGroup --location $Location -o none

if (-not $Audiences) {
    $existing = @(az webapp list --resource-group $ResourceGroup -o json | ConvertFrom-Json) |
        Where-Object name -like "$Prefix-api-*" | Select-Object -First 1
    if ($existing) {
        $settings = az webapp config appsettings list --resource-group $ResourceGroup --name $existing.name -o json | ConvertFrom-Json
        $Audiences = ($settings | Where-Object name -eq 'ALLOWED_AUDIENCES').value -split ','
    }
}
if (-not $Audiences) { $Audiences = "api://$($api.appId)", $api.appId }
Write-Host "Audiencias aceptadas: $($Audiences -join ', ')"

$deployer = az ad signed-in-user show --query id -o tsv
Write-Host 'Desplegando la infraestructura'
$out = az deployment group create --resource-group $ResourceGroup --name main `
    --template-file "$repo/infra/main.bicep" `
    --parameters prefix=$Prefix location=$Location sku=$Sku deployerObjectId=$deployer "allowedAudiences=$($Audiences -join ',')" `
    --query properties.outputs -o json | ConvertFrom-Json
$webApp = $out.webAppName.value
$vault = $out.keyVaultName.value

# --- Secreto del cliente: va de Entra al Key Vault sin pasar por pantalla ni por el repositorio --
$stored = @(az keyvault secret list --vault-name $vault -o json | ConvertFrom-Json) | Where-Object name -eq $SecretName
if ($RotateSecret -or -not $stored) {
    Write-Host 'Creando el secreto del cliente y guardándolo en el Key Vault'
    $file = [IO.Path]::GetTempFileName()   # fichero temporal del usuario, fuera del repositorio
    try {
        # Sin --append: el secreto nuevo sustituye a los anteriores.
        $secret = az ad app credential reset --id $client.id --display-name 'powerbi' --years 1 --query password -o tsv 2>$null
        Set-Content -Path $file -Value $secret -NoNewline -Encoding utf8
        az keyvault secret set --vault-name $vault --name $SecretName --file $file --encoding utf-8 -o none
    }
    finally {
        Remove-Item $file -Force
        $secret = $null
    }
}

# --- Código --------------------------------------------------------------------
Write-Host 'Desplegando el código'
$zip = Join-Path ([IO.Path]::GetTempPath()) "$Prefix-api.zip"
Remove-Item $zip -ErrorAction Ignore
Push-Location $repo
try {
    # tar y no Compress-Archive: genera rutas con «/», que es lo que espera Linux.
    tar -a -c -f $zip --exclude=__pycache__ app requirements.txt
}
finally { Pop-Location }
az webapp deploy --resource-group $ResourceGroup --name $webApp --src-path $zip --type zip -o none
Remove-Item $zip

Write-Host ''
Write-Host "URL de la API   https://$($out.hostName.value)"
Write-Host "Aplicación web  $webApp"
Write-Host "Key Vault       $vault   (secreto: $SecretName)"
if ($out.logAnalyticsWorkspace.value) { Write-Host "Log Analytics   $($out.logAnalyticsWorkspace.value)" }
Write-Host "API             client id $($api.appId)"
Write-Host "Cliente         client id $($client.appId)"
