# 11 — Schema Evolution

Source databases change over time — columns get added, tables get created.
A CDC pipeline that breaks every time this happens isn't production-ready.
This page explains how this pipeline handles change automatically.

---

## What happens automatically vs. what needs help

| Change in source database | Landing table | Current mirror table |
|---|---|---|
| INSERT / UPDATE / DELETE | ✅ automatic | ✅ automatic |
| `ALTER TABLE ADD COLUMN` | ✅ automatic (new field just appears in the JSON) | ✅ automatic (see below) |
| `ALTER TABLE RENAME COLUMN` | ✅ automatic (new name appears in the JSON) | ✅ automatic — old and new column both preserved |
| `ALTER TABLE DROP COLUMN` | ✅ automatic (field stops appearing) | Old column stays, just stops getting new values |
| `CREATE TABLE` | ✅ automatic, new landing table appears | ✅ automatic, new current table appears |
| `DROP TABLE` | Streaming just stops for that table | Table is preserved, not deleted |
| `TRUNCATE` | Needs explicit connector config | Not reflected by default |
| Adding an index | Not visible — indexes aren't in the WAL | Not visible |

---

## Why new columns need special handling

The landing table's structure barely changes — it always has the same
`_schema` / `_payload` / metadata columns, no matter what the source table
looks like, because the actual column data is stored *inside* the
`_payload` JSON text. New source columns just show up inside that JSON —
nothing about the landing table's own structure needs to adapt.

The **current mirror table** is different — it has real, individual columns
matching the source table. When a new column appears in the source, this
table genuinely needs a new column added to its own structure.

The problem: a plain Delta Lake `MERGE` operation does **not** automatically
add new columns. If new data has a column the target table doesn't have,
the merge either fails or silently ignores the new field, depending on
settings.

---

## The fix — evolve schema before merging

```python
def _evolve_schema_if_needed(self, path, label, arrow, opts):
    dt = DeltaTable(path, storage_options=opts)
    target_cols = set(c.name for c in dt.schema().to_pyarrow())
    source_cols = set(arrow.column_names)
    new_cols = source_cols - target_cols

    if new_cols:
        # Write zero rows, but WITH the new columns present.
        # schema_mode="merge" tells Delta Lake to add any columns
        # it doesn't already have — even though we're writing no data.
        write_deltalake(
            path, arrow.schema.empty_table(),
            mode="append",
            storage_options=opts,
            schema_mode="merge",
            engine="rust",
        )
```

This runs immediately before every MERGE. If it detects columns in the
incoming data that the target table doesn't have yet, it does a tiny
"empty write" whose only purpose is to add those columns to the table's
schema. The actual MERGE that follows then succeeds normally, because the
table's structure now matches.

> **Note on `engine="rust"`:** the `deltalake` Python library's older
> `pyarrow` engine does not support `schema_mode="merge"` at all — this
> must be explicitly set to `"rust"` wherever schema evolution is needed,
> or the write silently fails to add the new columns.

---

## What a renamed column looks like in practice

PostgreSQL doesn't have a special "this was renamed" signal in the WAL — a
rename just looks like "this old column stopped appearing, and this new
column started appearing." The pipeline doesn't try to guess that a rename
happened; instead:

- Rows written **before** the rename keep the old column name populated
- Rows written **after** the rename populate the new column name instead
- Both columns exist side by side in the table going forward

This is actually a feature, not a limitation — it preserves a complete,
honest history of exactly what the data looked like at each point in time,
rather than silently rewriting history to pretend the column was always
named the new way.

---

## How brand-new tables get captured with zero configuration

This relies on three things working together:

1. **The PostgreSQL publication** was created with `FOR ALL TABLES`, so any
   new table is automatically included — see
   [05 — PostgreSQL Setup](05-postgresql-setup.md)
2. **Debezium** detects the new table appearing in the WAL and automatically
   creates a new Kafka topic for it: `pg.<db>.<schema>.<new_table>`
3. **The consumer's topic subscription pattern** is a catch-all regex (see
   [06 — Consumer App Design](06-consumer-app-design.md)), and Kafka's
   client library is configured to refresh its list of known topics every
   30 seconds (`topic.metadata.refresh.interval.ms=30000`, instead of the
   5-minute default) — so a new topic is noticed quickly

The consumer then creates both the landing and current tables for the new
source table automatically, the very first time it sees a message for it —
and figures out the primary key automatically too, from the message key.

**End to end:** someone runs `CREATE TABLE` and inserts a row in
PostgreSQL, and within about 30–60 seconds, that data is visible in the
Fabric Lakehouse — with no one touching the pipeline at all.

Next: [12 — Troubleshooting Journal](12-troubleshooting-journal.md)
