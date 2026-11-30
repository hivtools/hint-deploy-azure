using '../bicep/containers.bicep'

param dbPassword = readEnvironmentVariable('AVENIR_NM_DB_PASSWORD')
param issueReportUrl = readEnvironmentVariable('AVENIR_NM_ISSUE_REPORT_URL')
param authClientId = readEnvironmentVariable('AVENIR_NM_OAUTH2_CLIENT_ID')
param authClientSecret = readEnvironmentVariable('AVENIR_NM_OAUTH2_CLIENT_SECRET')

var deploy_environment = readEnvironmentVariable('HINT_ENV', 'staging')
var env = loadJsonContent('../config/environments.json')[deploy_environment]

param prefix = env.prefix
param vnetName = '${prefix}-hint-nw'
param hintResourceGroup = env.resourceGroup

param storageAccountName = env.storageAccountName
param logAnalyticsWorkspaceName = 'naomiLogs'
param logsResourceGroup = 'nmHint-logs-RG'
param containerAppsEnvironmentName = '${prefix}-hint-env'
param hintAppServicePlanName = '${prefix}-hint-SP'

param databaseName = 'hint'
param postgresServerName = '${prefix}-hint-db'
param redisName = '${prefix}-hintr-queue'
param redisDbName = 'default'
param redisPrivateDnsZoneName = 'privatelink.${env.location}.redis.azure.net'

param faBlobStorageAccountName = env.faBlobStorageAccountName
param faStorageContainerName = 'active-jobs'
param activeJobsFunctionAppName = '${prefix}-active-jobs'

param hintImage = 'ghcr.io/hivtools/hint:${env.hintImageTag}'
param dbMigrateImage = 'ghcr.io/hivtools/hint-db-migrate:${env.hintImageTag}'
param hintrImage = 'ghcr.io/hivtools/hintr:${env.hintrImageTag}'
param hintrWorkerImage = 'ghcr.io/hivtools/hintr-worker:${env.hintrImageTag}'

param hintWebAppName = '${prefix}-naomi'
param applicationUrl = env.applicationUrl
param adrUrl = env.adrUrl
param authClientAudience = env.authClientAudience
param authClientAdrServerUrl = env.authClientAdrServerUrl
param hintrName = '${prefix}-hintr'
param hintrCpu = env.hintrCpu
param hintrMemory = env.hintrMemory

