# 07 — Build & Deploy

How the consumer's Docker image gets built and how the running Container
App gets updated. Every deployment in this project followed the same
repeatable pattern.

---

## Building the image with ACR Tasks

No local Docker installation needed — Azure Container Registry can build the
image remotely from source files you upload to it.

```bash
cd cdc-consumer/         # folder containing Dockerfile + src files

az acr build \
  --registry newcdcdebeziumacr \
  --image cdc-consumer:1.0.11 \
  --resource-group debezium-rg \
  .
```

Verify the build succeeded and the tag exists:

```bash
az acr repository show-tags \
  --name newcdcdebeziumacr \
  --repository cdc-consumer -o table
```

---

## The Dockerfile

```dockerfile
FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    librdkafka-dev build-essential curl \
  && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py ./

EXPOSE 8000 8001
CMD ["python", "consumer.py"]
```

`librdkafka-dev` is required because `confluent-kafka` (the Python Kafka
client used here) is a wrapper around the C library `librdkafka` — without
this system package, the Python package won't even install correctly.

---

## Layered rebuilds — only changing one or two files

Rebuilding all source files every time is wasteful when only `writer.py` or
`consumer.py` actually changed. A minimal Dockerfile can build directly on
top of a previous known-good image:

```dockerfile
FROM newcdcdebeziumacr.azurecr.io/cdc-consumer:1.0.6
COPY writer.py /app/writer.py
COPY consumer.py /app/consumer.py
```

```bash
az acr build \
  --registry newcdcdebeziumacr \
  --image cdc-consumer:1.0.10 \
  --no-cache \
  --resource-group debezium-rg \
  .
```

---

## Deploying an updated image — the pull/modify/push pattern

Azure Container Apps doesn't have a single "just change the image tag"
command that also lets you touch other fields safely at the same time,
so every deployment in this project used the same reliable pattern:

```
1. Get a fresh access token
2. Pull the CURRENT live configuration (GET)
3. Get fresh credentials (ACR password, Service Principal secret)
4. Modify only what needs to change, in the downloaded JSON
5. Push the updated configuration back (PUT)
6. Wait ~3 minutes for the new revision to become active
7. Check logs to confirm it's healthy
```

```bash
TOKEN=$(az account get-access-token --query accessToken -o tsv)
SUB="<subscription-id>"
RG="debezium-rg"
APP="cdc-app-final"

# Step 2 — pull current config
curl -X GET \
  "https://management.azure.com/subscriptions/$SUB/resourceGroups/$RG/providers/Microsoft.App/containerApps/$APP?api-version=2024-03-01" \
  -H "Authorization: Bearer $TOKEN" -o app-current.json

# Step 3 — fresh credentials
ACR_PASSWORD=$(az acr credential show \
  --name newcdcdebeziumacr --query "passwords[0].value" -o tsv)
SP_SECRET=$(az ad app credential reset \
  --id <sp-app-id> --display-name "cdc-secret-update" \
  --query password -o tsv)
```

```python
# Step 4 — modify with Python (not a shell one-liner — see the
# "why Python, not shell string editing" note below)
import json

with open("app-current.json") as f:
    app = json.load(f)

# Azure never returns secret VALUES on a GET — only the names.
# They must always be re-supplied on every PUT, or the deployment
# is rejected with "secret value or keyVaultUrl must be provided".
app["properties"]["configuration"]["secrets"] = [
    {"name": "acr-password",      "value": "<ACR_PASSWORD>"},
    {"name": "onelake-sp-secret", "value": "<SP_SECRET>"},
]

for c in app["properties"]["template"]["containers"]:
    if c["name"] == "cdc-consumer":
        c["image"] = "newcdcdebeziumacr.azurecr.io/cdc-consumer:1.0.11"

with open("app-current.json", "w") as f:
    json.dump(app, f, indent=2)
```

```bash
# Step 5 — push it back
curl -X PUT \
  "https://management.azure.com/subscriptions/$SUB/resourceGroups/$RG/providers/Microsoft.App/containerApps/$APP?api-version=2024-03-01" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d @app-current.json
```

```bash
# Step 6 — wait, then step 7 — verify
sleep 180

az containerapp logs show \
  --name $APP --resource-group $RG \
  --container cdc-consumer --tail 20
```

---

## Why Python, not shell string substitution, for editing the JSON

This deserves its own explanation because it caused a real, repeated bug.

PowerShell's `@"..."@` (double-quoted here-string) **expands `$variables`
inside it** — including things that only *look* like variables, such as
Python dictionary access syntax `os.environ["AZURE_TENANT_ID"]`. PowerShell
would silently replace text that happened to match its own variable syntax,
turning correct Python source code into broken code with GUIDs pasted where
environment variable names used to be.

```powershell
# DANGEROUS — PowerShell expands anything that looks like a variable
@"
tenant = os.environ["AZURE_TENANT_ID"]
"@ | Out-File consumer.py

# SAFE — single-quoted here-string is 100% literal text, no expansion
@'
tenant = os.environ["AZURE_TENANT_ID"]
'@ | Out-File consumer.py
```

The safest pattern found: pipe literal, single-quoted text straight into
`python3` itself, so Python — not the shell — is the only thing ever
parsing the code:

```powershell
@'
with open("consumer.py", "w") as f:
    f.write(r"""...(actual python source here)...""")
'@ | python3
```

**Lesson:** any time you're using a shell to write out *code for another
language*, treat the shell as a dumb pipe. Never let it interpret anything.

---

## Ingress port switching

Only one container's port can be exposed to the internet at a time through
the Container App's ingress. This pipeline needed to reach two different
containers at different times (Grafana normally, Debezium's REST API when
managing connectors), so switching ports became a routine operation:

```python
import json

with open("app-current.json") as f:
    app = json.load(f)

app["properties"]["configuration"]["ingress"]["targetPort"] = 8083  # Debezium
# or: 3000 for Grafana
# or: 8000 for raw consumer metrics

with open("app-current.json", "w") as f:
    json.dump(app, f, indent=2)
```

Then PUT it back using the same pattern as above.

Next: [08 — Debezium Connector](08-debezium-connector.md)
