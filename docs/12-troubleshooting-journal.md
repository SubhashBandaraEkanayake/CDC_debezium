# 12 — Troubleshooting Journal

This is a chronological record of every real problem hit while building and
running this pipeline — what it looked like, what actually caused it, and
exactly how it got fixed. Nothing here is theoretical; every one of these
happened.

Each entry follows the same shape: **Symptom → Root Cause → Fix → Lesson.**

---

## Incident: PowerShell silently corrupted Python source code

**Symptom**

The consumer container crashed on startup with:

```
KeyError: 'b6cd5b26-a3c2-4494-a857-d0c88a0d4eb4'
```

That string is an Azure Tenant ID — not something that should ever appear
as a literal string inside `consumer.py`.

**Root cause**

The file had been written to disk using PowerShell's double-quoted
here-string syntax: `@"..."@`. PowerShell **expands `$variables` inside
double-quoted here-strings** — and it doesn't know the difference between
its own variables and Python code that merely *looks* similar, like
`os.environ["AZURE_TENANT_ID"]`. The actual environment variable *name*
got replaced with a GUID somewhere in the editing history, and the file was
saved that way without anyone noticing.

**Fix**

Rewrote the file using PowerShell's **single-quoted** here-string
(`@'...'@`), which is always treated as completely literal text — nothing
inside it is ever expanded, no matter what it looks like. For extra safety,
piped that literal text directly into `python3`, so Python was the only
thing ever interpreting it as code:

```powershell
@'
with open("consumer.py", "w") as f:
    f.write(r"""...(python source)...""")
'@ | python3
```

Also added a verification step that greps the resulting file for anything
matching a GUID pattern, to catch this class of bug before it ever reaches
a deployment again:

```powershell
python3 -c "
import re
for fn in ['consumer.py', 'writer.py']:
    with open(fn) as f:
        content = f.read()
    guids = re.findall(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', content)
    print(f'OK {fn}' if not guids else f'ERROR {fn}: {guids}')
"
```

**Lesson**

When a shell is being used purely to *deliver* code written in another
language, treat it as a dumb pipe. Single-quoted here-strings in
PowerShell, or piping to the target interpreter directly, avoids an entire
category of "my code looked right but got silently mangled" bugs.

---

## Incident: NFS volume mount silently dropped

**Symptom**

The Container App, which used to start and stop in under a minute, started
taking 10–30 minutes for both operations. All container logs looked
individually healthy — nothing was crash-looping, nothing showed obvious
errors.

**Root cause**

An earlier JSON edit to the Container App's configuration had, without
anyone intending it, dropped the `volumeMounts` entries from the Kafka and
Prometheus containers — while leaving the `volumes` definition itself
intact at the app level. The Azure Portal actually surfaces this as a
visible warning:

```
"The following volumes have no associated mounts in this
 revision's containers: kafka-storage"
```

Because the mount was gone, Kafka was writing to **ephemeral,
container-local storage** instead of the durable NFS share. Every restart,
Kafka's data vanished completely — which meant Debezium had to fully
re-snapshot the entire source database from scratch every single time the
app started, which is what made starts so slow. It also meant the
Debezium connector registration itself didn't survive restarts.

**Fix**

Restored the missing `volumeMounts` in the Container App template:

```python
for c in app["properties"]["template"]["containers"]:
    if c["name"] == "kafka":
        c["volumeMounts"] = [
            {"volumeName": "kafka-storage", "mountPath": "/var/lib/kafka/data"}
        ]
    if c["name"] == "prometheus":
        c["volumeMounts"] = [
            {"volumeName": "kafka-storage", "mountPath": "/mnt/nfs"}
        ]
```

Also added a `terminationGracePeriodSeconds: 120` setting, giving Kafka
enough time to flush and cleanly unmount from NFS during shutdown, instead
of being force-killed mid-write — which is what likely caused the mount
configuration to get into a bad state in the first place.

**Lesson**

`volumeMounts` living at the *container* level and `volumes` living at the
*app* level are two separate things that must both be correct — editing
one without checking the other is an easy, easy-to-miss mistake. If a
system suddenly gets much slower to start/stop with no other symptoms,
check whether persistent storage mounts are still actually attached before
assuming anything more exotic.

---

## Incident: Debezium connector crash after NFS data loss

**Symptom**

After fixing the NFS mount issue above, most containers came back healthy
— but Debezium's logs showed:

```
INFO  Stopping down connector   [io.debezium.connector.common.BaseSourceTask]
INFO  Connection gracefully closed   [io.debezium.jdbc.JdbcConnection]
```

The connector had stopped itself, and no data was flowing.

**Root cause**

While Kafka had been running on ephemeral storage (during the mount-loss
period above), its internal **schema history topic**
(`pg-schema-changes`) — which Debezium uses to reconstruct table structure
over time — was lost along with everything else on restart. Meanwhile,
PostgreSQL's replication slot (`debezium_slot`) still remembered an old WAL
position from before that data loss. When Debezium started up, it found a
mismatch between "what my schema history says" and "where the replication
slot says I am" — and it correctly refused to continue rather than risk
processing data incorrectly.

**Fix**

1. Deleted the broken connector registration entirely
2. Dropped the now-stale replication slot on PostgreSQL:
   ```sql
   SELECT pg_drop_replication_slot('debezium_slot');
   ```
3. Confirmed the heartbeat table and publication were still intact
4. Re-registered the connector fresh — this triggers a brand new initial
   snapshot, rebuilding both the schema history and the slot from scratch,
   consistently with each other

**Lesson**

A replication slot and a schema history topic are a matched pair — if one
of them loses data independently of the other, the safe move is to reset
both together and let Debezium re-snapshot, rather than trying to patch
just one side back into sync.

---

## Incident: Heartbeat SQL type mismatch

**Symptom**

Buried in connector error logs, a SQL type error referencing the
heartbeat table.

**Root cause**

The `heartbeat.action.query` setting was originally written as:

```sql
INSERT INTO debezium_heartbeat VALUES (now())
```

This only supplies one value (a timestamp) into a table that has **two**
columns (`id`, an integer primary key, and `ts`, a timestamp). PostgreSQL
tried to insert the timestamp into the first column (`id`, an integer) and
correctly rejected it as a type mismatch.

**Fix**

Corrected the query to supply both columns explicitly, and to use an
upsert so it works whether or not the row already exists:

```sql
INSERT INTO debezium_heartbeat (id, ts)
VALUES (1, now())
ON CONFLICT (id) DO UPDATE SET ts = now()
```

**Lesson**

When copying example connector configs from documentation, double check
that example SQL actually matches your own table's exact column
definitions — a heartbeat table with a different shape than the example
will fail in a way that's easy to overlook amid other log noise.

---

## Incident: `confluent-kafka` doesn't accept `pattern=` for topic subscription

**Symptom**

```
TypeError: ... unexpected keyword argument 'pattern'
```

**Root cause**

Some Kafka client libraries accept a `pattern=` keyword argument for regex
topic subscriptions. The Python `confluent-kafka` library does not — it
expects the regex to simply be the first (and only) item in the list passed
to `subscribe()`, prefixed with `^`.

**Fix**

```python
# Wrong
consumer.subscribe(pattern=my_regex)

# Right
consumer.subscribe([my_regex])   # regex string starting with ^
```

**Lesson**

Different Kafka client libraries (even across languages, and even between
different Python libraries) have subtly different APIs for the same
concept. Always check the specific library's actual method signature
rather than assuming a pattern from a different client will transfer over.

---

## Incident: Regex lookahead crashed the consumer at the C-library level

**Symptom**

```
cimpl.KafkaException: KafkaError{code=_INVALID_ARG,val=-186,
  str="Failed to set subscription: Local: Invalid argument or configuration"}
```

**Root cause**

A catch-all topic pattern was written using a negative lookahead:

```
^(?!__|connect|dlq|pg-schema).+\..+\..+
```

This is valid Python regex syntax. But `confluent-kafka` doesn't do its own
regex matching in Python — it hands the pattern straight to **librdkafka**,
a C library, which uses a simpler regex engine that does not support
lookahead assertions at all. The pattern silently "compiled" without a
Python-level error, but failed the moment it was actually used against
Kafka.

**Fix**

Rewrote the same intent without lookahead — requiring the topic to start
with a non-underscore character and contain at least two dots, which
matches every real Debezium topic and excludes every Kafka/Connect internal
topic:

```
^[^_].+\..+\..+
```

**Lesson**

When writing regex for a C-library-backed client (common with high
performance Kafka/network libraries), stick to basic, portable regex
features. Test the pattern against the actual library being used, not just
in a Python shell — a pattern that "compiles fine" in Python can still be
rejected at runtime by the underlying engine.

---

## Incident: Redeploying a Container App config always failed on secrets

**Symptom**

```
ContainerAppSecretInvalid: Container app secret(s) with name(s)
'acr-password, onelake-sp-secret' are invalid: value or keyVaultUrl
and identity should be provided.
```

This happened every single time the pull-modify-push deployment pattern
was used, unless specifically remembered.

**Root cause**

Azure's Container App API **never returns secret values** in a GET
response, for security reasons — only the secret *names*. If that GET
response is modified slightly and PUT straight back, the secrets section
contains names with empty values, which Azure correctly rejects.

**Fix**

Every deployment script fetches fresh secret values right before the PUT,
and explicitly re-injects them into the JSON:

```python
app["properties"]["configuration"]["secrets"] = [
    {"name": "acr-password",      "value": fresh_acr_password},
    {"name": "onelake-sp-secret", "value": fresh_sp_secret},
]
```

**Lesson**

Any "pull config, modify, push back" pattern against an API that redacts
secrets on read needs to treat secret injection as a **mandatory step on
every single deployment**, not a one-time setup task.

---

## Incident: ARM template `dependsOn` couldn't reference an inline subnet

**Symptom**

```
InvalidTemplate: The resource
'Microsoft.Network/virtualNetworks/cdc-vnet/subnets/aca-subnet'
is not defined in the template.
```

**Root cause**

The subnet was defined **inline**, nested inside the Virtual Network
resource's own `properties.subnets` array — not as its own separate
top-level resource block. ARM's `dependsOn` can only point at resources
that exist as standalone entries in the template; it can't "see" something
that only exists nested inside another resource's properties, even though
the resource ID is perfectly valid and would resolve correctly once
deployed.

**Fix**

Changed the dependency to point at the **parent VNet resource** instead of
the subnet directly. Since the subnet is created as part of the VNet's own
deployment, depending on the VNet achieves the same ordering guarantee:

```json
"dependsOn": [
  "[resourceId('Microsoft.Network/virtualNetworks', parameters('vnetName'))]"
]
```

**Lesson**

In ARM templates, `dependsOn` needs a real, standalone resource
declaration — not just any syntactically valid resource ID. When a
sub-resource (subnet, container, etc.) is defined inline inside its
parent, depend on the parent instead.

---

## Incident: Cross-subscription ACR image import got a 401

**Symptom**

```
UNAUTHORIZED: authentication required
```

...while running `az acr import` to copy an image from one Azure
Container Registry to another, even though both registries were in the
same Microsoft Entra tenant and the user was logged in.

**Root cause**

Even within the same tenant, subscription-level (or portal-session) access
doesn't always cleanly cascade into the specific permission needed for one
registry to read from another during a cross-registry import operation.

**Fix**

Supplied the source registry's own admin credentials explicitly, bypassing
the AAD permission question entirely:

```bash
OLD_ACR_PASSWORD=$(az acr credential show \
  --name <source-registry> --query "passwords[0].value" -o tsv)

az acr import \
  --name <destination-registry> \
  --source <source-registry>.azurecr.io/cdc-consumer:1.0.10 \
  --image cdc-consumer:1.0.10 \
  --username <source-registry> \
  --password "$OLD_ACR_PASSWORD"
```

**Lesson**

Same-tenant doesn't always mean zero-friction for cross-resource
operations. When an AAD-based operation between two resources fails
unexpectedly, falling back to resource-specific admin credentials is a
reliable way to sidestep permission propagation issues.

---

## Incident: Terraform tried to create a resource group that already existed

**Symptom**

```
A resource with the ID ".../resourceGroups/debezium-rg" already exists —
to be managed via Terraform this resource needs to be imported into the State.
```

**Root cause**

A resource group with a leftover/reused name already existed in the target
subscription from earlier experimentation, but Terraform's state file had
no record of it (since Terraform had never created it).

**Fix**

Two valid options exist in this situation:

```bash
# Option A — adopt the existing resource group into Terraform's state
terraform import azurerm_resource_group.cdc \
  /subscriptions/<sub-id>/resourceGroups/debezium-rg

# Option B — simply use a different, fresh name and let Terraform
# create a brand new resource group with no history to worry about
```

Option B was chosen here — simpler, and avoided inheriting any unknown
existing state inside that resource group.

**Lesson**

Terraform refuses to silently adopt resources it didn't create — this is
a safety feature, not a bug. `terraform import` exists exactly for this
situation, but when there's no strong reason to reuse the exact existing
resource, using a fresh name is often the lower-risk path.

---

## Incident: Terraform provider didn't yet support a real Azure feature

**Symptom**

```
Error: Unsupported argument
An argument named "termination_grace_period_seconds" is not expected here.
```

**Root cause**

This argument is a genuine, documented Azure Container Apps feature — but
the specific `azurerm` Terraform provider version installed (`3.117.1`)
hadn't yet added support for it at the `template` block level; that support
landed in a later `4.x` release.

**Fix**

Rather than force an upgrade to a newer major provider version mid-project
(which carries its own risk of unrelated breaking changes), the field was
simply left out of the Terraform config, and set once via a direct REST
API call after the initial `terraform apply` completed. This field is then
invisible to `terraform plan` going forward — no diff, no conflict — since
it's simply outside what that provider version's schema tracks.

**Lesson**

Infrastructure-as-code providers routinely lag behind the cloud platform's
own API surface, especially for newly added fields. A mixed approach —
Terraform for the bulk of the resources, a targeted API call for the one
unsupported field — is a normal, low-risk pattern. It doesn't mean
Terraform is the wrong choice overall.

---

## Incident: Windows `curl` is not curl

**Symptom**

```
Invoke-WebRequest : Cannot bind parameter 'Headers'. Cannot convert the
"Authorization: Bearer ey..." value of type "System.String" to type
"System.Collections.IDictionary".
```

**Root cause**

On Windows PowerShell, `curl` is aliased to `Invoke-WebRequest`, a
completely different command with different flag syntax (`-Headers` needs
a dictionary, not a raw string). Any script written for real `curl` fails
immediately when run this way.

**Fix**

Explicitly call `curl.exe` (with the extension), which bypasses
PowerShell's alias and invokes the actual `curl` binary:

```powershell
curl.exe -X GET "https://..." -H "Authorization: Bearer $TOKEN"
```

**Lesson**

Scripts written and tested in a Linux-based shell (like Azure Cloud Shell)
are not automatically portable to local Windows PowerShell, even though
many commands share the same name. When moving a workflow from Cloud Shell
to a local machine, check for this class of aliasing conflict early.

---

## Incident: A NAT Gateway's static IP didn't fix cross-tenant connectivity

**Symptom**

After setting up a NAT Gateway to get one fixed outbound IP, and
whitelisting that IP on a second source database's firewall, connections
still timed out:

```
* ipv4 connect timeout after 4990ms, move on!
* Failed to connect ... after 5003 ms: Timeout was reached
```

**Root cause**

The NAT Gateway solved a real, separate problem (Container Apps normally
egress through a large, unpredictable pool of rotating IPs, making
firewall whitelisting unreliable). But it turned out the target database
had **public access disabled entirely** — it was only reachable through
private cross-tenant VNet peering. No firewall rule, on any IP, was ever
going to work against a database with public access turned off at the
platform level.

**Fix**

Abandoned the public-internet approach entirely. Instead, a **Private
Endpoint** was created inside an already-peered VNet that had trusted,
private connectivity to the target database's tenant — routing traffic
entirely over private networking instead of the public internet. Full
details in [15 — Cross-Tenant Networking](15-cross-tenant-networking.md).

**Lesson**

Before investing in firewall/IP-based solutions, confirm the target
resource actually has public access enabled at all. A `curl` connection
timeout (as opposed to an immediate "connection refused") is a strong signal
worth checking — it can indicate the network path doesn't exist at all
rather than merely being blocked by a rule.

---

## General patterns across these incidents

Looking back across all of them, a few repeated lessons stand out:

1. **Silent partial failures are the most dangerous kind.** The NFS mount
   loss, the heartbeat SQL, the regex lookahead — none of these threw an
   error at the moment they were introduced. They surfaced much later, in
   a different container, as a confusing symptom. Verifying configuration
   changes immediately, rather than assuming they worked, would have
   caught most of these early.

2. **Cross-tool boundaries (shell → code, Python → C library, one cloud
   API version → another) are where subtle bugs live.** Several incidents
   above happened exactly at a boundary between two systems that each
   correctly followed their own rules, but disagreed about what was valid.

3. **When something used to be fast/simple and suddenly isn't, look for
   what changed in infrastructure, not application logic first.** The
   slow start/stop problem felt like it should be a Kafka tuning issue —
   it was actually a dropped volume mount.

Next: [13 — Subscription Migration](13-subscription-migration.md)
