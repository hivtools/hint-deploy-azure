using '../bicep/resource_groups.bicep'

var deploy_environment = readEnvironmentVariable('HINT_ENV', 'staging')
var config = loadJsonContent('../config/environments.json')[deploy_environment]

param location = config.location

// A null resource group in environments.json means that stack isn't deployed
// for this environment, so don't create a group for it
param resourceGroupNames = map(
  filter(
    [config.resourceGroup, config.observabilityResourceGroup, config.backupResourceGroup],
    name => name != null
  ),
  name => name!
)
