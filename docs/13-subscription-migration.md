# 13 — Subscription Migration

Partway through this project, the Azure subscription hosting everything was
scheduled to close in **five days** (it was a sponsorship/trial
subscription). Everything — the resource group, the Container App, the
storage, the networking — needed to move to a new subscription before that
deadline, with the pipeline continuing to work afterward.

This page documents the decision-making and the actual execution.

---

## Step 1 — Ask the right questions before touching anything

Before planning any migration, three facts needed confirming, because each
one would completely change the right approach:

1. **Is the new subscription in the same Microsoft Entra tenant?**
   If yes, the Service Principal used for Fabric access stays valid as-is —
   Entra identities are tenant-scoped, not subscription-scoped. Only new
   *role assignments* (scoped to the new resource IDs) are needed, not a
   whole new identity.

2. **Where does the source PostgreSQL database actually live?**
   If it's already safe in the new subscription (as it was here), that
   removes the highest-risk part of any migration — the data itself —
   from the equation entirely.

3. **Is the VPN Gateway / private networking setup actually load-bearing,
   or leftover from earlier testing?**
   This turned out to matter a lot — see below.

---

## Step 2 — Decide: native "move," Terraform rebuild, or ARM export/redeploy?

### Why a native Azure "move" was ruled out

Azure has a built-in feature to move resources between subscriptions
without recreating them. It sounds like the obvious answer — but Azure's
own documentation is explicit that **Container App and Container App
Environment resources do not support this operation**. Since those two
resources are the entire core of this pipeline, a resource-group-wide
native move was never viable here, regardless of which tool orchestrated
it.

### Why Terraform, tried first, wasn't the fastest path under the deadline

A Terraform rebuild was attempted (see
[infra/terraform-insurance/](../infra/terraform-insurance/) for the
resulting files) and hit several real, fixable-but-time-consuming issues
along the way — a leftover resource group needing `terraform import`, and
a Container Apps setting (`termination_grace_period_seconds`) that the
installed provider version didn't support yet. None of these were
unsolvable, but each cost real time, which was in short supply against a
5-day deadline.

### What actually worked — ARM export, cleaned, then redeployed

The reliable path that got the migration done in time:

1. **Export** the entire existing resource group as an ARM template —
   this captures the exact, currently-working configuration as ground
   truth, removing any guesswork about settings
2. **Clean** the export — real exports are messy; this one had **2,087**
   resources when only **9** were actually load-bearing (the rest were
   auto-generated Log Analytics sub-resources, ACR default scope maps, and
   genuinely orphaned leftovers from earlier iterations)
3. **Deploy** the cleaned template into the new subscription via Azure's
   "Deploy a custom template" feature

```bash
az containerapp show \
  --name cdc-app-final --resource-group debezium-rg \
  -o json > current-app-export.json

az group export \
  --name debezium-rg --resource-group debezium-rg \
  --include-comments \
  -o json > debezium-rg-full-export.json
```

> Both files were produced from PowerShell, which by default writes
> **UTF-16** encoded output when redirected with `>`. Reading them back
> with Python required `encoding='utf-16'` explicitly, or the file would
> fail to parse as JSON at all.

---

## Step 3 — Cleaning the export down to what actually matters

The raw export was inspected resource-by-resource, and this table shows
what got kept versus dropped:

| Resource type | Count in raw export | Kept? | Why |
|---|---|---|---|
| Virtual Network | 2 | 1 | The second (`cdc-vnet` without `-new`) was an orphaned earlier attempt |
| Container Registry | 2 | 1 (recreated, image copied in) | The old one stayed behind; a fresh one was created and the image imported across |
| Private Endpoint | 1 | 0 | Pointed at an already-deleted storage account — genuinely dead |
| Public IP (for a VPN Gateway) | 1 | 0 | Confirmed via `az network vnet-gateway list` returning empty — only the IP had ever been reserved, no gateway was ever actually built |
| ACR scope maps | 10 | 0 | Auto-generated defaults every new registry creates on its own — not meaningful to carry over |
| Log Analytics sub-resources | ~2,000+ | 0 | Auto-generated tables/data sources, recreated automatically by a fresh workspace |
| Container App | 1 | 1 | The core resource — every container, env var, and volume mount preserved exactly |
| Storage Account + NFS Share | 1 | 1 | Rebuilt fresh in the new subscription |

This step matters more than it might seem — deploying all 2,087 resources
verbatim would have recreated the orphaned VNet, the dead private endpoint,
and the unused public IP right alongside everything that actually mattered,
carrying the mess forward into the new subscription instead of leaving it
behind.

---

## Step 4 — Fixing real problems in the cleaned template

Two genuine ARM template bugs surfaced while building the clean version —
both are documented in full in the
[troubleshooting journal](12-troubleshooting-journal.md):

- A `dependsOn` entry pointed at a subnet defined *inline* inside the VNet
  resource, which ARM rejects — fixed by depending on the parent VNet
  resource instead
- The Container App's ACR password was initially hardcoded as a required
  input parameter, which is actually impossible to supply correctly since
  the registry doesn't exist yet at the time you'd need its password —
  fixed using `listCredentials(...)` inside the template itself, so Azure
  fetches the password dynamically during deployment instead of asking the
  user for something that can't exist yet

---

## Step 5 — Deploying, and the image chicken-and-egg problem

The first deployment attempt failed with the Container App stuck in a
`Failed` provisioning state. The actual cause: the container app tried to
start immediately, including pulling the `cdc-consumer` image — but the
new, empty registry didn't have that image yet.

**Fix — correct the order of operations:**

```bash
# 1. Deploy the template (creates an empty registry among other things)
# 2. THEN copy the image into that now-existing registry
az acr import \
  --name <new-registry> \
  --source <old-registry>.azurecr.io/cdc-consumer:1.0.10 \
  --image cdc-consumer:1.0.10

# 3. Redeploy the SAME template again — Azure skips anything that
#    already matches, and only retries the Container App, which now
#    succeeds because the image it needs actually exists
```

ARM deployments are **idempotent** — redeploying the same template after
fixing one piece doesn't recreate everything from scratch, it just
reconciles whatever's still missing or different.

---

## Step 6 — Post-migration checklist

A migrated Container App doesn't automatically bring its *operational
state* with it — only its configuration. These needed doing manually,
once, after the infrastructure was in place:

- [ ] Re-upload `prometheus.yml` to the new NFS share (config files aren't
      part of the container app resource itself)
- [ ] Re-register the Debezium connector against the (now local, since
      Postgres was already safe) PostgreSQL host
- [ ] Confirm the PostgreSQL replication slot was clean (check
      `pg_replication_slots` before registering, drop any stale slot first)
- [ ] Verify all 6 containers healthy, one at a time, via logs
- [ ] Run an actual end-to-end test: insert one row in Postgres, confirm
      it appears in the Fabric Lakehouse within about a minute

Full verification steps: see the "Full Pipeline Health Check" pattern used
after this migration, which is good practice after *any* redeploy, not
just a migration.

---

## What would be done differently next time

- Keep the Terraform project (see
  [infra/terraform-insurance/](../infra/terraform-insurance/)) as a
  standing, tested asset **before** the next deadline arrives — not built
  for the first time under time pressure. This repo keeps that Terraform
  version specifically so the next migration can be a single
  `terraform apply` instead of another export-and-clean exercise.
- Store Terraform state somewhere that itself cannot expire — never inside
  a subscription that might also be a trial/sponsorship subject to closure.
- Where a subscription is a sponsorship or trial by nature, consider
  converting it to a standard Pay-As-You-Go subscription early, which
  removes the recurring "everything must move again" risk entirely.

Next: [14 — Multi-Source Connectors](14-multi-source-connectors.md)
