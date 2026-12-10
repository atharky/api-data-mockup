#Requires -Version 7.4
<#
.SYNOPSIS
  Borra el grupo de recursos, purga el Key Vault y, con -IncludeEntra, los dos registros de aplicación.
#>
param(
    [Parameter(Mandatory)][string]$Prefix,
    [Parameter(Mandatory)][string]$ResourceGroup,
    [switch]$IncludeEntra,
    [switch]$Force
)
. "$PSScriptRoot/common.ps1"

$what = "el grupo de recursos '$ResourceGroup'" + ($IncludeEntra ? " y los registros '$Prefix-api' y '$Prefix-client'" : '')
if (-not $Force -and (Read-Host "Se va a borrar $what. Escribe 'si' para continuar") -ne 'si') { return }

if ((az group exists --name $ResourceGroup) -eq 'true') {
    $vaults = @(az keyvault list --resource-group $ResourceGroup -o json | ConvertFrom-Json)
    Write-Host "Borrando $ResourceGroup (tarda unos minutos)"
    az group delete --name $ResourceGroup --yes
    # Un Key Vault borrado queda retenido 7 días y su nombre sigue ocupado: se purga.
    foreach ($vault in $vaults) {
        Write-Host "Purgando el Key Vault $($vault.name)"
        az keyvault purge --name $vault.name --location $vault.location
    }
}

if ($IncludeEntra) {
    foreach ($name in "$Prefix-client", "$Prefix-api") {
        $app = Get-EntraApp $name
        if ($app) {
            Write-Host "Borrando el registro $name"
            az ad app delete --id $app.id
        }
    }
}
