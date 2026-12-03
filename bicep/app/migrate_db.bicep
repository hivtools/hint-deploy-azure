// Runs flyway migrations against the hint database. A manual job: the CLI
// starts it and waits for it to finish, see scripts/common/jobs.py

@description('The prefix to use for all resource names')
param prefix string

@description('The location where the resources will be created.')
param location string = resourceGroup().location

@description('Name of existing container apps environment')
param containerAppsEnvironmentName string

resource containerAppsEnvironment 'Microsoft.App/managedEnvironments@2024-03-01' existing = {
  name: containerAppsEnvironmentName
}

@description('DB migrate image, pinned to a digest')
param dbMigrateImage string

@description('Tags recording where the image came from')
param imageTags object

@description('Name of the DB migrate job')
param dbMigrateJobName string = '${prefix}-db-migrate-job'

@description('PostgreSQL server name')
param postgresServerName string

@description('PostgreSQL database name')
param databaseName string

@secure()
@description('Password for the hint database user')
param dbPassword string

var databaseHostname = '${postgresServerName}.postgres.database.azure.com'

resource hintDbMigration 'Microsoft.App/jobs@2025-02-02-preview' = {
  name: dbMigrateJobName
  location: location
  tags: imageTags
  properties: {
    environmentId: containerAppsEnvironment.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Manual'
      manualTriggerConfig: {
        parallelism: 1
        replicaCompletionCount: 1
      }
      replicaTimeout: 1800
      replicaRetryLimit: 0
      secrets: [
        {
          name: 'db-password'
          value: dbPassword
        }
      ]
    }
    template: {
      containers: [
        {
          name: 'hint-db-migrate'
          image: dbMigrateImage
          // The image's entrypoint is `flyway migrate`. Its flyway.conf sets
          // the user, these override its URL and password
          env: [
            {
              name: 'FLYWAY_URL'
              value: 'jdbc:postgresql://${databaseHostname}/${databaseName}'
            }
            {
              name: 'FLYWAY_PASSWORD'
              secretRef: 'db-password'
            }
          ]
          resources: {
            cpu: json('0.5')
            memory: '1Gi'
          }
        }
      ]
    }
  }
}

output jobName string = hintDbMigration.name
