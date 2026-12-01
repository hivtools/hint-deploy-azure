using '../bicep/app_environment.bicep'

var deploy_environment = readEnvironmentVariable('HINT_ENV', 'staging')
var config = loadJsonContent('../config/environments.json')[deploy_environment]
param prefix = config.prefix
param vnetName = '${prefix}-hint-nw'

param fileShares = ['uploads', 'results', 'config']

param storageAccountName = config.storageAccountName
param logAnalyticsWorkspaceName = 'naomiLogs'
param logsResourceGroup = 'nmHint-logs-RG'
param containerAppsEnvironmentName = '${prefix}-hint-env'
param hintAppServicePlanName = '${prefix}-hint-SP'
param hintAppServicePlanSku = config.hintAppServicePlanSku
