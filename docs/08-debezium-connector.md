# 08 — Debezium Connector

Debezium doesn't do anything on its own until you register a **connector**
— a JSON configuration that tells it which database to watch and how.

---

## Registering a connector

Debezium exposes a REST API on port 8083. Registration is a single POST:

```bash
curl -X POST https://<app-url>/connectors \
  -H "Content-Type: application/json" \
  -d '{
    "name": "postgres-cdc-all-tables",
    "config": {
      "connector.class":                   "io.debezium.connector.postgresql.PostgresConnector",
      "database.hostname":                 "<postgres-host>",
      "database.port":                     "5432",
      "database.user":                     "debezium_user",
      "database.password":                 "<password>",
      "database.dbname":                   "<database>",
      "topic.prefix":                      "pg",
      "plugin.name":                       "pgoutput",
      "publication.name":                  "debezium_pub",
      "slot.name":                         "debezium_slot",
      "publication.autocreate.mode":       "all_tables",
      "snapshot.mode":                     "initial",
      "schema.include.list":               "public",
      "table.exclude.list":                "public.debezium_heartbeat",
      "include.schema.changes":            "true",
      "heartbeat.interval.ms":             "10000",
      "heartbeat.action.query":            "INSERT INTO debezium_heartbeat(id,ts) VALUES (1,now()) ON CONFLICT(id) DO UPDATE SET ts=now()",
      "decimal.handling.mode":             "double",
      "tombstones.on.delete":              "false",
      "slot.drop.on.stop":                 "false",
      "errors.tolerance":                  "all",
      "errors.deadletterqueue.topic.name": "dlq.pg"
    }
  }'
```

---

## Every setting explained

| Setting | Value used | Why |
|---|---|---|
| `connector.class` | PostgresConnector | Tells Kafka Connect which database engine to use |
| `topic.prefix` | `pg` | Becomes part of every topic name: `pg.<db>.<schema>.<table>` |
| `plugin.name` | `pgoutput` | PostgreSQL's built-in logical decoding plugin — no extra install needed |
| `publication.name` | `debezium_pub` | Must match the publication created in [05 — PostgreSQL Setup](05-postgresql-setup.md) |
| `slot.name` | `debezium_slot` | The replication slot bookmark this connector owns |
| `publication.autocreate.mode` | `all_tables` | New tables get added to the publication automatically |
| `snapshot.mode` | `initial` | On first start, read every existing row before switching to live streaming |
| `table.exclude.list` | the heartbeat table | Don't emit CDC events for our own internal heartbeat writes |
| `heartbeat.interval.ms` | `10000` | Write to the heartbeat table every 10 seconds, keeping WAL activity flowing |
| `heartbeat.action.query` | upsert into heartbeat | Must match the heartbeat table's actual column types exactly |
| `decimal.handling.mode` | `double` | Simplifies numeric handling downstream — avoids exotic decimal encodings |
| `tombstones.on.delete` | `false` | Send full delete events (with the deleted row's data), not just an empty marker |
| `slot.drop.on.stop` | `false` | Keep the replication slot alive across restarts — don't lose the bookmark |
| `errors.tolerance` | `all` | Route problem events to a dead letter queue instead of halting the whole pipeline |
| `errors.deadletterqueue.topic.name` | `dlq.pg` | Where failed events go for later inspection |

---

## Checking connector status

```bash
curl https://<app-url>/connectors/postgres-cdc-all-tables/status
```

Healthy response:

```json
{
  "connector": { "state": "RUNNING" },
  "tasks": [ { "state": "RUNNING" } ]
}
```

If `state` shows `FAILED`, the response includes a `trace` field with the
full Java stack trace — this is the first place to look when something goes
wrong. Several real examples of this are in the
[troubleshooting journal](12-troubleshooting-journal.md).

---

## Listing and removing connectors

```bash
# List all registered connectors
curl https://<app-url>/connectors

# Delete one (e.g. before re-registering with a fixed config)
curl -X DELETE https://<app-url>/connectors/postgres-cdc-all-tables
```

---

## Multiple connectors on one Debezium instance

A single Debezium (Kafka Connect) container can run more than one
connector at once — each one watching a different database. This is how
this pipeline later added a second source database, `xbroaker`:

```bash
curl -X POST https://<app-url>/connectors \
  -H "Content-Type: application/json" \
  -d '{
    "name": "xbroaker-cdc-all-tables",
    "config": {
      "connector.class":             "io.debezium.connector.postgresql.PostgresConnector",
      "database.hostname":           "<xbroaker-host>",
      "database.user":               "fabric_user",
      "database.password":           "<password>",
      "database.dbname":             "<xbroaker-db>",
      "topic.prefix":                "xb",
      "slot.name":                   "debezium_slot_xbroaker",
      "errors.deadletterqueue.topic.name": "dlq.xb",
      "...": "same pattern as above, different name/slot/prefix"
    }
  }'
```

Each connector needs its own **unique** `name`, `slot.name`, `topic.prefix`,
and dead letter queue topic — everything else follows the same pattern.
The consumer application requires **zero changes** to pick up a new
connector's topics — see
[14 — Multi-Source Connectors](14-multi-source-connectors.md) for why.

Next: [09 — Monitoring](09-monitoring.md)
