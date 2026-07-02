# 05 — PostgreSQL Setup

Before Debezium can read anything, the source PostgreSQL database needs to
be configured for logical replication. This page covers exactly that.

---

## 1. Turn on logical replication

For Azure Database for PostgreSQL Flexible Server:

```bash
az postgres flexible-server parameter set \
  --name <server-name> \
  --resource-group <resource-group> \
  --parameter-name wal_level \
  --value logical

az postgres flexible-server restart \
  --name <server-name> \
  --resource-group <resource-group>
```

> This setting requires a restart to take effect — plan for a short window
> of downtime, or do this before the database is in active use.

Verify it worked by connecting to the database:

```sql
SHOW wal_level;
-- must return: logical
```

---

## 2. Create a dedicated replication user

Never reuse an application's regular database user for replication — give
Debezium its own account with only the permissions it needs.

```sql
CREATE USER debezium_user REPLICATION LOGIN PASSWORD 'StrongPassword!123';

GRANT USAGE ON SCHEMA public TO debezium_user;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO debezium_user;

-- Make sure FUTURE tables are covered too, not just current ones
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT SELECT ON TABLES TO debezium_user;
```

---

## 3. Create the publication

A publication is the list of tables Debezium is allowed to see changes for.
Using `FOR ALL TABLES` means new tables are included automatically —
no manual list to keep updating.

```sql
CREATE PUBLICATION debezium_pub FOR ALL TABLES;
```

---

## 4. Create the heartbeat table

```sql
CREATE TABLE debezium_heartbeat (
  id INT PRIMARY KEY DEFAULT 1,
  ts TIMESTAMP WITH TIME ZONE
);

INSERT INTO debezium_heartbeat (id, ts) VALUES (1, now());
```

> **Important detail learned the hard way:** the heartbeat query Debezium
> runs periodically must match this table's structure exactly. See the
> [troubleshooting journal](12-troubleshooting-journal.md#incident-heartbeat-sql-type-mismatch)
> for the exact bug this caused when it didn't.

---

## 5. Verify everything is ready

```sql
-- Must return: logical
SHOW wal_level;

-- Must show debezium_pub
SELECT * FROM pg_publication;

-- Must show debezium_user with rolreplication = true
SELECT rolname, rolreplication FROM pg_roles WHERE rolname = 'debezium_user';

-- Should be empty at this point — the slot gets created automatically
-- when the Debezium connector is registered for the first time
SELECT * FROM pg_replication_slots;
```

---

## Why a replication slot matters (and how to check it later)

Once the Debezium connector is registered, PostgreSQL automatically creates
a **replication slot** — a bookmark that tracks exactly how far Debezium has
read. As long as this slot exists, PostgreSQL will hold onto WAL data that
hasn't been consumed yet, even if Debezium goes offline temporarily.

Check its health any time with:

```sql
SELECT slot_name, active, restart_lsn
FROM pg_replication_slots;
```

```
active = true    → a connector is currently connected and reading
active = false   → no connector currently attached (may be normal,
                    or may mean something crashed — check Debezium logs)
```

If you ever need to remove the pipeline entirely, or start completely
fresh, drop the slot manually:

```sql
SELECT pg_drop_replication_slot('debezium_slot');
```

> **Warning:** don't drop a slot casually while a connector still expects
> it to exist. Doing so while WAL history has moved on is exactly what
> caused one of the incidents in this project — see
> [12 — Troubleshooting Journal](12-troubleshooting-journal.md#incident-debezium-connector-crash-after-nfs-data-loss).

Next: [06 — Consumer App Design](06-consumer-app-design.md)
