# 10 — Lakehouse Design

This pipeline writes into Microsoft Fabric using a deliberate **two-table
strategy** per source table, plus an optional third "bronze" layer for
analytics-ready data. This page explains why, and shows the exact structure.

---

## Why two tables per source table?

A single mirror table alone would answer "what does this data look like
right now" — but it throws away *how it got there*. A single raw log alone
would answer "what happened" — but it's painful to query for "what does
this look like right now" (you'd have to replay every event).

So this pipeline keeps both:

```mermaid
flowchart LR
    KAFKA[("Kafka event")] --> SPLIT{split}
    SPLIT -->|full raw event| LANDING[("landing table<br/>append only, forever")]
    SPLIT -->|clean row data| CURRENT[("current table<br/>always matches source")]
```

| | Landing table | Current table |
|---|---|---|
| **Contains** | Full raw event (JSON) + metadata | Just the actual columns |
| **Write mode** | Append only, never modified | MERGE (insert/update/delete) |
| **Answers** | "What happened, and when?" | "What does this look like right now?" |
| **Use case** | Audit trail, replay, debugging | Reporting, analytics, joins |
| **Grows** | Forever (one row per event) | Stays roughly the size of the source table |

---

## Landing table schema

Path: `Tables/raw_<database>_<schema>/<table>_landing`

| Column | Type | Meaning |
|---|---|---|
| `_schema` | string (JSON) | Debezium's schema definition for this event |
| `_payload` | string (JSON) | The full event: before, after, source, operation |
| `_src_db` | string | Source database name |
| `_src_schema` | string | Source schema (usually `public`) |
| `_src_table` | string | Source table name |
| `_src_lsn` | long | Log Sequence Number — WAL position of this change |
| `_src_txid` | long | Source transaction ID |
| `_src_ts_ms` | long | When the change happened in the database |
| `_cdc_snapshot` | string | Was this row part of the initial snapshot? |
| `_cdc_op_raw` | string | `c`=insert, `u`=update, `d`=delete, `r`=snapshot read |
| `_debezium_ts_ms` | long | When Debezium itself processed the event |
| `_cdc_year` / `_cdc_month` / `_cdc_day` | string | Used to partition the table |

Partitioned by year/month/day for efficient querying of recent data without
scanning the entire history.

---

## Current table schema

Path: `Tables/live_mirrors/<database>_<table>_current`

Contains **only the source table's real columns** — no CDC metadata at all.
This table is meant to look exactly like a normal database table, so
analysts and reporting tools don't need to know anything about CDC to use
it.

---

## Reading the landing table's JSON in a Fabric Notebook

The `_payload` column holds the entire original event as a JSON string.
Expanding it with PySpark:

```python
from pyspark.sql.functions import get_json_object, col

df = spark.read.format("delta").load("Tables/raw_mydb_public/employees_landing")

df.select(
    "_src_table", "_cdc_op_raw", "_src_lsn",
    get_json_object(col("_payload"), "$.after.employee_id").alias("id"),
    get_json_object(col("_payload"), "$.after.first_name").alias("name"),
    get_json_object(col("_payload"), "$.after.salary").alias("salary"),
    get_json_object(col("_payload"), "$.before.salary").alias("old_salary"),
).orderBy("_src_lsn", ascending=False).show(20, truncate=False)
```

Pretty-printing one full event:

```python
import json

row = df.select("_payload").limit(1).collect()[0]
print(json.dumps(json.loads(row["_payload"]), indent=2))
```

> The Fabric **Data Preview** panel in the UI always truncates long text
> columns — it will show `{"before": null, ...` and cut off. Use the
> notebook queries above to see the full content; this isn't a bug, it's
> just how the preview pane works.

---

## The bronze layer — flattening landing into analytics-ready columns

For serious analytics, having to write `get_json_object(...)` every time is
tedious. The **bronze layer** solves this by pre-flattening every landing
table into proper typed columns, generated automatically for every
discovered source column.

```mermaid
flowchart LR
    LANDING[("raw_public/<br/>employees_landing<br/>(payload as JSON text)")] -->|"transform"| BRONZE[("bronze_layer/<br/>employees_bronze<br/>(real before_/after_ columns)")]
```

What the transform does:

1. **Discovers every column** that has ever appeared in the `_payload` by
   sampling rows — no hardcoded column list, works for any table
2. **Expands** each discovered column into two: `before_<col>` and
   `after_<col>`
3. **Collapses** `_cdc_year` / `_cdc_month` / `_cdc_day` into one proper
   `cdc_date` column
4. **Adds** a `bronze_ts` column recording when the transform ran
5. Writes the result partitioned by `cdc_date`

The full, ready-to-run notebook cells for this are in
[`notebooks/bronze_layer_transform.py`](../notebooks/bronze_layer_transform.py).

Resulting bronze table shape:

```
_src_db, _src_schema, _src_table, _src_lsn, _src_txid, _src_ts_ms,
_cdc_snapshot, _cdc_op_raw, _debezium_ts_ms,
cdc_date,
before_employee_id, before_first_name, before_salary, ...
after_employee_id,  after_first_name,  after_salary, ...
bronze_ts
```

An INSERT shows `before_*` as null and `after_*` populated. A DELETE is the
reverse. An UPDATE shows both — which is exactly what makes this layer
useful for "what changed" analysis that the plain current-mirror table
can't answer on its own.

Next: [11 — Schema Evolution](11-schema-evolution.md)
