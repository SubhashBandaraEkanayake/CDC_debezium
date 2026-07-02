# ARM Template — Deploy This Pipeline From Scratch

This template was built by exporting a real, working deployment of this
pipeline and cleaning it down to just the resources that actually matter
(9 resources, down from over 2,000 in the raw export — see
[docs/13-subscription-migration.md](../../docs/13-subscription-migration.md)
for the full story of why).

It creates: a Virtual Network, a Premium Storage Account with an NFS
share, a Container Registry, a Log Analytics Workspace, a Container Apps
Environment, and the Container App itself with all 6 containers configured.

## Before you deploy

This template does **not** include:

- The `cdc-consumer` Docker image itself — build and push it first (see
  [docs/07-build-and-deploy.md](../../docs/07-build-and-deploy.md)), or
  import an existing one with `az acr import` right after the Container
  Registry is created
- `prometheus.yml` — upload this to the NFS share after deployment (see
  [docs/09-monitoring.md](../../docs/09-monitoring.md))
- The Debezium connector registration — register this via the REST API
  after the app is running (see
  [docs/08-debezium-connector.md](../../docs/08-debezium-connector.md))
- PostgreSQL setup — must be done separately (see
  [docs/05-postgresql-setup.md](../../docs/05-postgresql-setup.md))

## Deploy via Azure CLI

```bash
az group create --name <your-resource-group> --location southeastasia

az deployment group create \
  --resource-group <your-resource-group> \
  --template-file cdc-deploy-template.json \
  --parameters \
      storageAccountName=<globally-unique-name> \
      acrName=<globally-unique-name> \
      azureTenantId=<your-tenant-id> \
      azureClientId=<your-service-principal-app-id> \
      onelakeSpSecret=<fresh-sp-secret> \
      fabricWorkspaceId=<your-fabric-workspace-guid> \
      fabricLakehouseId=<your-fabric-lakehouse-guid>
```

## Deploy via the Azure Portal

1. Search for **"Deploy a custom template"**
2. Click **"Build your own template in the editor"**
3. Click **"Load file"** and select `cdc-deploy-template.json`
4. Click **Save**, fill in the parameter fields, click **Review + create**

## Deployment order matters

Because the Container App tries to pull the `cdc-consumer` image
immediately, the very first deployment attempt will fail if that image
doesn't exist in the registry yet. This is expected — the fix is:

```bash
# 1. Deploy once (creates the empty registry, among everything else)
# 2. Import your image into the now-existing registry:
az acr import \
  --name <your-acr-name> \
  --source <source-registry>.azurecr.io/cdc-consumer:<tag> \
  --image cdc-consumer:<tag>
# 3. Deploy the SAME template again — ARM deployments are idempotent,
#    so this only retries the Container App, which now succeeds
```

See [docs/13-subscription-migration.md](../../docs/13-subscription-migration.md)
for the full context this template came from, and
[docs/12-troubleshooting-journal.md](../../docs/12-troubleshooting-journal.md)
for the two real ARM template bugs that were hit and fixed while building
this.

## Never commit real values

Replace every placeholder (`azureTenantId`, `azureClientId`,
`onelakeSpSecret`, the Fabric GUIDs) with your own values at deploy time —
never hardcode them into this file or commit them to git.
