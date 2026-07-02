# 14 — Multi-Source Connectors

At first, this pipeline had exactly one Debezium connector, watching exactly
one PostgreSQL database. Adding a second database (referred to here as
`xbroaker`) exposed a real design flaw — and fixing it properly turned into
a small but important redesign. This page walks through both the problem
and the fix.

---

## The naive approach, and why it breaks

The first instinct when adding a second database is: just register a
second Debezium connector, and add its topics to the consumer's
subscription list. That's necessary, but not sufficient — because the
**original consumer's internal design assumed only one database would ever
exist.**

Two specific assumptions broke:

**1. Buffers were keyed by table name alone**

```python
# If two databases both have a table called "employees",
# their events land in the exact same in-memory buffer
landing_buffers.setdefault(table_name, [])
```

**2. Lakehouse paths were built from schema name alone, not database name**

```python
# Both databases' "employees" table write to the SAME path
path = f"{base}/raw_{schema}/{table_name}_landing"
```

With two databases that happen to share a table name (which is common —
`employees`, `orders`, `customers` are generic names many systems use),
this results in silent data corruption: one database's rows overwrite the
other's in both the in-memory buffer and the final Lakehouse table.

There was a third, smaller problem too: the Kafka topic subscription
pattern was hardcoded to match only the first database's topic prefix
(`^pg\..*`). Adding a new connector with a different prefix (`xb`) meant
manually editing this pattern and redeploying the consumer — every single
time a new database was added.

---

## The fix — make identity come from the data, not from configuration

The redesign follows one guiding principle: **nothing about a specific
database should be hardcoded into the consumer.** Every piece of identity
the consumer needs should be readable directly from the Debezium event
itself.

### Fix 1 — buffer key = full Kafka topic name

Every Kafka topic name is already guaranteed unique — Debezium builds it as
`<prefix>.<database>.<schema>.<table>`. Two different databases' `employees`
tables end up as two different topic names
(`pg.mydb.public.employees` vs. `xb.xbroaker.public.employees`), so keying
buffers by topic name instead of table name alone eliminates the collision
completely, for free:

```python
landing_buffers.setdefault(topic, [])
current_buffers.setdefault(topic, [])
```

### Fix 2 — Lakehouse paths built from the event's own source metadata

Every Debezium event already carries `_src_db`, `_src_schema`, and
`_src_table` inside it. The path-building logic was changed to use all
three, instead of assuming there's only ever one database:

```python
def _landing_path(self, row):
    db     = _safe(row.get("_src_db"))
    schema = _safe(row.get("_src_schema"))
    table  = _safe(row.get("_src_table"))
    return f"{self._base}/raw_{db}_{schema}/{table}_landing"

def _current_path(self, row):
    db    = _safe(row.get("_src_db"))
    table = _safe(row.get("_src_table"))
    return f"{self._base}/live_mirrors/{db}_{table}_current"
```

Now two databases with an identically-named table land in genuinely
different places:

```
raw_mydb_public/employees_landing
raw_xbroaker_public/employees_landing        ← no collision

live_mirrors/mydb_employees_current
live_mirrors/xbroaker_employees_current       ← no collision
```

### Fix 3 — a catch-all subscription pattern that never needs editing again

```python
TOPICS_ENV = os.environ.get(
    "KAFKA_TOPICS",
    "^[^_].+\\..+\\..+"
)
```

This matches the shape of any Debezium topic (starts with a real character,
has at least two dots) while excluding Kafka/Connect's own internal topics
(which start with `_` or have no dots at all). Whether there's 1 connector
or 10, this pattern never needs to change.

> The first version of this pattern used a negative lookahead
> (`(?!__|connect|...)`), which crashed the consumer at startup — see the
> [troubleshooting journal](12-troubleshooting-journal.md#incident-regex-lookahead-crashed-the-consumer-at-the-c-library-level)
> for exactly why, and why the simpler pattern above was used instead.

---

## What adding a database looks like now

With all three fixes in place, adding a new source database is reduced to
exactly one step: **register a new Debezium connector.** Nothing else.

```mermaid
sequenceDiagram
    participant Admin
    participant Debezium
    participant Kafka
    participant Consumer as CDC Consumer (already running)
    participant Fabric

    Admin->>Debezium: POST /connectors (new database config)
    Debezium->>Kafka: creates new topics automatically
    Note over Consumer: catch-all pattern already matches<br/>new topics within 30 seconds
    Kafka->>Consumer: new events start arriving
    Consumer->>Fabric: writes to auto-derived, unique paths
    Note over Consumer: zero code changes,<br/>zero redeployment
```

```
Before this redesign:
  Add connector → edit KAFKA_TOPICS → rebuild image → redeploy → verify

After this redesign:
  Add connector → done
```

---

## Verifying a new connector's data is landing correctly

```bash
# Confirm the new connector is running
curl https://<app-url>/connectors/xbroaker-cdc-all-tables/status

# Watch the consumer logs — should show writes from BOTH databases
az containerapp logs show \
  --name cdc-app-final --resource-group <rg> \
  --container cdc-consumer --tail 20

# Expected — two different path prefixes appearing:
# LANDING: 500 rows -> raw_mydb_public/employees_landing
# LANDING: 40  rows -> raw_xbroaker_public/orders_landing
```

Next: [15 — Cross-Tenant Networking](15-cross-tenant-networking.md)
