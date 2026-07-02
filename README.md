# CDC Pipeline — PostgreSQL to Microsoft Fabric via Debezium

A real-time, production pipeline that watches PostgreSQL databases for changes
(inserts, updates, deletes) and streams them into a Microsoft Fabric Lakehouse
within seconds — automatically, for any table, without per-table setup.

Built and battle-tested on Azure Container Apps. This repo documents the
**whole journey**: the theory, the architecture, every terminal command, and
every real problem hit along the way (with the actual fix, not the tidy
version).

---

## Why this exists

Most CDC tutorials show a clean demo. This repo shows what actually happens:
containers that stop mounting their storage, replication slots that get out
of sync, a subscription that closes with 5 days notice, regex patterns that
work everywhere except inside a C library, and how each of those got solved.

If you're building something similar, the [troubleshooting journal](docs/12-troubleshooting-journal.md)
alone will likely save you days.

---

## Quick architecture picture

```mermaid
flowchart LR
    PG[("PostgreSQL<br/>Database")] -->|WAL stream| DBZ[Debezium<br/>Connect]
    DBZ -->|JSON events| KAFKA[(Kafka<br/>KRaft mode)]
    KAFKA -->|consume| APP[CDC Consumer<br/>Python app]
    APP -->|append| LANDING[("Landing tables<br/>raw JSON + metadata")]
    APP -->|merge/upsert| CURRENT[("Current mirror<br/>clean synced copy")]
    LANDING --> FABRIC[[Microsoft Fabric<br/>Lakehouse]]
    CURRENT --> FABRIC
```

Full diagrams and explanation: [docs/03-architecture.md](docs/03-architecture.md)

---

## How to read this repo

Read in order if you're new to CDC. Jump straight to a section if you already
know the basics and want a specific piece.

| # | Document | What's in it |
|---|----------|---------------|
| 01 | [Introduction](docs/01-introduction.md) | What this project does and why CDC beats traditional ETL |
| 02 | [Core Concepts](docs/02-core-concepts.md) | WAL, logical replication, Debezium events, Kafka, Delta Lake — explained simply |
| 03 | [Architecture](docs/03-architecture.md) | Full system diagrams, component breakdown, resource map |
| 04 | [Infrastructure Setup](docs/04-infrastructure-setup.md) | Every command to build the Azure resources from zero |
| 05 | [PostgreSQL Setup](docs/05-postgresql-setup.md) | Enabling logical replication, publications, replication slots |
| 06 | [Consumer App Design](docs/06-consumer-app-design.md) | How the Python app works, and how it evolved to support multiple databases |
| 07 | [Build & Deploy](docs/07-build-and-deploy.md) | Docker build via ACR Tasks, deployment via REST API |
| 08 | [Debezium Connector](docs/08-debezium-connector.md) | Every connector setting explained |
| 09 | [Monitoring](docs/09-monitoring.md) | Prometheus + Grafana setup and dashboard queries |
| 10 | [Lakehouse Design](docs/10-lakehouse-design.md) | Landing tables, current mirrors, bronze layer |
| 11 | [Schema Evolution](docs/11-schema-evolution.md) | How new columns and new tables get picked up automatically |
| 12 | [Troubleshooting Journal](docs/12-troubleshooting-journal.md) | Every real incident hit, root cause, and fix — chronological |
| 13 | [Subscription Migration](docs/13-subscription-migration.md) | Moving the entire pipeline to a new Azure subscription under a deadline |
| 14 | [Multi-Source Connectors](docs/14-multi-source-connectors.md) | Redesigning the consumer to support unlimited databases with zero redeploys |
| 15 | [Cross-Tenant Networking](docs/15-cross-tenant-networking.md) | NAT Gateway, Private Endpoints, VNet peering across tenants |
| 16 | [Best Practices](docs/16-best-practices.md) | The condensed lessons — what to do differently from day one |

---

## Project status

```
Pipeline:            Production, running in Azure Container Apps
Source databases:    2 (primary Postgres + xbroaker, cross-tenant)
Lakehouse:           Microsoft Fabric, two-table strategy per database
Consumer version:    1.0.11 (multi-connector, zero-redeploy design)
Monitoring:          Prometheus + Grafana, live dashboard
```

See [CHANGELOG.md](CHANGELOG.md) for the full version history.

---

## Repo layout

```
.
├── README.md                      ← you are here
├── CHANGELOG.md                   ← timeline of every version and milestone
├── docs/                          ← all documentation (16 files, read in order)
├── src/                           ← the actual consumer application source code
│   ├── consumer.py
│   ├── writer.py
│   └── requirements.txt
├── notebooks/                     ← Fabric notebook cells (bronze layer transform)
└── infra/
    ├── arm-template/              ← ARM template used for the real subscription migration
    └── terraform-insurance/       ← Terraform version, kept as a future-proofing option
```

---

## Tech stack

```
Streaming:        Apache Kafka (KRaft mode, no ZooKeeper)
CDC engine:       Debezium (Kafka Connect + PostgreSQL connector)
Schema registry:  Apicurio
Consumer:         Python (confluent-kafka, deltalake, azure-identity)
Storage format:    Delta Lake
Destination:       Microsoft Fabric Lakehouse (OneLake)
Compute:           Azure Container Apps
Monitoring:        Prometheus + Grafana
Source database:   PostgreSQL (Azure Flexible Server)
```
