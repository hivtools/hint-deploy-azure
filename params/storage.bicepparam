using '../bicep/storage.bicep'

var deploy_environment = readEnvironmentVariable('HINT_ENV', 'staging')
var config = loadJsonContent('../config/environments.json')[deploy_environment]
param prefix = config.prefix

param location = config.location
param vnetName = '${prefix}-hint-nw'

param storageAccountName = config.storageAccountName
param fileShareAccessTier = config.fileShareAccessTier

param adminDbPassword = readEnvironmentVariable(config.env.dbPassword)
param databaseName = 'hint'

param fileShares = {
  uploads: {
    name: 'uploads'
    size: 100
  }
  results: {
    name: 'results'
    size: 500
  }
  config: {
    name: 'config'
    size: 100
  }
}

param redisName = '${prefix}-hintr-queue'
param redisDbName = 'default'
param redisPrivateDnsZoneName = 'privatelink.${config.location}.redis.azure.net'

param faBlobStorageAccountName = config.faBlobStorageAccountName
param faStorageContainerName = 'active-jobs'
