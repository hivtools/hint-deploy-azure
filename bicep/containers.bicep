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
// OPENTELEMETRY
// ------------------

@description('OTLP/HTTP endpoint that hint and hintr send their telemetry to, e.g. https://otlp-gateway-prod-<region>.grafana.net/otlp. Empty turns OpenTelemetry off for both')
param otelEndpoint string = ''

@secure()
@description('Headers for the OTLP endpoint, comma separated key=value, e.g. Authorization=Basic <base64>. Written plainly, with spaces')
param otelHeaders string = ''

@description('Name of this environment, e.g. staging, for the telemetry')
param deployEnvironment string

var otelEnabled = !empty(otelEndpoint)

// A collector without auth needs no headers. Container Apps refuses a secret
// with an empty value, so hintr only gets the secret when there are headers
var otelHintrHeaders = otelEnabled && !empty(otelHeaders)

// hint's exporter (Python) reads OTEL_EXPORTER_OTLP_HEADERS as the spec says:
// percent-encoded, so a space must be %20. hintr's (the C++ SDK under
// otelsdk) sends the values as they are, so it gets them plain
var otelHeadersHint = replace(otelHeaders, ' ', '%20')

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
      secrets: otelHintrHeaders ? [
        { name: 'otel-headers', value: otelHeaders }
      ] : []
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
          env: concat([
            {
              name: 'REDIS_URL'
              value: redisInfo.connectionString
            }
            {
              name: 'HINTR_WORKER_CONFIG'
              value: workerConfigString
            }
          ], otelEnabled ? [
            // Traces only: a span for each API request. The image sets
            // OTEL_SERVICE_NAME=hintr. The workers are not traced yet
            { name: 'OTEL_TRACES_EXPORTER', value: 'otlp' }
            { name: 'OTEL_EXPORTER_OTLP_ENDPOINT', value: otelEndpoint }
            { name: 'OTEL_EXPORTER_OTLP_PROTOCOL', value: 'http/protobuf' }
            { name: 'OTEL_RESOURCE_ATTRIBUTES', value: 'deployment.environment=${deployEnvironment}' }
          ] : [], otelHintrHeaders ? [
            { name: 'OTEL_EXPORTER_OTLP_HEADERS', secretRef: 'otel-headers' }
          ] : [])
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
@description('URL for issue reports, for the Kotlin app')
param issueReportUrl string

@secure()
@description('Freshdesk URL for issue reports')
param freshdeskUrl string

@secure()
@description('Freshdesk API key for issue reports')
param freshdeskApiKey string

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

@secure()
@description('Fernet key(s), comma separated, that the Python hint encrypts the Auth0 tokens in its sessions with')
param sessionEncryptionKeys string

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

var hintrUrl = 'http://${hintr.properties.configuration.ingress.fqdn}'

// The settings of the Python hint (hint 4), which reads HINT_* variables, see
// backend/app/core/config.py in hint. In production it does not start unless
// the database, hintr, application, ADR, Auth0 and issue report ones are set.
//
// The web app has these and the Kotlin hint's settings below at the same
// time, and each image ignores the other's. So switching between the two is
// only an image change (`update-images --hint <tag>`), and so is going back.
var pythonHintSettings = [
  { name: 'HINT_ENVIRONMENT', value: 'production' }
  { name: 'HINT_APPLICATION_URL', value: applicationUrl }
  { name: 'HINT_HINTR_URL', value: hintrUrl }
  { name: 'HINT_DB_HOST', value: '${postgresServerName}.postgres.database.azure.com' }
  { name: 'HINT_DB_NAME', value: databaseName }
  { name: 'HINT_DB_USER', value: 'hintuser' }
  { name: 'HINT_DB_PASSWORD', value: dbPassword }
  { name: 'HINT_ADR_URL', value: adrUrl }
  { name: 'HINT_AUTH0_DOMAIN', value: authClientUrl }
  { name: 'HINT_AUTH0_CLIENT_ID', value: authClientId }
  { name: 'HINT_AUTH0_CLIENT_SECRET', value: authClientSecret }
  { name: 'HINT_AUTH0_AUDIENCE', value: authClientAudience }
  { name: 'HINT_SESSION_ENCRYPTION_KEYS', value: sessionEncryptionKeys }
  { name: 'HINT_FRESHDESK_URL', value: freshdeskUrl }
  { name: 'HINT_FRESHDESK_API_KEY', value: freshdeskApiKey }
  // Who may download a model run's debug zip. Empty means nobody
  { name: 'HINT_GITHUB_AUTH_ORG', value: 'hivtools' }
  { name: 'HINT_GITHUB_AUTH_TEAM_SLUG', value: 'naomi-debug' }
  // App Service terminates TLS in front of the container. Without this
  // uvicorn ignores X-Forwarded-Proto, and the redirects it makes say http://
  { name: 'FORWARDED_ALLOW_IPS', value: '*' }
]

// OpenTelemetry for the Python hint, logs and traces. Its entrypoint runs the API under
// opentelemetry-instrument only when OTEL_EXPORTER_OTLP_ENDPOINT is set, so
// with no endpoint none of these are set and OpenTelemetry is off
var otelSettings = !otelEnabled ? [] : [
  { name: 'OTEL_EXPORTER_OTLP_ENDPOINT', value: otelEndpoint }
  { name: 'OTEL_EXPORTER_OTLP_PROTOCOL', value: 'http/protobuf' }
  { name: 'OTEL_EXPORTER_OTLP_HEADERS', value: otelHeadersHint }
  { name: 'OTEL_RESOURCE_ATTRIBUTES', value: 'deployment.environment=${deployEnvironment}' }
]

// The settings of the Kotlin hint (hint 3), read by src/docker/entrypoint_azure
// in hint 3. Remove them, `appCommandLine` and the config mount once
// production runs hint 4 and going back is no longer needed.
var kotlinHintSettings = [
  { name: 'AVENIR_NM_DB_PASSWORD', value: dbPassword }
  { name: 'APPLICATION_URL', value: applicationUrl }
  { name: 'HINTR_URL', value: hintrUrl }
  { name: 'DB_URL', value: 'jdbc:postgresql://${postgresServerName}.postgres.database.azure.com/${databaseName}' }
  { name: 'AVENIR_NM_ISSUE_REPORT_URL', value: issueReportUrl }
  { name: 'AVENIR_NM_OAUTH2_CLIENT_ID', value: authClientId }
  { name: 'AVENIR_NM_OAUTH2_CLIENT_SECRET', value: authClientSecret }
  { name: 'ADR_URL', value: adrUrl }
  { name: 'OAUTH2_CLIENT_AUDIENCE', value: authClientAudience }
  { name: 'OAUTH2_CLIENT_ADR_SERVER_URL', value: authClientAdrServerUrl }
  { name: 'OAUTH2_CLIENT_URL', value: authClientUrl }
]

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
      appSettings: concat(
        [
          { name: 'DOCKER_REGISTRY_SERVER_URL', value: 'https://ghcr.io' }
          { name: 'WEBSITES_PORT', value: '8080' }
        ],
        pythonHintSettings,
        otelSettings,
        kotlinHintSettings
      )
      linuxFxVersion: 'DOCKER|${imageRef(images.hint)}'
      // The Kotlin hint needs it. The Python hint ignores it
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
        // The Kotlin hint writes its config.properties here. The Python hint reads no file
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
