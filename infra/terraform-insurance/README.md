# Terraform — Long-Term Migration Insurance

This project exists so that the **next** time this pipeline needs to move
— a new subscription, a disaster-recovery copy, a second identical
environment — it's a single `terraform apply` instead of another manual
export-and-clean exercise like the one documented in
[docs/13-subscription-migration.md](../../docs/13-subscription-migration.md).

## Before trusting this for a real deployment

1. Get a live export of your actual running configuration:
   ```bash
   az containerapp show --name <app> --resource-group <rg> -o json > current-app-export.json
   ```
2. Open it and copy the **exact** Kafka and Debezium environment variable
   lists into `kafka_env_overrides` and `debezium_env_overrides` in your
   `terraform.tfvars`. The defaults referenced in this project are
   placeholders — they will not match your own tuned KRaft/Connect
   settings (cluster ID, listener config, quorum voters, etc).
3. Run `az acr import` to copy your `cdc-consumer` image into the new ACR
   before running `terraform apply` for the container app — it references
   an image tag that must already exist.

## Usage

```bash
cp terraform.tfvars.example terraform.tfvars
# edit terraform.tfvars with real values

terraform init
terraform plan -out=plan.tfplan
terraform apply plan.tfplan
```

If you want to create just the registry first (so you can import the image
before the rest of the plan runs):

```bash
terraform apply -target=azurerm_container_registry.cdc
az acr import --name <acr-name> --source <old>.azurecr.io/cdc-consumer:<tag> --image cdc-consumer:<tag>
terraform plan -out=plan.tfplan
terraform apply plan.tfplan
```

## What this does NOT do

- Does not migrate PostgreSQL itself — see
  [docs/05-postgresql-setup.md](../../docs/05-postgresql-setup.md) for
  setting up a fresh source, or handle DB migration separately
- Does not migrate Kafka's NFS data — Kafka is a buffer, not a source of
  truth. A fresh Debezium snapshot on a fresh replication slot is the
  expected, safe way to start clean in a new environment
- Does not recreate a Service Principal — if staying within the same
  Entra tenant, reuse the existing one; only new role assignments (scoped
  to the new resource IDs) are needed
- Does not register the Debezium connector — do that as a REST API call
  after `terraform apply` completes (see
  [docs/08-debezium-connector.md](../../docs/08-debezium-connector.md))
- Does not upload `prometheus.yml` — a one-time file upload to the new
  NFS share after deployment (see
  [docs/09-monitoring.md](../../docs/09-monitoring.md))

## If Terraform hits something the provider doesn't support yet

This happened once already in this project — see the
`termination_grace_period_seconds` note inside `container_apps.tf`, and
the full incident writeup in
[docs/12-troubleshooting-journal.md](../../docs/12-troubleshooting-journal.md).
The pattern: leave that one field out of Terraform, set it once via a
direct Azure REST API call after `terraform apply`, and keep everything
else in Terraform. You don't need an all-or-nothing commitment.

## Keeping this safe for the future

- Store `terraform.tfstate` outside any subscription that could itself
  expire — see the commented `backend "azurerm"` block in `providers.tf`
- Keep this whole folder in git, with `terraform.tfvars` excluded (see
  the repo's root `.gitignore`)
- If your subscription is a trial/sponsorship, consider converting it to
  Pay-As-You-Go — that ends the recurring forced-migration cycle entirely
