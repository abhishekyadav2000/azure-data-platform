// ---------------------------------------------------------------------------
// Azure infrastructure for the retail data platform (Bicep / Infrastructure-as-Code)
//
// Provisions the cloud resources the pipeline and dashboard run on:
//   - Storage account + blob container   (raw + processed data lake)
//   - Azure SQL server + database         (analytics warehouse)
//   - App Service plan + web app          (Streamlit dashboard)
//   - Log Analytics workspace             (monitoring/observability)
//
// Deploy:
//   az group create -n rg-data-platform -l eastus
//   az deployment group create -g rg-data-platform -f infra/main.bicep \
//     -p sqlAdminPassword='<strong-password>'
// ---------------------------------------------------------------------------

@description('Deployment location')
param location string = resourceGroup().location

@description('Short name prefix for resources')
param prefix string = 'saleslytics'

@description('SQL admin login')
param sqlAdminLogin string = 'sqladmin'

@description('SQL admin password')
@secure()
param sqlAdminPassword string

var uniqueSuffix = uniqueString(resourceGroup().id)
var storageName = toLower('${prefix}st${uniqueSuffix}')
var sqlServerName = toLower('${prefix}-sql-${uniqueSuffix}')
var appName = '${prefix}-dash-${uniqueSuffix}'

// ---- Storage (data lake) ----
resource storage 'Microsoft.Storage/storageAccounts@2023-01-01' = {
  name: storageName
  location: location
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: {
    minimumTlsVersion: 'TLS1_2'
    allowBlobPublicAccess: false
  }
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2023-01-01' = {
  parent: storage
  name: 'default'
}

resource rawContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-01-01' = {
  parent: blobService
  name: 'raw'
  properties: { publicAccess: 'None' }
}

resource processedContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-01-01' = {
  parent: blobService
  name: 'processed'
  properties: { publicAccess: 'None' }
}

// ---- Azure SQL (warehouse) ----
resource sqlServer 'Microsoft.Sql/servers@2023-05-01-preview' = {
  name: sqlServerName
  location: location
  properties: {
    administratorLogin: sqlAdminLogin
    administratorLoginPassword: sqlAdminPassword
    minimalTlsVersion: '1.2'
  }
}

resource sqlDb 'Microsoft.Sql/servers/databases@2023-05-01-preview' = {
  parent: sqlServer
  name: 'salesdw'
  location: location
  sku: { name: 'Basic', tier: 'Basic' }
}

resource sqlFirewall 'Microsoft.Sql/servers/firewallRules@2023-05-01-preview' = {
  parent: sqlServer
  name: 'AllowAzureServices'
  properties: { startIpAddress: '0.0.0.0', endIpAddress: '0.0.0.0' }
}

// ---- Monitoring ----
resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: '${prefix}-logs-${uniqueSuffix}'
  location: location
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 30
  }
}

// ---- App Service (dashboard) ----
resource plan 'Microsoft.Web/serverfarms@2023-12-01' = {
  name: '${prefix}-plan'
  location: location
  sku: { name: 'B1', tier: 'Basic' }
  properties: { reserved: true } // Linux
}

resource webapp 'Microsoft.Web/sites@2023-12-01' = {
  name: appName
  location: location
  properties: {
    serverFarmId: plan.id
    siteConfig: {
      linuxFxVersion: 'PYTHON|3.11'
      appCommandLine: 'streamlit run src/dashboard/app.py --server.port 8000 --server.address 0.0.0.0'
      appSettings: [
        { name: 'AZURE_SQL_SERVER', value: sqlServer.properties.fullyQualifiedDomainName }
        { name: 'AZURE_SQL_DB', value: 'salesdw' }
      ]
    }
  }
}

output storageAccount string = storage.name
output sqlServerFqdn string = sqlServer.properties.fullyQualifiedDomainName
output dashboardUrl string = 'https://${webapp.properties.defaultHostName}'
