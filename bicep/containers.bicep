// ------------------
//    PARAMETERS
// ------------------

@description('The location where the resources will be created.')
param location string = resourceGroup().location

@description('The prefix to use for all resource names')
param prefix string

@description('Worker config to use')
param workerConfigString string = loadTextContent('../config/workers.json')

@description('The name of the existing container app environment.')
param containerAppsEnvironmentName string

resource containerAppsEnvironment 'Microsoft.App/managedEnvironments@2024-03-01' existing = {
  name: containerAppsEnvironmentName
}

@description('Name of the redis service')
param redisName string

@description('Name of the redis database')
param redisDbName string

@description('Name of redis private DNS zone')
param redisPrivateDnsZoneName string

resource redis 'Microsoft.Cache/redisEnterprise@2025-08-01-preview' existing = {
  name: redisName
}

resource redisDb 'Microsoft.Cache/redisEnterprise/databases@2025-08-01-preview' existing = {
  name: redisDbName
  parent: redis
}

var redisInfo object = {
  redisName: redisName
  hostname: '${redisName}.${redisPrivateDnsZoneName}'
  port: '10000'
  connectionString: 'redis://:${redisDb.listKeys().primaryKey}@${redisName}.${redisPrivateDnsZoneName}:10000'
  connectionStringNoProtocol: '${redisName}.${redisPrivateDnsZoneName}:10000'
  redisKey: redisDb.listKeys().primaryKey
}

// ------------------
// Images
// ------------------

// Images are deployed by digest, from config/images.lock.json (written by
// `./main.py update-images`), so a deploy never changes the code that runs
@description('An image pinned to a digest, an entry in config/images.lock.json')
type pinnedImage = {
  image: string
  tag: string
  digest: string
  revision: string?
  resolvedAt: string?
}

type pinnedImages = {
  hint: pinnedImage
  hintr: pinnedImage
  hintrWorker: pinnedImage
  hintDbMigrate: pinnedImage
}

@description('Pinned images for this environment, from config/images.lock.json')
param images pinnedImages

func imageRef(pinned pinnedImage) string => '${pinned.image}@${pinned.digest}'

// The same tags `update-images` sets, see scripts/common/resources.py
func imageTags(pinned pinnedImage) object => {
  'image-tag': pinned.tag
  'image-digest': pinned.digest
  'image-revision': pinned.?revision ?? 'unknown'
}

// ------------------
// App config
// ------------------

// module appConfigModule 'app_configuration.bicep' = {
//   name: 'app-config-module'
// }

// var configInfo = appConfigModule.outputs.configInfo

// ------------------
// Migrate DB
// ------------------

module migrateDbModule 'app/migrate_db.bicep' = {
  name: 'migrateDb'
  params: {
    prefix: prefix
    location: location
    containerAppsEnvironmentName: containerAppsEnvironmentName
    dbMigrateImage: imageRef(images.hintDbMigrate)
    imageTags: imageTags(images.hintDbMigrate)
    databaseName: databaseName
    postgresServerName: postgresServerName
    dbPassword: dbPassword
  }
}

// ------------------
// HINTR
// ------------------

@description('hintr container app name')
param hintrName string

@description('Name of uploads volume')
param uploadsVolume string = 'uploads-volume'

@description('Name of results volume')
param resultsVolume string = 'results-volume'

@description('hintr container CPU cores, as a string because Bicep has no decimal type, e.g. "0.5", "2"')
param hintrCpu string

@description('hintr container memory, e.g. "1Gi", "4Gi". Must be 2x CPU on the Consumption profile')
param hintrMemory string

resource hintr 'Microsoft.App/containerApps@2024-03-01' = {
  name: hintrName
  location: location
  tags: imageTags(images.hintr)
  properties: {
    managedEnvironmentId: containerAppsEnvironment.id
    configuration: {
      ingress: {
        external: true
        targetPort: 8888
        allowInsecure: true
      }
    }
    template: {
      containers: [
        {
          name: 'hintr'
          image: imageRef(images.hintr)
          command: [
            '/usr/local/bin/hintr_api'
          ]
          args: [
            '--workers'
            '0'
            '--results-dir'
            '/results'
            '--inputs-dir'
            '/uploads'
            '--port'
            '8888'
            '--health-check-interval'
            // Azure closes idle tcp connection after 4 mins, so make interval
            // slighty less than this
            '210'
          ]
          env: [
            {
              name: 'REDIS_URL'
              value: redisInfo.connectionString
            }
            {
              name: 'HINTR_WORKER_CONFIG'
              value: workerConfigString
            }
          ]
          resources: {
            cpu: json(hintrCpu)
            memory: hintrMemory
          }
          volumeMounts: [
            {
              volumeName: uploadsVolume
              mountPath: '/uploads'
            }
            {
              volumeName: resultsVolume
              mountPath: '/results'
            }
          ]
        }
      ]
      scale: {
        minReplicas: 0
        maxReplicas: 4
      }
      volumes: [
        {
          name: uploadsVolume
          storageType: 'AzureFile'
          storageName: 'uploads-mount-r'
        }
        {
          name: resultsVolume
          storageType: 'AzureFile'
          storageName: 'results-mount-rw'
        }
      ]
    }
    workloadProfileName: 'Consumption'
  }
}

// ------------------
// Queue length function app
// ------------------

@description('The name of the log analytics workspace. If set, it overrides the name generated by the template.')
param logAnalyticsWorkspaceName string

@description('The resource group the log analytics workspace is in.')
param logsResourceGroup string

resource logAnalyticsWorkspace 'Microsoft.OperationalInsights/workspaces@2021-06-01' existing = {
  name: logAnalyticsWorkspaceName
  scope: resourceGroup(logsResourceGroup)
}

@description('The name of the active jobs function app')
param activeJobsFunctionAppName string

@description('The name of the main hint resource group')
param hintResourceGroup string

@description('The name of the blob storage for function app.')
param faBlobStorageAccountName string

@description('The name of the function app storage container')
param faStorageContainerName string

resource vnet 'Microsoft.Network/virtualNetworks@2024-01-01' existing = {
  name: vnetName
}

resource faSubnet 'Microsoft.Network/virtualNetworks/subnets@2023-11-01' existing = {
  name: '${prefix}-functionapp-subnet'
  parent: vnet
}

module activeJobsFunctionAppModule 'app/active_jobs_fa.bicep' = {
  name: 'activeJobs'
  params: {
    location: location
    prefix: prefix
    redisConnectionString: redisInfo.connectionString
    faBlobStorageAccountName: faBlobStorageAccountName
    faStorageContainerName: faStorageContainerName
    activeJobsFunctionAppName: activeJobsFunctionAppName
    hintResourceGroup: hintResourceGroup
    logAnalyticsWorkspaceName: logAnalyticsWorkspaceName
    logsResourceGroup: logsResourceGroup
    subnetId: faSubnet.id
  }
}

// ------------------
// HINTR workers
// ------------------

module workerJobModule 'app/worker_job.bicep' = {
  name: 'workerJob'
  params: {
    prefix: prefix
    location: location
    containerAppsEnvironmentName: containerAppsEnvironmentName
    hintrWorkerImage: imageRef(images.hintrWorker)
    imageTags: imageTags(images.hintrWorker)
    redisConnectionString: redisInfo.connectionString
    resultsVolume: resultsVolume
    resultsMount: 'results-mount-rw'
    uploadsVolume: uploadsVolume
    uploadsMount: 'uploads-mount-r'
    workerConfigString: workerConfigString
    activeJobsFAUrl: activeJobsFunctionAppModule.outputs.functionAppUrl
  }
}

// ------------------
// Hint web app
// ------------------

@secure()
@description('Password for the hint database user')
param dbPassword string

@description('hint web app name')
param hintWebAppName string = 'nm-naomi'

@description('Public URL the hint web app is served from')
param applicationUrl string

@description('Storage account name')
param storageAccountName string

resource storageAccount 'Microsoft.Storage/storageAccounts@2023-05-01' existing = {
  name: storageAccountName
}

@description('hint web app service plan name')
param hintAppServicePlanName string

@description('Name for the existing vnet')
param vnetName string

@secure()
@description('URL for issue reports')
param issueReportUrl string

@secure()
@description('Auth0 client id')
param authClientId string

@secure()
@description('Auth0 client secret')
param authClientSecret string

@description('ADR base URL')
param adrUrl string

@description('OAuth2 audience for ADR access tokens')
param authClientAudience string

@description('ADR server URL used for OAuth2')
param authClientAdrServerUrl string

@description('OAuth2 (Auth0) domain used for login')
param authClientUrl string

resource appServicePlan 'Microsoft.Web/serverfarms@2024-04-01' existing = {
  name: hintAppServicePlanName
}

resource hintSubnet 'Microsoft.Network/virtualNetworks/subnets@2023-11-01' existing = {
  name: '${prefix}-hint-subnet'
  parent: vnet
}

@description('Name of the postgres database for hint')
param databaseName string

@description('Name of the postgres server')
param postgresServerName string

resource hintWebApp 'Microsoft.Web/sites@2024-04-01' = {
  name: hintWebAppName
  location: location
  kind: 'app,linux,container'
  tags: imageTags(images.hint)
  properties: {
    serverFarmId: appServicePlan.id
    virtualNetworkSubnetId: hintSubnet.id
    httpsOnly: true
    siteConfig: {
      appSettings: [
        {
          name: 'AVENIR_NM_DB_PASSWORD'
          value: dbPassword
        }
        {
          name: 'APPLICATION_URL'
          value: applicationUrl
        }
        {
          name: 'HINTR_URL'
          value: 'http://${hintr.properties.configuration.ingress.fqdn}'
        }
        {
          name: 'DB_URL'
          value: 'jdbc:postgresql://${postgresServerName}.postgres.database.azure.com/${databaseName}'
        }
        {
          name: 'DOCKER_REGISTRY_SERVER_URL'
          value: 'https://ghcr.io'
        }
        {
          name: 'WEBSITES_PORT'
          value: '8080'
        }
        {
          name: 'AVENIR_NM_ISSUE_REPORT_URL'
          value: issueReportUrl
        }
        {
          name: 'AVENIR_NM_OAUTH2_CLIENT_ID'
          value: authClientId
        }
        {
          name: 'AVENIR_NM_OAUTH2_CLIENT_SECRET'
          value: authClientSecret
        }
        {
          name: 'ADR_URL'
          value: adrUrl
        }
        {
          name: 'OAUTH2_CLIENT_AUDIENCE'
          value: authClientAudience
        }
        {
          name: 'OAUTH2_CLIENT_ADR_SERVER_URL'
          value: authClientAdrServerUrl
        }
        {
          name: 'OAUTH2_CLIENT_URL'
          value: authClientUrl
        }
      ]
      linuxFxVersion: 'DOCKER|${imageRef(images.hint)}'
      appCommandLine: '--azure'
      azureStorageAccounts: {
        uploadsMount: {
          type: 'AzureFiles'
          accountName: storageAccountName
          accessKey: storageAccount.listKeys().keys[0].value
          mountPath: '/uploads'
          shareName: 'uploads-share'
        }
        resultsMount: {
          type: 'AzureFiles'
          accountName: storageAccountName
          accessKey: storageAccount.listKeys().keys[0].value
          mountPath: '/results'
          shareName: 'results-share'
        }
        configMount: {
          type: 'AzureFiles'
          accountName: storageAccountName
          accessKey: storageAccount.listKeys().keys[0].value
          mountPath: '/etc/hint'
          shareName: 'config-share'
        }
      }
    }
  }
}

resource diagnosticLogsWA 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: hintWebApp.name
  scope: hintWebApp
  properties: {
    workspaceId: logAnalyticsWorkspace.id
    logs: [
      { categoryGroup: 'allLogs', enabled: true }
    ]
    metrics: [
      { category: 'AllMetrics', enabled: true }
    ]
  }
}
