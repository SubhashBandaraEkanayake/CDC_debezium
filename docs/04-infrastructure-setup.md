# 04 — Infrastructure Setup

Every command needed to build the Azure infrastructure from an empty
subscription. Run these in order — each step depends on the one before it.

---

## 1. Resource group

```bash
az group create --name debezium-rg --location southeastasia
```

---

## 2. Container registry (ACR)

This is where the custom `cdc-consumer` Docker image lives.

```bash
az acr create --name newcdcdebeziumacr \
  --resource-group debezium-rg \
  --sku Basic \
  --admin-enabled true
```

`--admin-enabled true` turns on username/password login for the registry —
simpler than setting up managed identity auth for a small project like this.

---

## 3. Storage account with an NFS file share

Kafka needs persistent storage that survives container restarts. Azure
Files with the NFS protocol, on a Premium tier, is what we used.

```bash
az storage account create --name cdcstoragenfs2 \
  --resource-group debezium-rg \
  --location southeastasia \
  --sku Premium_LRS \
  --kind FileStorage \
  --enable-large-file-share \
  --https-only false
```

> `--https-only false` is required — NFS shares do not work over HTTPS-only
> storage accounts.

```bash
az storage share-rm create --storage-account cdcstoragenfs2 \
  --resource-group debezium-rg \
  --name kafka-data \
  --enabled-protocol NFS \
  --quota 100
```

---

## 4. Virtual network for the Container Apps Environment

Container Apps Environments can run inside your own VNet, which is required
if you want private networking later (and we did, eventually).

```bash
az network vnet create --name cdc-vnet \
  --resource-group debezium-rg \
  --address-prefix 10.0.0.0/16 \
  --subnet-name aca-subnet \
  --subnet-prefix 10.0.0.0/23
```

The subnet needs to be **delegated** to Container Apps — this tells Azure
"only Container Apps resources are allowed to use this subnet":

```bash
az network vnet subnet update \
  --name aca-subnet \
  --vnet-name cdc-vnet \
  --resource-group debezium-rg \
  --delegations Microsoft.App/environments
```

---

## 5. Container Apps Environment

```bash
az containerapp env create --name cdc-env-new \
  --resource-group debezium-rg \
  --location southeastasia \
  --infrastructure-subnet-resource-id <aca-subnet-resource-id>
```

Register the NFS share so containers can mount it:

```bash
STORAGE_KEY=$(az storage account keys list \
  --account-name cdcstoragenfs2 \
  --resource-group debezium-rg \
  --query '[0].value' -o tsv)

az containerapp env storage set --name cdc-env-new \
  --resource-group debezium-rg \
  --storage-name kafka-nfs \
  --azure-file-account-name cdcstoragenfs2 \
  --azure-file-account-key $STORAGE_KEY \
  --azure-file-share-name kafka-data \
  --access-mode ReadWrite
```

---

## 6. Service Principal (identity for talking to Fabric)

The consumer app needs an identity that Microsoft Fabric will trust, so it
can write into the Lakehouse.

```bash
az ad app create --display-name cdc-fabric-sp
az ad sp create --id <app-id-from-above>
az ad app credential reset --id <app-id> --display-name cdc-secret
```

Then, in the **Fabric portal**: open your workspace → Manage access → add
this Service Principal as a **Contributor**.

---

## 7. Log Analytics workspace (for container logs)

```bash
az monitor log-analytics workspace create \
  --resource-group debezium-rg \
  --workspace-name cdc-logs \
  --location southeastasia
```

---

## What you should have after this page

```
Resource Group:          debezium-rg
Container Registry:      newcdcdebeziumacr
Storage Account:         cdcstoragenfs2 (with kafka-data NFS share)
VNet + delegated subnet: cdc-vnet / aca-subnet
Container Apps Env:      cdc-env-new (NFS registered as kafka-nfs)
Service Principal:       granted Contributor on the Fabric workspace
Log Analytics workspace: cdc-logs
```

Next: [05 — PostgreSQL Setup](05-postgresql-setup.md)
