#Requires -Version 7.4
<#
.SYNOPSIS
  Crea (o completa) los dos registros de aplicación de Entra ID. Es idempotente.

  - <Prefix>-api:    la API, con el URI api://<client-id> y el rol de aplicación Orders.Read.
  - <Prefix>-client: el service principal que usará Power BI, con el rol Orders.Read concedido.

  No crea ningún secreto: de eso se encarga deploy.ps1, cuando ya existe el Key Vault.
#>
param(
    [Parameter(Mandatory)][string]$Prefix
)
. "$PSScriptRoot/common.ps1"

# --- API -----------------------------------------------------------------------
$api = Get-EntraApp "$Prefix-api"
if (-not $api) {
    Write-Host "Creando el registro $Prefix-api"
    $api = az ad app create --display-name "$Prefix-api" --sign-in-audience AzureADMyOrg -o json | ConvertFrom-Json
}

$apiUri = "api://$($api.appId)"
if ($api.identifierUris -notcontains $apiUri) {
    Write-Host "Añadiendo el URI de id. de aplicación $apiUri"
    az ad app update --id $api.id --identifier-uris @($api.identifierUris) $apiUri
}

$role = $api.appRoles | Where-Object value -eq $RoleName
if (-not $role) {
    Write-Host "Añadiendo el rol de aplicación $RoleName"
    $role = @{
        id                 = (New-Guid).Guid
        value              = $RoleName
        displayName        = $RoleName
        description        = 'Leer pedidos'
        allowedMemberTypes = @('Application')   # para aplicaciones, no para usuarios
        isEnabled          = $true
    }
    $file = New-JsonFile @(@($api.appRoles) + $role)
    az ad app update --id $api.id --app-roles "@$file"
    Remove-Item $file
}

$apiSp = Get-ServicePrincipal $api.appId
if (-not $apiSp) {
    $apiSp = az ad sp create --id $api.appId -o json | ConvertFrom-Json
}

# --- Cliente -------------------------------------------------------------------
$client = Get-EntraApp "$Prefix-client"
if (-not $client) {
    Write-Host "Creando el registro $Prefix-client"
    $client = az ad app create --display-name "$Prefix-client" --sign-in-audience AzureADMyOrg -o json | ConvertFrom-Json
}

# Permiso solicitado: es lo que muestra el portal en «Permisos de API».
$file = New-JsonFile @(@{
    resourceAppId  = $api.appId
    resourceAccess = @(@{ id = $role.id; type = 'Role' })
})
az ad app update --id $client.id --required-resource-accesses "@$file"
Remove-Item $file

$clientSp = Get-ServicePrincipal $client.appId
if (-not $clientSp) {
    $clientSp = az ad sp create --id $client.appId -o json | ConvertFrom-Json
}

# Consentimiento de administrador: para un rol de aplicación equivale a esta asignación.
$assignmentsUrl = "https://graph.microsoft.com/v1.0/servicePrincipals/$($clientSp.id)/appRoleAssignments"
$assignments = (az rest --method get --url $assignmentsUrl -o json | ConvertFrom-Json).value
if (-not ($assignments | Where-Object { $_.resourceId -eq $apiSp.id -and $_.appRoleId -eq $role.id })) {
    Write-Host "Concediendo $RoleName a $Prefix-client"
    $file = New-JsonFile @{ principalId = $clientSp.id; resourceId = $apiSp.id; appRoleId = $role.id }
    # Un rol o un service principal recién creados tardan unos segundos en estar disponibles.
    foreach ($attempt in 1..6) {
        try {
            az rest --method post --url $assignmentsUrl --body "@$file" --headers 'Content-Type=application/json' -o none
            break
        }
        catch {
            if ($attempt -eq 6) { throw }
            Write-Host '  Entra aún no ha propagado los cambios; reintento en 10 s'
            Start-Sleep -Seconds 10
        }
    }
    Remove-Item $file
}

Write-Host ''
Write-Host "API      $Prefix-api      client id: $($api.appId)   URI: $apiUri"
Write-Host "Cliente  $Prefix-client   client id: $($client.appId)"
Write-Host 'Siguiente paso: scripts/deploy.ps1'
