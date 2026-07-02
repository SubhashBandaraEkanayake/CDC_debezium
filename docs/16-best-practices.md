# 16 — Best Practices

Everything below is a lesson pulled from something that actually happened
in this project — most tie back to a specific incident in the
[troubleshooting journal](12-troubleshooting-journal.md). This page exists
so the *conclusions* are easy to find without re-reading every story.

---

## Design principles

**Let identity come from the data, not from configuration.**
The biggest structural improvement in this project was moving from "the
consumer knows about database X" to "the consumer reads which database
every event came from, from the event itself." This is what allowed adding
new source databases with zero code changes. Whenever you're tempted to
hardcode a database name, schema name, or table name into application
logic, ask whether that value is already present in the data you're
processing.

**Keep raw and clean data separate, always.**
The landing/current two-table pattern (raw JSON forever, clean mirror
table for actual use) meant that when something went wrong, the full
history was always there to replay from. Never build a pipeline that only
keeps the "clean" version — you lose the ability to debug or reconstruct
anything.

**Auto-detect what you can, rather than configure it.**
Primary keys, new tables, new columns — all detected automatically from
Debezium's own messages, rather than maintained in a config file somewhere.
Config files get out of sync with reality; data doesn't.

---

## Operational practices

**Verify configuration changes immediately, not eventually.**
Several incidents (the dropped volume mount, especially) went unnoticed for
some time because nothing failed loudly the moment the mistake was made —
it only surfaced later, in a different container, as a confusing
performance problem. After any infrastructure change, check the specific
thing you changed actually took effect, right away.

**Treat "used to be fast, now it's slow" as an infrastructure question
first.** It's tempting to assume application-level tuning is the answer.
In this project, a container startup slowdown that looked like it needed
Kafka tuning was actually a dropped storage mount.

**A connection timeout and a connection refusal are different signals.**
A timeout often means "there's no path here at all" (firewall dropping
silently, or no route existing). A refusal usually means "there's a path,
but something is actively saying no." This distinction saved real time
more than once — see the NAT Gateway story in
[15 — Cross-Tenant Networking](15-cross-tenant-networking.md).

**Give containers a real grace period to shut down.**
The default termination window in Container Apps is short. Kafka needs
real time to flush and cleanly unmount from persistent storage — an
insufficient grace period was directly implicated in a storage corruption
incident. 120 seconds worked reliably here.

---

## Working with shells and multiple languages

**Never let a shell silently interpret code meant for another language.**
PowerShell's double-quoted here-strings expand `$variables` — including
text that only *coincidentally* looks like a PowerShell variable, such as
Python's `os.environ["SOME_NAME"]`. Use single-quoted here-strings
(`@'...'@`) for anything that must remain completely literal, and consider
piping straight into the target interpreter so it's the only thing ever
parsing that text as code.

**`curl` is not always `curl`.**
On Windows PowerShell, `curl` is aliased to `Invoke-WebRequest`, which has
an entirely different flag syntax. Use `curl.exe` explicitly when a script
needs the real thing.

**Test regex against the actual library, not just "regex in general."**
A pattern using lookahead worked fine when tested casually, but crashed
once actually handed to `confluent-kafka`, because that library delegates
to a C library (`librdkafka`) with a simpler regex engine underneath.
Advanced regex features are not universally supported — verify against the
specific consuming library.

---

## Working with Azure specifically

**APIs that redact secrets on read require re-injecting them on every
write.** Any "GET the config, modify it, PUT it back" pattern against
Azure's Container Apps API needs to treat secret values as something that
must be freshly supplied every single time — they are never returned by a
GET, by design.

**`dependsOn` in ARM templates needs a real, standalone resource — not
just a valid resource ID.** A sub-resource declared inline (like a subnet
nested inside a VNet's own properties) can't be depended on directly; depend
on its parent resource instead.

**Same tenant does not always mean zero-friction between resources.**
A cross-registry image import failed with a 401 even though both
registries were in the same tenant and the same subscription's login was
already active. Falling back to resource-specific admin credentials
sidesteps this reliably.

**IaC providers lag behind the platform's own API.** When Terraform (or
any provider) doesn't yet support a field you know the underlying platform
supports, don't force an unplanned major-version upgrade under time
pressure — set that one field via a direct API call instead, and let the
rest of your infrastructure stay on Terraform.

**Not everything that "supports move" actually applies to your resources.**
Azure's native cross-subscription resource move doesn't cover every
resource type — Container Apps Environments and Container Apps are
explicit exceptions. Check the specific resource types you depend on
before planning a migration around this feature.

---

## A short checklist for anyone building something similar

```
Before you start:
  [ ] Confirm wal_level=logical is enabled on the source database
  [ ] Create a dedicated replication user — never reuse an app's own user
  [ ] Use FOR ALL TABLES publications so new tables are covered automatically
  [ ] Plan persistent storage for Kafka from day one — don't discover
      the need for it after a data-loss incident

While building:
  [ ] Derive identity (database, schema, table) from event metadata,
      never from hardcoded config
  [ ] Keep a raw/append-only layer separate from any "clean" mirror table
  [ ] Auto-detect primary keys from the CDC tool's own message keys
  [ ] Give containers a real shutdown grace period
  [ ] Verify every infrastructure change immediately after making it

Before going to production:
  [ ] Set up monitoring (metrics + dashboard) before you need it during
      an incident, not after
  [ ] Document your replication slot names and what they're for —
      future-you will need to know which slot belongs to which connector
  [ ] Have a real plan for schema evolution — don't assume the source
      schema will stay static
  [ ] Test what happens when a connector crashes and needs re-registering
      — know the recovery steps before you need them under pressure
```

---

This closes out the documentation set. Return to [README.md](../README.md)
for the full index, or [12 — Troubleshooting Journal](12-troubleshooting-journal.md)
for the detailed incident write-ups these lessons were drawn from.
