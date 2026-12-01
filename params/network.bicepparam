using '../bicep/network.bicep'

var deploy_environment = readEnvironmentVariable('HINT_ENV', 'staging')
var config = loadJsonContent('../config/environments.json')[deploy_environment]
param prefix = config.prefix

param location = config.location
param vnetName = '${prefix}-hint-nw'
