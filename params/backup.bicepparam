using '../bicep/backup.bicep'

var deploy_environment = readEnvironmentVariable('HINT_ENV', 'staging') 
var config = loadJsonContent('../config/environments.json')[deploy_environment]
param prefix = config.prefix

param redisName = '${prefix}-hintr-queue'
param hintResourceGroup = 'nmHint-RG'
param storageAccountName = config.storageAccountName
param postgresServerName = 'nm-hint-db'
