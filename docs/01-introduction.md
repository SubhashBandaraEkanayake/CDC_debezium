# 01 — Introduction

## What problem does this solve?

Imagine you have a PostgreSQL database that powers an application. Every day,
rows get added, updated, and deleted. Now imagine you want a second system —
a data warehouse, a reporting tool, a Lakehouse — to always have a copy of
that data, kept up to date within seconds.

The old-fashioned way: run a scheduled job every hour that copies the whole
table over. This is slow, wasteful, and it misses anything that changed and
then changed back within the hour. It also can't tell you *when* something
changed or *what it changed from*.

**Change Data Capture (CDC)** solves this differently. Instead of asking the
database "give me everything," CDC listens to the database's own internal
change log and gets told, in real time, "this row was just inserted," "this
row was just updated from X to Y," "this row was just deleted." Every change,
as it happens, with no polling and almost no load on the source database.

This repository documents a complete, production CDC pipeline built to do
exactly that — reading from PostgreSQL and writing into a Microsoft Fabric
Lakehouse.

---

## Why CDC instead of traditional ETL?

| | Traditional scheduled ETL | This CDC pipeline |
|---|---|---|
| **Delay** | Hours (runs on a schedule) | Seconds |
| **Load on source DB** | Heavy — scans whole tables | Light — reads a log, doesn't scan |
| **Sees intermediate changes** | No — only the final state | Yes — every single change |
| **Detects deletes** | Needs extra comparison logic | Automatic — deletes are in the log too |
| **Handles new columns** | Usually breaks the job | Adapts automatically |
| **Storage cost** | Re-copies everything each run | Only transfers what changed |

---

## What this pipeline actually does

In plain terms:

1. **Watches** PostgreSQL for any insert, update, or delete — on *any* table,
   automatically, without being told about each table individually.
2. **Keeps a full history** of every single change, forever, in a raw
   "landing" table — like a diary that's never edited, only added to.
3. **Keeps a live mirror** of the current state of the database — a table
   that always looks exactly like the source table looks right now.
4. **Notices when the source database's structure changes** — a new column
   appears, a new table gets created — and adapts without anyone touching
   the pipeline.
5. **Recovers from crashes** without losing data, because Kafka remembers
   exactly where the consumer left off.
6. **Supports more than one source database** — including databases that
   live in a completely different Azure tenant — without needing to change
   or redeploy the core application.

---

## Who this is for

This repo is useful if you are:

- Building a similar CDC pipeline with Debezium and want a working reference
- Learning how Kafka, Debezium, and Delta Lake fit together in practice
- Running Debezium on Azure Container Apps and want to avoid the mistakes
  already made and fixed here
- Curious what a real production incident log looks like for this kind of
  system (see the [troubleshooting journal](12-troubleshooting-journal.md) —
  it's the most useful document in this repo)

---

## A note on how this repo is written

Every command here was actually run, in a real environment, to solve a real
problem. Where something failed the first time, that failure and its fix are
included — not smoothed over. The goal is that reading this saves you the
time it took to work through the actual problems.

Next: [02 — Core Concepts](02-core-concepts.md)
