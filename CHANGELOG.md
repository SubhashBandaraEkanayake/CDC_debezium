# Changelog

A timeline of this pipeline's development — every meaningful milestone,
in order. Version numbers below refer to the `cdc-consumer` application
image tag.

---

## Milestone — Initial architecture and infrastructure

- Azure Container Apps environment stood up: Kafka (KRaft mode), Debezium
  Connect, Apicurio schema registry, Prometheus, Grafana
- Premium NFS storage account for Kafka's persistent data
- PostgreSQL configured for logical replication: `wal_level=logical`,
  dedicated replication user, `FOR ALL TABLES` publication, heartbeat table
- First working end-to-end flow: Postgres → Debezium → Kafka → consumer →
  Fabric Lakehouse

## v1.0.6 — Baseline two-table consumer

- Landing tables (`raw_<schema>/<table>_landing`) with full raw JSON +
  CDC metadata
- Current mirror tables (`<table>_current`) synced via Delta MERGE
- Automatic primary key detection from Debezium message keys

## v1.0.9 — Fixed environment variable corruption bug

- Diagnosed and fixed a recurring issue where PowerShell's double-quoted
  here-strings were silently replacing environment variable *names* with
  GUIDs inside the Python source
- Established the single-quoted here-string / pipe-to-python3 pattern
  used for all subsequent file writes

## v1.0.10 — Current-table reorganization and schema evolution

- Moved current mirror tables into their own `live_mirrors/` folder,
  separate from landing tables
- Added `_evolve_schema_if_needed()` — automatic Delta schema evolution
  before every MERGE, so new source columns (`ALTER TABLE ADD COLUMN`) are
  picked up without manual intervention
- Reduced Kafka topic metadata refresh interval from the 5-minute default
  to 30 seconds, so newly created source tables are captured within
  seconds instead of minutes

## Milestone — Bronze layer added

- PySpark notebook transform that auto-discovers every column inside a
  landing table's payload and expands it into typed `before_<col>` /
  `after_<col>` columns, with `_cdc_year/_cdc_month/_cdc_day` collapsed
  into a single `cdc_date`

## Milestone — Production incident: dropped NFS volume mount

- Diagnosed a major slowdown in container start/stop times, traced to a
  volume mount configuration that had been silently dropped during an
  earlier edit
- Root-caused a related Debezium connector crash to a mismatch between
  the (data-loss-affected) schema history topic and the PostgreSQL
  replication slot's remembered position
- Added `terminationGracePeriodSeconds: 120` to prevent recurrence

## Milestone — Subscription migration

- Original Azure subscription (a sponsorship/trial) reached its closure
  date; the entire resource group needed to move to a new subscription
  within a 5-day window
- Ruled out Azure's native cross-subscription "move" (unsupported for
  Container Apps resources)
- Exported the working resource group as an ARM template, cleaned it from
  ~2,000 resources down to the 9 that actually mattered, fixed two real
  template bugs, and redeployed successfully into the new subscription
- Built a parallel Terraform project as long-term migration insurance for
  next time (see `infra/terraform-insurance/`)

## v1.0.11 — Multi-connector redesign

- Added support for a second source PostgreSQL database (a separate
  system, in a different Azure tenant)
- Redesigned buffer keys to use the full Kafka topic name instead of
  table name alone, eliminating collisions between databases with
  identically-named tables
- Redesigned Lakehouse path generation to derive database identity from
  each event's own metadata, rather than static per-deployment config
- Replaced the hardcoded topic subscription pattern with a catch-all
  regex, so adding future connectors never requires a consumer code
  change or redeployment
- Fixed a regex compatibility issue: `confluent-kafka`'s underlying C
  library doesn't support lookahead assertions, which crashed the first
  version of the catch-all pattern

## Milestone — Cross-tenant private networking

- Discovered the second source database had no public network access at
  all — a NAT Gateway (built to solve a separate, real problem: Container
  Apps' large rotating outbound IP pool) was not sufficient on its own
- Mapped the existing cross-tenant VNet peering relationship and chose to
  add a Private Endpoint inside the already-peered VNet, avoiding the need
  for a new direct cross-tenant peering approval
- Set up Private DNS Zone links across both VNets so the database
  hostname resolves to its private IP instead of its (inaccessible)
  public one
- Successfully registered the second Debezium connector and confirmed
  data flowing from both source databases into their correctly-separated
  Lakehouse paths

---

## How to read this file

Each entry links conceptually to the fuller explanation in `docs/`. For
the detailed story behind any incident mentioned here, see
[docs/12-troubleshooting-journal.md](docs/12-troubleshooting-journal.md).
