# 03 — Architecture

## End-to-end data flow

```mermaid
flowchart TD
    subgraph Source["Source Database"]
        PG[("PostgreSQL<br/>wal_level=logical")]
    end

    subgraph ACA["Azure Container Apps — single app, 6 containers"]
        DBZ["Debezium Connect<br/>reads WAL, emits JSON events"]
        KAFKA[("Kafka (KRaft)<br/>durable topic storage")]
        SR["Schema Registry<br/>(Apicurio)"]
        APP["CDC Consumer<br/>Python application"]
        PROM["Prometheus<br/>metrics scraper"]
        GRAF["Grafana<br/>dashboard"]
    end

    subgraph Storage["Azure Storage — NFS Share"]
        NFS[("Kafka topic data<br/>+ Prometheus config")]
    end

    subgraph Fabric["Microsoft Fabric Lakehouse"]
        LANDING[("raw_&lt;db&gt;_&lt;schema&gt;/<br/>&lt;table&gt;_landing<br/>append-only, full JSON")]
        CURRENT[("live_mirrors/<br/>&lt;db&gt;_&lt;table&gt;_current<br/>synced mirror")]
    end

    PG -->|"logical replication<br/>(WAL stream)"| DBZ
    DBZ -->|"JSON change events"| KAFKA
    KAFKA <-.->|"persists to disk"| NFS
    DBZ -.->|"schema validation"| SR
    KAFKA -->|"consume + commit offset"| APP
    APP -->|"append raw event"| LANDING
    APP -->|"MERGE / upsert"| CURRENT
    APP -->|"expose /metrics"| PROM
    PROM -->|"data source"| GRAF
    PROM <-.->|"reads config"| NFS
```

---

## Container breakdown

All six containers run inside **one** Azure Container App, sharing the same
network namespace (so they talk to each other over `localhost`).

| Container | Image | CPU | Memory | Job |
|---|---|---|---|---|
| `kafka` | `apache/kafka:latest` | 1.0 | 2Gi | Durable message broker, KRaft mode, data on NFS |
| `debezium` | `quay.io/debezium/connect:3.4` | 1.5 | 3Gi | Reads Postgres WAL, emits change events |
| `schema-registry` | `apicurio/apicurio-registry-mem:2.5.0.Final` | 0.25 | 0.5Gi | Validates event schemas (in-memory) |
| `cdc-consumer` | custom image, this repo's `src/` | 0.5 | 1Gi | Reads Kafka, writes to Fabric |
| `prometheus` | `prom/prometheus:latest` | 0.25 | 0.5Gi | Scrapes consumer metrics every 15s |
| `grafana` | `grafana/grafana:latest` | 0.25 | 0.5Gi | Dashboard on port 3000 |

Total: **3.75 CPU / 7.5 GiB RAM** for the whole pipeline.

---

## Storage architecture

```mermaid
flowchart LR
    subgraph Azure["Azure Storage Account (Premium, NFS-enabled)"]
        SHARE[("kafka-data share")]
    end

    KAFKA_C["kafka container"] -->|"mounts at<br/>/var/lib/kafka/data"| SHARE
    PROM_C["prometheus container"] -->|"mounts at<br/>/mnt/nfs"| SHARE

    SHARE -->|contains| A["Kafka topic partitions,<br/>offsets, KRaft metadata"]
    SHARE -->|contains| B["prometheus.yml<br/>(scrape config)"]
```

Why NFS and not local disk? Container Apps containers are ephemeral — if the
container restarts, anything written to its own local filesystem is gone.
Kafka's actual data (every topic, every message, every consumer offset)
needs to survive restarts, so it's written to a persistent NFS share
instead.

> This exact design decision is also the subject of one of the biggest
> incidents in this project — see
> [12 — Troubleshooting Journal → NFS volume mount silently dropped](12-troubleshooting-journal.md#incident-nfs-volume-mount-silently-dropped)

---

## Lakehouse layout

```mermaid
flowchart TD
    subgraph Lakehouse["Fabric Lakehouse / Tables/"]
        direction TB
        R1[("raw_mydb_public/<br/>employees_landing")]
        R2[("raw_mydb_public/<br/>orders_landing")]
        R3[("raw_xbroaker_public/<br/>employees_landing")]
        C1[("live_mirrors/<br/>mydb_employees_current")]
        C2[("live_mirrors/<br/>mydb_orders_current")]
        C3[("live_mirrors/<br/>xbroaker_employees_current")]
    end
```

Every source database gets its own landing folder (named after the database
and schema) and its own current-mirror table (named after the database and
table). This naming scheme is what allows **any number of source
databases** to write into the same Lakehouse without ever colliding —
covered in depth in
[14 — Multi-Source Connectors](14-multi-source-connectors.md).

---

## Two-network architecture (multi-tenant source)

One of the source databases (`xbroaker`) lives in a **different Azure
tenant** and has no public internet access — it's only reachable through
private networking. This required a second network path:

```mermaid
flowchart LR
    subgraph TenantB["xbroaker tenant"]
        XVNET["xbroaker-vnet"]
        XPG[("xbroaker<br/>PostgreSQL<br/>(private only)")]
        XVNET --- XPG
    end

    subgraph TenantA["itx tenant (ours)"]
        subgraph XBR["xbr-itx-vnet"]
            PE["Private Endpoint"]
        end
        subgraph CDCV["cdc-vnet"]
            APP2["cdc-app-final"]
        end
        XBR ---|"peering (new)"| CDCV
    end

    XVNET ---|"peering (pre-existing)"| XBR
    PE -.->|"private IP"| XPG
    APP2 -->|"resolves via<br/>private DNS zone"| PE
```

Full explanation of why this shape was necessary (and the two approaches
that *didn't* work first) is in
[15 — Cross-Tenant Networking](15-cross-tenant-networking.md).

---

## Key Azure resources (reference)

| Resource | Purpose |
|---|---|
| Resource Group | Contains every resource for this pipeline |
| Container Registry (ACR) | Stores the custom `cdc-consumer` image |
| Storage Account (Premium, NFS) | Backs Kafka's data and Prometheus config |
| Container Apps Environment | Hosts the single multi-container app |
| Container App | The app itself — all 6 containers |
| Virtual Network + subnet | Required for the Container Apps Environment |
| Service Principal | Used by the consumer app to authenticate to Fabric |
| NAT Gateway (added later) | Gives the pipeline one fixed outbound IP |
| Private Endpoint (added later) | Reaches the private cross-tenant database |

Next: [04 — Infrastructure Setup](04-infrastructure-setup.md)
