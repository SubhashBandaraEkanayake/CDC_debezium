# 15 — Cross-Tenant Networking

Adding the second source database (`xbroaker`) turned into a real networking
problem: that database lives in a **different Azure tenant** entirely, and
turned out to have **no public internet access at all**. This page walks
through the investigation and the solution, including the approach that
was tried first and didn't fully work.

---

## First attempt — a NAT Gateway for a fixed outbound IP

The initial assumption was simple: the new database just needs our
pipeline's outbound IP added to its firewall allow-list. But Azure
Container Apps, by default, sends outbound traffic through a **large,
rotating pool of IPs** — not a single predictable one. Whitelisting all of
them (there were roughly 200 in the pool) isn't practical or reliable, since
that pool can change as Azure's infrastructure changes underneath you.

**The fix for *that* specific problem:** attach a NAT Gateway to the
Container Apps subnet, giving every container in the environment one single,
fixed, static outbound IP.

```bash
# One static public IP
az network public-ip create \
  --name cdc-natgw-ip --resource-group <rg> \
  --sku Standard --allocation-method Static --zone 1 2 3

# The NAT Gateway itself
az network nat gateway create \
  --name cdc-natgw --resource-group <rg> \
  --public-ip-addresses cdc-natgw-ip --idle-timeout 10

# Attach it to the Container Apps subnet
az network vnet subnet update \
  --name aca-subnet --vnet-name cdc-vnet --resource-group <rg> \
  --nat-gateway cdc-natgw
```

This is genuinely useful infrastructure — it solves the "our outbound IP
keeps changing" problem for *any* future external service this pipeline
needs to reach. But it turned out to not be enough on its own here.

---

## Why the NAT Gateway alone didn't solve it

After whitelisting the new static IP on the xbroaker database's firewall,
connections still timed out:

```
* ipv4 connect timeout after 4990ms, move on!
* Failed to connect ... after 5003 ms: Timeout was reached
```

Investigating further revealed the real issue: **the xbroaker database had
public network access disabled at the platform level.** No firewall rule,
on any IP address, was ever going to succeed against a database that
doesn't accept public connections at all. The NAT Gateway had solved a
real problem (unpredictable outbound IPs) — just not *this* problem.

**Lesson repeated from the troubleshooting journal:** a connection
*timeout* (versus an immediate refusal) is a meaningful signal. It often
means there's no network path at all, rather than a rule actively blocking
an existing path.

---

## Understanding the actual existing network topology

Once public access was ruled out, the real shape of the network needed
mapping out:

```mermaid
flowchart LR
    subgraph TenantB["xbroaker tenant"]
        XVNET["xbroaker-vnet"]
        XPG[("xbroaker PostgreSQL<br/>(private only,<br/>no public access)")]
        XVNET --- XPG
    end

    subgraph TenantA["our tenant (itx-tenant)"]
        XBR["xbr-itx-vnet<br/>(already peered with<br/>xbroaker-vnet, pre-existing)"]
        CDCV["cdc-vnet<br/>(hosts our<br/>Container App)"]
    end

    XVNET ---|"existing<br/>cross-tenant peering"| XBR
```

A cross-tenant VNet peering already existed between `xbr-itx-vnet` (in our
tenant) and `xbroaker-vnet` (in the other tenant) — set up previously for
some other purpose. Our Container App, however, lived in a *separate* VNet
(`cdc-vnet`) that had no relationship to either of those.

---

## Three options considered

### Option A — migrate the Container App into xbr-itx-vnet

Put the pipeline directly into the VNet that's already peered.

```
✅ Guaranteed to work
❌ Container Apps Environments cannot be moved between VNets — this
   would mean recreating the whole environment, storage mounts, and
   redeploying everything again. Essentially a repeat of the entire
   subscription migration, just to fix networking.
```

Ruled out — too much risk and effort for what should be a networking-only
change.

### Option B — peer `cdc-vnet` directly with `xbroaker-vnet`

Skip the middle VNet, create a brand new direct peering.

```
✅ Clean, no transit-routing problem
❌ Requires the OTHER tenant's admin to approve a new peering —
   same cross-tenant coordination effort as if starting fresh
```

### Option C — add a Private Endpoint inside `xbr-itx-vnet`, then peer
`cdc-vnet` with `xbr-itx-vnet`

```
✅ Reuses the peering relationship that already exists and is trusted
✅ Only requires a private endpoint APPROVAL from the other tenant —
   a much smaller, more standard ask than a whole new peering
✅ No migration of the Container App needed at all
```

**Option C was chosen.** The key insight that makes it work: VNet peering
is **not transitive** by default (peering A↔B and B↔C does not
automatically grant A↔C access) — but a Private Endpoint's IP address
lives locally *inside* whichever VNet it's deployed into. By placing the
endpoint inside `xbr-itx-vnet` itself, no transit hop is needed at all —
`cdc-vnet` only ever needs to reach `xbr-itx-vnet`, which is a single,
direct peering entirely within our own tenant's control.

```mermaid
flowchart LR
    subgraph TenantB["xbroaker tenant"]
        XPG[("xbroaker<br/>PostgreSQL")]
    end
    subgraph TenantA["our tenant"]
        subgraph XBR["xbr-itx-vnet"]
            PE["Private Endpoint<br/>(NEW)"]
        end
        subgraph CDCV["cdc-vnet"]
            APP["cdc-app-final"]
        end
    end
    XPG ---|"existing peering"| XBR
    XBR ---|"new peering<br/>(itx-tenant only,<br/>no external approval)"| CDCV
    PE -.->|"private IP,<br/>lives HERE"| XPG
    APP -->|"reaches PE directly,<br/>no transit needed"| PE
```

---

## Execution steps

### 1. Create the Private Endpoint inside `xbr-itx-vnet`

```bash
XBROAKER_PG_ID="/subscriptions/<xbroaker-sub>/resourceGroups/<xbroaker-rg>/providers/Microsoft.DBforPostgreSQL/flexibleServers/xbroker-prod-db"

az network private-endpoint create \
  --name xbroaker-pg-pe \
  --resource-group <xbr-itx-rg> \
  --vnet-name xbr-itx-vnet \
  --subnet <non-delegated-subnet> \
  --private-connection-resource-id $XBROAKER_PG_ID \
  --group-id postgresqlServer \
  --connection-name xbroaker-pg-conn
```

### 2. Check whether it needs manual approval

```bash
az network private-endpoint show \
  --name xbroaker-pg-pe --resource-group <xbr-itx-rg> \
  --query 'privateLinkServiceConnections[0].privateLinkServiceConnectionState'
```

```
"Approved"  → some servers auto-approve connections from a trusted
              relationship, continue immediately
"Pending"   → the other tenant's admin must approve it once, in
              their own Portal: Networking → Private endpoint
              connections → select the pending request → Approve
```

### 3. Set up private DNS resolution

A Private Endpoint alone isn't enough — without DNS pointing the database's
hostname at the endpoint's *private* IP, applications will keep resolving
the *public* hostname and fail exactly as before. This needs a Private DNS
Zone linked to **both** VNets:

```bash
az network private-dns zone create \
  --resource-group <xbr-itx-rg> \
  --name privatelink.postgres.database.azure.com

az network private-dns link vnet create \
  --name xbr-itx-pg-dns-link \
  --resource-group <xbr-itx-rg> \
  --zone-name privatelink.postgres.database.azure.com \
  --virtual-network <xbr-itx-vnet-id> \
  --registration-enabled false

az network private-dns link vnet create \
  --name cdc-vnet-pg-dns-link \
  --resource-group <xbr-itx-rg> \
  --zone-name privatelink.postgres.database.azure.com \
  --virtual-network <cdc-vnet-id> \
  --registration-enabled false
```

### 4. Peer `cdc-vnet` with `xbr-itx-vnet` (both directions)

VNet peering requires a link created from **each** side — one is not
enough:

```bash
az network vnet peering create \
  --name cdc-to-xbr --resource-group <cdc-rg> \
  --vnet-name cdc-vnet --remote-vnet <xbr-itx-vnet-id> \
  --allow-vnet-access

az network vnet peering create \
  --name xbr-to-cdc --resource-group <xbr-itx-rg> \
  --vnet-name xbr-itx-vnet --remote-vnet <cdc-vnet-id> \
  --allow-vnet-access
```

### 5. Test before registering the connector

```bash
az containerapp exec \
  --name cdc-app-final --resource-group <rg> \
  --container debezium \
  --command "curl -v telnet://xbroker-prod-db.postgres.database.azure.com:5432 --connect-timeout 5"
```

```
Good sign:  "Trying 10.x.x.x..." (a PRIVATE ip) then "Connected" (then hangs
            — that's fine, curl doesn't speak Postgres protocol, but the
            TCP connection succeeded, which is what we're checking)

Bad sign:   "Trying 40.x.x.x..." (a PUBLIC ip) — means DNS isn't
            resolving to the private endpoint yet, check the DNS
            zone links from step 3

Bad sign:   "Timeout" — peering isn't connected yet, or the private
            endpoint connection is still Pending approval
```

---

## Summary — when to reach for each networking tool

| Tool | Solves | Doesn't solve |
|---|---|---|
| **NAT Gateway** | "My outbound IP keeps changing, I can't whitelist it reliably" | Target with no public access at all |
| **VNet peering (direct)** | Two VNets need to talk, both admins can coordinate | Requires cooperation from both sides every time |
| **Private Endpoint** | Reaching a specific private-only resource, reusing existing trust | Doesn't help with general outbound internet access |

All three are legitimate, complementary tools — this project ended up using
both a NAT Gateway (for general outbound reliability) and a Private
Endpoint (for this specific private database), because they solve genuinely
different problems.

Next: [16 — Best Practices](16-best-practices.md)
