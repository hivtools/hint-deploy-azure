# hint-deploy-azure

Deployment configuration for Naomi (hint) on Azure. Infrastructure is defined in [bicep](https://learn.microsoft.com/en-us/azure/azure-resource-manager/bicep/overview?tabs=bicep). A small Python CLI ([main.py](main.py)) deploys it and runs maintenance tasks.

## Prerequisites

- Python 3 (the CLI uses only the standard library)
- [Azure CLI](https://learn.microsoft.com/en-us/cli/azure/install-azure-cli) (`az`), with bicep (`az bicep install`)
- An Avenir access token. Set it as `AVENIR_ACCESS_TOKEN`, or the CLI will ask for it. The CLI uses it to fetch secrets, such as the DB password, from the Avenir auth server.

## Environments & Configuration

Environments are defined in [config/environments.json](config/environments.json):

| Environment  | Prefix | Resource group | URL                                 |
| ------------ | ------ | -------------- | ----------------------------------- |
| `production` | `nm`   | `nmHint-RG`    | https://naomi.unaids.org            |
| `staging`    | `nms`  | `nmsHint-RG`   | https://nms-naomi.azurewebsites.net |

Each environment sets its region, its storage account names, its compute sizes, the docker image tags to deploy and its ADR/auth settings:

- `subscriptionId`: the Azure subscription the environment lives in
- `images`: the docker image tag each component follows, usually `main` (see [Images](#images)):
    - `hint`: `ghcr.io/hivtools/hint`
    - `hintr`: `ghcr.io/hivtools/hintr` **and** `ghcr.io/hivtools/hintr-worker`, which must always match
    - `hintDb`: `ghcr.io/hivtools/hint-db-migrate`, built from [hint-db](https://github.com/hivtools/hint-db)
- `adrUrl`, `authClientAudience`, `authClientAdrServerUrl`: the ADR instance the web app talks to
- `authClientUrl`: the OAuth2 (Auth0) domain used for login
- `env`: secrets fetched from the Avenir auth server before a deploy. Each entry (`dbPassword`, `issueReportUrl`, `freshdeskUrl`, `freshdeskApiKey`, `authClientId`, `authClientSecret`, `sessionEncryptionKeys`, `otelEndpoint`, `otelHeaders`) names the key to fetch for that secret. The CLI sets each fetched key as an environment variable of the same name, and the bicepparam files read the name to use from this config

Worker sizes and the countries routed to each queue are set in [config/workers.json](config/workers.json).

## Usage

Run with no arguments to be walked through the options interactively:

```
./main.py
```

Or pass the options directly:

```
./main.py --env <production|staging> <command> ...
```

`--help` lists the commands and options, and works on each command too:

```
./main.py --help
./main.py --env staging deploy --help
```

### Deploying stacks

```
./main.py --env staging deploy <target> [--debug]
```

| Target            | What it deploys                                                                             |
| ----------------- | ------------------------------------------------------------------------------------------- |
| `all`             | resource groups, network, storage, app_environment, containers, backup (if the env has it)  |
| `infrastructure`  | resource groups, network, storage, app_environment: the parts that rarely change            |
| `resource_groups` | the resource groups (a subscription-scoped deployment)                                      |
| `network`         | the vnet and subnets                                                                        |
| `storage`         | Postgres, Redis, file shares, blob storage                                                  |
| `app_environment` | the Container Apps environment and the App Service plan                                     |
| `containers`      | the hint web app, hintr, the worker jobs, the active-jobs function app and the DB migration |
| `backup`          | backup vaults (production only)                                                             |
| `observability`   | log analytics (production only)                                                             |

Every stack except resource groups is deployed as an Azure deployment stack with `denyDelete`, so resources can't be deleted by hand while the stack manages them. `--debug` passes `--verbose --debug` through to `az`.

### DB migrations

The hint database schema is migrated by `ghcr.io/hivtools/hint-db-migrate` (flyway, built from [hint-db](https://github.com/hivtools/hint-db)), which runs as the manual Container Apps job `<prefix>-db-migrate-job`. You shouldn't need to start it yourself, the CLI runs it and waits for it:

* `update-images` runs it whenever hint or hint-db-migrate changes, before hint is updated. If it fails, `update-images` stops there, so hint is never updated onto a schema that failed to migrate.
* `deploy containers` runs it before the stack when hint or hint-db-migrate changes and the job already exists, otherwise after the stack, which matters for a new environment, where the stack has only just created the job.

Flyway only applies migrations that haven't run yet, so running it when there's nothing new is harmless. If a migration fails the command fails and prints the job's logs.

To look at past runs:

```
az containerapp job execution list -g nmsHint-RG -n nms-db-migrate-job -o table
az containerapp job logs show -g nmsHint-RG -n nms-db-migrate-job --container hint-db-migrate --format text
```

### Images

Containers always run an image **digest**, never a tag, so what runs only changes when someone deploys it. A tag like `main` moves with every build, and a container that runs a tag picks up whatever it points at the next time it starts. hintr scales to zero and every worker job starts a new container, so with tags they could change, and drift apart, at any time.

Each environment's tags are set in `images` in [config/environments.json](config/environments.json). The digest each tag resolved to when it was last deployed is pinned in `config/images.lock.json`, along with the git commit the image was built from when it's known. The lock file is written by the CLI and committed, so its git history is the deploy history. Bicep reads its digests from the lock file. `update-images` is the quick way to change images, it skips bicep. `deploy containers` can change them too, and asks first (see below).

The CLI also tags each Azure resource with `image-tag`, `image-digest` and `image-revision` (the commit), so you can see in the portal where a running image came from.

#### Seeing what's running

```
./main.py --env staging status
```

For each image this shows the configured tag, the pinned digest and commit, what's actually running, and whether a newer build of the tag is available.

#### Deploying the latest build of each tag

```
./main.py --env staging update-images
```

This resolves each configured tag to its current digest, shows what will change and asks before going on. It then rolls the changes out directly with `az`, which is much quicker than the bicep stack, in this order:

1. The DB migration job, whenever hint or hint-db-migrate changes. If it fails, nothing else changes.
2. hintr and every worker job.
3. The hint web app. It then waits until hint reports, at `/meta/version`, that it's running the commit just deployed, so you know the new version is serving and not the old container. A hint built before it had that endpoint can't report its version, so then it only waits for hint to respond, and says it can't confirm the new version.

It then writes the lock file and offers to commit and push it. If you'd rather do that yourself, say no and it prints the git commands. Anything that hasn't changed is left alone, so it's safe to re-run, e.g. after a failure part way through.

hintr and hintr-worker are built one after the other. If the tag has moved for hintr but the worker build hasn't finished yet, `update-images` refuses to deploy the mismatched pair. Try again once the hintr build has finished.

#### Deploying one component, or a branch

Give a component flag to update only that component:

```
./main.py --env staging update-images --hintr                 # hintr and workers, latest build of the configured tag
./main.py --env staging update-images --hint my-branch        # pin hint to a branch
./main.py --env staging update-images --hint-db my-branch     # pin hint-db-migrate to a branch
./main.py --env staging update-images --hint main             # back to main
```

Giving a tag also changes the component's tag in `environments.json`, so it stays pinned to the branch: a later `update-images` gets the newest build of the branch, until you set it back. Both files are part of the commit it offers to make.

The old hint keeps running while the DB migration runs. This is fine for migrations that only add to the schema, which has been true of all of them so far. If a migration changes something the running hint uses, add `--stop-hint` to stop the web app until the new hint is in place.

#### Rolling back

Revert the lock file to the deploy you want to go back to and roll it out:

```
git revert <deploy commit>        # or: git checkout <commit> -- config/images.lock.json
./main.py --env staging update-images --from-lock
```

`--from-lock` doesn't resolve any tags, it deploys exactly what the lock file says. You can also pin a component to a digest from `status` or the lock history, e.g. `--hintr sha256:1dbd4b9a...`.

#### Bicep and config changes

For changes to `params/`, `bicep/` or the rest of `config/`, redeploy the affected stack, usually `containers`:

```
./main.py --env production deploy containers
```

Before the stack runs, the CLI compares the configured tags with the lock file. Components whose tag changed (or that aren't pinned yet) are resolved again, the rest keep their locked digest. If that changes any image compared with the lock or what's running, it shows the changes and asks whether to deploy them, or cancel (`--yes` skips the question). It then runs the DB migration before the stack if hint or hint-db-migrate is changing, writes the lock, deploys the stack, waits for hint to serve its new commit if hint changed, and offers to commit the lock like `update-images` does.

#### A new environment

`deploy all` pins the configured tags in the lock file as part of the containers stack, so a new environment needs nothing else first.

## hint 3 (Kotlin) and hint 4 (Python)

hint 4 is a rewrite of the hint server in Python. Its image is still `ghcr.io/hivtools/hint`, but it reads different settings: `HINT_*` variables (see `backend/app/core/config.py` in [hint](https://github.com/hivtools/hint)) where the Kotlin image read `DB_URL`, `APPLICATION_URL`, `AVENIR_NM_*` and so on.

Until production runs hint 4 and we no longer need to go back, the web app has both sets of settings (`pythonHintSettings` and `kotlinHintSettings` in [bicep/containers.bicep](bicep/containers.bicep)). Each image ignores the other's settings, so either image starts. That means switching is only an image change, and so is going back:

1. Run `deploy containers`. The image doesn't change (it comes from the lock), but the web app gets the `HINT_*` settings. The Kotlin hint keeps running.
2. Run `update-images --hint <tag>` with a tag of a hint 4 image, e.g. `hint-py` before the release is merged, or `main` after it. The DB migration runs first, as it always does.
3. To go back, `git revert` the deploy commit and run `update-images --from-lock`.

hint 4 needs one secret that hint 3 didn't: `HINT_SESSION_ENCRYPTION_KEYS`, the key it encrypts the Auth0 tokens in its sessions (in Postgres) with. It is fetched from the Avenir auth server as `AVENIR_NM_SESSION_ENCRYPTION_KEYS` (production) and `AVENIR_NM_SESSION_ENCRYPTION_KEYS_STAGING` (staging). Make one per environment with:

```
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Keep it the same from one deploy to the next: a new key logs everyone out. To change it without logging people out, give two, comma separated, the new one first, and take the old one away later.

hint 4 in production mode won't start without its required settings. If it doesn't come up, `az webapp log tail` shows the list of the missing ones.

Once production runs hint 4, remove `kotlinHintSettings` (and with it the `issueReportUrl` secret, which only hint 3 uses), `appCommandLine: '--azure'` and the `configMount` (`/etc/hint`) from the web app.

## OpenTelemetry

hint sends its logs and traces, and hintr its traces (a span for each API request), to an OTLP/HTTP endpoint, at present Grafana Cloud. Both read it from two secrets on the Avenir auth server:

| Setting        | Key (production and staging) | Value                                                                         |
| -------------- | ---------------------------- | ----------------------------------------------------------------------------- |
| `otelEndpoint` | `AVENIR_NM_OTEL_ENDPOINT`    | e.g. `https://otlp-gateway-prod-<region>.grafana.net/otlp`, without `/v1/...` |
| `otelHeaders`  | `AVENIR_NM_OTEL_HEADERS`     | e.g. `Authorization=Basic <base64 of instanceId:token>`, with a plain space   |

Both environments send to the same place.

For Grafana Cloud the instance ID, endpoint and token are on the stack's OpenTelemetry page. The token needs to write logs and traces. Make the header value with:

```
echo "Authorization=Basic $(echo -n '<instanceId>:<token>' | base64 -w0)"
```

An empty endpoint turns OpenTelemetry off in both. An empty header value sends no headers (for a collector without auth). The telemetry is labelled `deployment.environment=<env>`, so environments can share a destination.

Write the header value plainly: [bicep/containers.bicep](bicep/containers.bicep) gives hint (the Python exporter, which decodes it) a copy with the spaces written `%20`, and hintr (the C++ exporter under otelsdk, which does not) the value as it is.

## Debugging

To get a shell in the running hintr container app:

```
az containerapp exec -g nmHint-RG -n nm-hintr --command R      # production
az containerapp exec -g nmsHint-RG -n nms-hintr --command R    # staging
```

If the container app scales down to 0 you will be disconnected. For a long debugging session, raise its minimum replicas to 1 for a while.

To stream the hint web app logs:

```
az webapp log tail -g nmsHint-RG -n nms-naomi
```
