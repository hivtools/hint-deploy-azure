using '../bicep/containers.bicep'

var deploy_environment = readEnvironmentVariable('HINT_ENV', 'staging')
var config = loadJsonContent('../config/environments.json')[deploy_environment]

param dbPassword = readEnvironmentVariable(config.env.dbPassword)
param issueReportUrl = readEnvironmentVariable(config.env.issueReportUrl)
param freshdeskUrl = readEnvironmentVariable(config.env.freshdeskUrl)
param freshdeskApiKey = readEnvironmentVariable(config.env.freshdeskApiKey)
param authClientId = readEnvironmentVariable(config.env.authClientId)
param authClientSecret = readEnvironmentVariable(config.env.authClientSecret)
param sessionEncryptionKeys = readEnvironmentVariable(config.env.sessionEncryptionKeys)

param otelEndpoint = readEnvironmentVariable(config.env.otelEndpoint)
param otelHeaders = readEnvironmentVariable(config.env.otelHeaders)
param deployEnvironment = deploy_environment

param prefix = config.prefix
param vnetName = '${prefix}-hint-nw'
param hintResourceGroup = config.resourceGroup

param storageAccountName = config.storageAccountName
param logAnalyticsWorkspaceName = 'naomiLogs'
param logsResourceGroup = 'nmHint-logs-RG'
param containerAppsEnvironmentName = '${prefix}-hint-env'
param hintAppServicePlanName = '${prefix}-hint-SP'

param databaseName = 'hint'
param postgresServerName = '${prefix}-hint-db'
param redisName = '${prefix}-hintr-queue'
param redisDbName = 'default'
param redisPrivateDnsZoneName = 'privatelink.${config.location}.redis.azure.net'

param faBlobStorageAccountName = config.faBlobStorageAccountName
param faStorageContainerName = 'active-jobs'
param activeJobsFunctionAppName = '${prefix}-active-jobs'

// Digests pinned by `./main.py update-images`
param images = loadJsonContent('../config/images.lock.json')[deploy_environment]

param hintWebAppName = '${prefix}-naomi'
param applicationUrl = config.applicationUrl
param adrUrl = config.adrUrl
param authClientAudience = config.authClientAudience
param authClientAdrServerUrl = config.authClientAdrServerUrl
param authClientUrl = config.authClientUrl
param hintrName = '${prefix}-hintr'
param hintrCpu = config.hintrCpu
param hintrMemory = config.hintrMemory

