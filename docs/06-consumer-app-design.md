# 06 — Consumer App Design

The consumer is the Python application at the heart of this pipeline. It
reads events from Kafka and writes them into the Fabric Lakehouse. This page
explains how it's built and, just as importantly, **why** it evolved the way
it did.

---

## File layout

```
src/
├── consumer.py        ← main loop: reads Kafka, buffers, triggers writes
├── writer.py           ← builds Lakehouse paths, does the actual Delta writes
├── metrics.py           ← Prometheus counters and histograms
├── health.py             ← liveness/readiness HTTP endpoints
├── dlq.py                 ← dead letter queue producer for failed events
├── schema.py               ← optional schema registry validation
└── requirements.txt          ← Python dependencies
```

This repo includes the full, current `consumer.py` and `writer.py` in the
[`src/`](../src/) folder. The rest of this page explains the design
decisions behind them.

---

## The core loop, in plain language

```
1. Connect to Kafka, subscribe to a topic pattern
2. Read a batch of messages
3. For each message:
     - split it into a "landing" version (raw, full JSON) and a
       "current" version (clean row data)
     - figure out the primary key automatically
     - add both to an in-memory buffer
4. When the buffer is big enough (500 events) OR enough time has passed
   (60 seconds) — whichever comes first — flush the buffer:
     - write the landing rows (always an append, never touched again)
     - MERGE the current rows into the mirror table
     - commit the Kafka offset (mark these messages as "done")
5. Repeat forever
```

Two triggers for flushing (size AND time) matter because either extreme is
bad on its own: flushing only by size means a slow trickle of changes could
sit unwritten for a long time; flushing only by time means a sudden burst
could pile up an enormous batch before writing.

---

## Automatic primary key detection

Every Debezium Kafka message has two parts: a **key** and a **value**. The
key always contains just the primary key column(s) of the source row. The
consumer reads this key directly instead of being told the primary key in
advance:

```python
def _extract_pk_fields(key_bytes, data_row):
    if key_bytes:
        key = json.loads(key_bytes)
        pk_data = key.get("payload", key)
        if isinstance(pk_data, dict) and pk_data:
            return list(pk_data.keys())
    # fallback: assume the first column is the key
    if data_row:
        return [list(data_row.keys())[0]]
    return ["id"]
```

This means: no matter what table appears — single-column key, composite
key, anything — the consumer figures out the right MERGE condition on its
own. No per-table configuration file, no manual mapping.

---

## Landing rows vs. current rows

Every incoming Debezium event gets split into two shapes:

**Landing row** — everything, kept forever:
```
_schema, _payload           ← the full original event, as JSON text
_src_db, _src_schema, _src_table
_src_lsn, _src_txid, _src_ts_ms
_cdc_snapshot, _cdc_op_raw, _debezium_ts_ms
_cdc_year, _cdc_month, _cdc_day   ← used for partitioning
```

**Current row** — just the actual columns of the source table (e.g.
`employee_id`, `first_name`, `salary`), nothing else. This is what actually
gets MERGEd into the mirror table.

---

## Why the design changed — from one database to many

The consumer went through a real redesign once a second source database
(`xbroaker`, in a different tenant) was added. It's worth understanding
both versions, because the reasoning explains a lot about good pipeline
design generally.

### Version 1 — worked, but didn't scale

The original consumer used the **table name alone** as the buffer key, and
built Lakehouse paths from just the table's schema name:

```python
# v1 — fragile
landing_buffers.setdefault(table, [])
path = f"{base}/raw_{schema}/{table}_landing"
```

This works fine with a single source database. The problem: if a second
database also has a table called `employees`, both databases' events land
in the exact same buffer and the exact same Lakehouse path — silently
overwriting each other. There was also a hardcoded `KAFKA_TOPICS` pattern
that had to be manually edited (and the app redeployed) every time a new
connector was added.

### Version 2 — scales to any number of connectors, no redeploy ever again

Three changes fixed this permanently:

**1. Buffer key = full Kafka topic name, not table name**

```python
# v2 — every source's topic name is globally unique
landing_buffers.setdefault(topic, [])   # e.g. "pg.mydb.public.employees"
                                          #  vs. "xb.xbroaker.public.employees"
```

**2. Lakehouse paths built from the event's own metadata, not static config**

```python
def _landing_path(self, row):
    db     = _safe(row.get("_src_db"))
    schema = _safe(row.get("_src_schema"))
    table  = _safe(row.get("_src_table"))
    return f"{self._base}/raw_{db}_{schema}/{table}_landing"
```

Now the database name itself is part of the path. Two databases with an
identically-named table never collide, because the path includes which
database the row actually came from.

**3. A catch-all topic pattern that needs no future edits**

```python
TOPICS_ENV = os.environ.get(
    "KAFKA_TOPICS",
    "^[^_].+\\..+\\..+"
)
```

This regex matches any topic that starts with a non-underscore character
and contains at least two dots — which is exactly the shape of every
Debezium topic (`prefix.database.schema.table`), while automatically
excluding Kafka's own internal topics (`__consumer_offsets`,
`connect_configs`, etc.).

**The result:** adding a third, fourth, or tenth source database now means
registering a new Debezium connector and nothing else. The consumer picks
up the new topics automatically within 30 seconds, and writes them to
correctly-separated Lakehouse paths without any code change or redeploy.

> Full story of hitting this limitation and fixing it live:
> [14 — Multi-Source Connectors](14-multi-source-connectors.md)

---

## A regex gotcha worth knowing about

The first version of the catch-all pattern used a **negative lookahead**:

```python
# This looks reasonable but WILL crash
"^(?!__|connect|dlq|pg-schema).+\\..+\\..+"
```

This is valid in Python's own `re` module, but the Kafka consumer library
(`confluent-kafka`) is a thin wrapper around a C library called
**librdkafka**, which uses a simpler regex engine that does not support
lookahead. The consumer crashed immediately on startup with:

```
cimpl.KafkaException: Local: Invalid argument or configuration
```

The fix was to rewrite the same intent using only basic regex features —
requiring the topic to start with a non-underscore character and contain at
least two dots, which naturally excludes every internal Kafka/Connect topic
without needing a lookahead at all.

**Lesson:** when writing regex for `confluent-kafka` topic subscriptions,
stick to basic POSIX-style patterns. Test lookahead, lookbehind, and other
advanced features are risky — they may work in a Python REPL and still fail
inside the actual consumer.

---

## Environment variables the consumer reads

| Variable | Required? | Default | Purpose |
|---|---|---|---|
| `KAFKA_BOOTSTRAP` | yes | — | Kafka broker address |
| `KAFKA_TOPICS` | no | catch-all pattern | Topic list or regex |
| `KAFKA_GROUP_ID` | no | `cdc-onelake-writer` | Consumer group name |
| `BATCH_SIZE` | no | `500` | Max events per flush |
| `FLUSH_INTERVAL_SEC` | no | `60` | Max seconds between flushes |
| `MAX_RETRIES` | no | `5` | Retry attempts per failed flush |
| `AZURE_TENANT_ID` | yes | — | For Fabric authentication |
| `AZURE_CLIENT_ID` | yes | — | Service Principal app ID |
| `AZURE_CLIENT_SECRET` | yes (as secret) | — | Service Principal credential |
| `FABRIC_WORKSPACE_ID` | yes | — | Target Fabric workspace |
| `FABRIC_LAKEHOUSE_ID` | yes | — | Target Lakehouse |

Next: [07 — Build & Deploy](07-build-and-deploy.md)
