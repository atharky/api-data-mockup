// Infraestructura de la API de prueba. Se despliega en un grupo de recursos propio.

@description('Prefijo de los nombres de recurso: minúsculas y dígitos, empieza por letra.')
@minLength(3)
@maxLength(10)
param prefix string

param location string = resourceGroup().location

@description('F1 es gratuito y solo ofrece el stream de logs; B1 añade Log Analytics.')
@allowed(['F1', 'B1'])
param sku string = 'F1'

@description('Audiencias aceptadas por la API, separadas por comas.')
param allowedAudiences string

@description('Id. de objeto del usuario que despliega: podrá leer y escribir secretos en el Key Vault.')
param deployerObjectId string

param appVersion string = '1.0.0'

var suffix = uniqueString(resourceGroup().id)
// No he podido confirmar que el plan gratuito admita la configuración de diagnóstico, así que solo se crea con B1.
var useLogAnalytics = sku != 'F1'

resource plan 'Microsoft.Web/serverfarms@2023-12-01' = {
  name: '${prefix}-plan'
  location: location
  kind: 'linux'
  sku: { name: sku }
  properties: { reserved: true } // Linux
}

resource site 'Microsoft.Web/sites@2023-12-01' = {
  name: '${prefix}-api-${suffix}'
  location: location
  kind: 'app,linux'
  properties: {
    serverFarmId: plan.id
    httpsOnly: true
    siteConfig: {
      linuxFxVersion: 'PYTHON|3.12'
      appCommandLine: 'python -m uvicorn app.main:app --host 0.0.0.0 --port 8000'
      alwaysOn: sku != 'F1'
      minTlsVersion: '1.2'
      ftpsState: 'Disabled'
      appSettings: [
        { name: 'TENANT_ID', value: subscription().tenantId }
        { name: 'ALLOWED_AUDIENCES', value: allowedAudiences }
        { name: 'REQUIRED_ROLE', value: 'Orders.Read' }
        { name: 'APP_VERSION', value: appVersion }
        { name: 'SCM_DO_BUILD_DURING_DEPLOYMENT', value: 'true' } // instala requirements.txt al desplegar
      ]
    }
  }
}

// Guarda la salida de la consola en el sistema de ficheros: es lo que lee `az webapp log tail`.
resource siteLogs 'Microsoft.Web/sites/config@2023-12-01' = {
  parent: site
  name: 'logs'
  properties: {
    httpLogs: { fileSystem: { enabled: true, retentionInDays: 3, retentionInMb: 35 } }
  }
}

resource workspace 'Microsoft.OperationalInsights/workspaces@2023-09-01' = if (useLogAnalytics) {
  name: '${prefix}-logs'
  location: location
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 30
  }
}

resource diagnostics 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = if (useLogAnalytics) {
  name: 'to-log-analytics'
  scope: site
  properties: {
    workspaceId: workspace.id
    logs: [
      { category: 'AppServiceConsoleLogs', enabled: true }
      { category: 'AppServiceHTTPLogs', enabled: true }
    ]
  }
}

// Solo guarda el secreto del cliente para que lo lea quien despliega; la API no lo necesita.
resource vault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: take('${prefix}-kv-${suffix}', 24)
  location: location
  properties: {
    tenantId: subscription().tenantId
    sku: { family: 'A', name: 'standard' }
    softDeleteRetentionInDays: 7
    accessPolicies: [
      {
        tenantId: subscription().tenantId
        objectId: deployerObjectId
        permissions: { secrets: ['get', 'list', 'set', 'delete', 'purge'] }
      }
    ]
  }
}

output webAppName string = site.name
output hostName string = site.properties.defaultHostName
output keyVaultName string = vault.name
output logAnalyticsWorkspace string = useLogAnalytics ? workspace.name : ''
