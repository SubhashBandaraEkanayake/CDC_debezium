# 02 — Core Concepts

This page explains, in plain language, every idea you need to understand
before the architecture will make sense. No prior CDC knowledge assumed.

---

## 1. The Write-Ahead Log (WAL)

Every serious database keeps a safety notebook. Before it changes anything in
its real data files, it first writes down "I am about to do this" in a log
file. This is the **Write-Ahead Log**, or WAL.

Why? If the database crashes halfway through saving something, it can look
at this notebook when it restarts and finish the job, or undo it cleanly.
It's a durability mechanism — it exists to protect the database, not for CDC.

**The trick CDC uses:** since this notebook already records every change,
in order, forever — why not just read it? That's the whole idea. Nothing
about the application needs to change. The database keeps doing what it
already does; we just read its notebook.

---

## 2. Logical replication in PostgreSQL

PostgreSQL's WAL is written in a low-level, internal format by default. To
make it usable for CDC, PostgreSQL needs to run in **logical replication**
mode, which decodes the WAL into readable, row-level changes.

Turning this on is one setting:

```sql
wal_level = logical
```

Three more pieces work together with this:

- **A replication slot** — a bookmark. It's a server-side object that
  remembers exactly how far a subscriber (Debezium, in our case) has read.
  This is critical: as long as the slot exists, PostgreSQL will *not* delete
  WAL data that hasn't been read yet — even if the subscriber goes offline
  for a while. This is what makes CDC resilient to short outages.

- **A publication** — a list of which tables to include. We used
  `FOR ALL TABLES`, which means every table, including tables created in the
  future, gets picked up automatically. No manual list to maintain.

- **A heartbeat** — a tiny dummy table that gets updated every few seconds.
  Why? If nothing in the real tables changes for a while, the WAL position
  doesn't move, and in some configurations this can cause the WAL to grow
  unnecessarily. A small periodic write keeps things moving cleanly.

---

## 3. Debezium and change events

**Debezium** is the tool that actually reads the WAL and turns it into
structured messages. It runs as a plugin inside **Kafka Connect** (a
framework for streaming data in and out of Kafka).

Every change Debezium sees becomes one JSON message with two parts:

- **schema** — describes what the data looks like (column names and types)
- **payload** — the actual change

Inside the payload, every event has an operation code:

| Code | Meaning | `before` | `after` |
|------|---------|----------|---------|
| `c` | Create (INSERT) | empty | the new row |
| `u` | Update | the old row | the new row |
| `d` | Delete | the old row | empty |
| `r` | Read (initial snapshot) | empty | the row as it existed at snapshot time |

That `r` operation matters: when Debezium is registered for the first time,
it doesn't just start listening from "now" — it first takes a **snapshot**,
reading every existing row in every included table and emitting it as an
`r` event. Only after the snapshot finishes does it switch to live streaming
of new changes. This means you get the full history *and* the full current
state, from a single registration.

---

## 4. Apache Kafka — the durable middle layer

Kafka sits between Debezium and our own application. Think of it as a very
durable, ordered mailbox system.

- Each source table gets its own **topic** (e.g. `pg.mydb.public.employees`)
- Messages in a topic are stored **in order** and **on disk** — not just in
  memory — so a restart doesn't lose anything
- Our application (the "consumer") reads from these topics and remembers
  exactly which messages it has already processed (its **offset**)
- If our application crashes, it doesn't lose its place — it just resumes
  reading from the last offset it confirmed

We run Kafka in **KRaft mode**, which is Kafka's newer way of managing
itself without needing a separate ZooKeeper cluster — simpler to run, fewer
moving parts.

---

## 5. Delta Lake and the MERGE operation

Our final destination is a **Delta Lake** table inside Microsoft Fabric.
Delta Lake is a storage format that adds database-like reliability
(transactions, no half-written files) on top of plain files.

The key operation we use is **MERGE** — sometimes called **upsert**. It
means: "if a row with this ID already exists, update it; if it doesn't
exist yet, insert it." This is exactly what's needed to keep a mirror table
that always matches the live source database.

```
MERGE logic used in this pipeline:
  INSERT event  → if row doesn't exist, add it
  UPDATE event  → if row exists, update it; otherwise add it
  DELETE event  → remove the matching row
```

One important limitation: a plain MERGE does **not** automatically add new
columns if the incoming data has columns the table doesn't have yet. We had
to build a small extra step to handle this — see
[11 — Schema Evolution](11-schema-evolution.md) for exactly how.

---

## 6. Putting it together — the mental model

```
PostgreSQL writes to its WAL (it always does this, CDC or not)
        │
        ▼
Debezium reads the WAL, decodes it into JSON change events
        │
        ▼
Kafka stores these events durably, in order, per table
        │
        ▼
Our Python consumer reads events from Kafka
        │
        ├──► writes the RAW event into a "landing" table (full history)
        │
        └──► MERGEs the clean data into a "current" table (live mirror)
                        │
                        ▼
                Microsoft Fabric Lakehouse
```

Every later document in this repo builds on this one mental model. If this
page makes sense, the rest will click into place quickly.

Next: [03 — Architecture](03-architecture.md)
