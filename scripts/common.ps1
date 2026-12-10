# Funciones compartidas por los scripts. Se carga con dot-sourcing.
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true   # un `az` que falla detiene el script

$RoleName = 'Orders.Read'
$SecretName = 'client-secret'

function Get-EntraApp([string]$DisplayName) {
    $apps = @(az ad app list --filter "displayName eq '$DisplayName'" -o json | ConvertFrom-Json)
    if ($apps.Count -gt 1) { throw "Hay más de un registro de aplicación llamado '$DisplayName'." }
    if ($apps.Count -eq 1) { $apps[0] }
}

function Get-ServicePrincipal([string]$AppId) {
    @(az ad sp list --filter "appId eq '$AppId'" -o json | ConvertFrom-Json) | Select-Object -First 1
}

# Escribe un objeto como JSON en un fichero temporal (fuera del repositorio) y devuelve la ruta.
# Evita los problemas de comillas al pasar JSON a `az` desde PowerShell.
function New-JsonFile($Value) {
    $path = [IO.Path]::GetTempFileName()
    ConvertTo-Json -InputObject $Value -Depth 10 | Set-Content -Path $path -Encoding utf8
    $path
}
