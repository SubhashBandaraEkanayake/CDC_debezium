# 09 — Monitoring

Prometheus scrapes metrics from the consumer application; Grafana turns
those metrics into a dashboard. Both run as containers inside the same
Container App.

---

## Prometheus configuration

Prometheus reads its config from a file (`prometheus.yml`) stored on the
same NFS share Kafka uses. This is what keeps the config alive across
container restarts.

```yaml
global:
  scrape_interval: 15s

scrape_configs:
  - job_name: cdc-consumer
    static_configs:
      - targets: ["localhost:8000"]
```

Uploading it to the NFS share:

```bash
az storage file upload \
  --account-name cdcstoragenfs2 \
  --account-key $STORAGE_KEY \
  --share-name kafka-data \
  --source prometheus.yml \
  --path prometheus.yml
```

Prometheus is started with:

```
--config.file=/mnt/nfs/prometheus.yml
--storage.tsdb.path=/prometheus
--storage.tsdb.retention.time=7d
--web.enable-lifecycle
```

---

## Metrics the consumer exposes

The consumer app runs a small metrics server on port 8000, using the
`prometheus-client` Python library. Metrics defined:

| Metric | Type | Purpose |
|---|---|---|
| `cdc_messages_consumed_total` | Counter | Events read from Kafka (labeled: topic, operation, table) |
| `cdc_messages_failed_total` | Counter | Events sent to the dead letter queue |
| `cdc_landing_writes_total` | Counter | Rows appended to landing tables |
| `cdc_current_writes_total` | Counter | Rows merged into current tables (labeled by operation type) |
| `cdc_flush_duration_seconds` | Histogram | How long each flush takes |
| `cdc_batch_size` | Histogram | Events per flush batch |
| `cdc_onelake_errors_total` | Counter | Write failures to Fabric, by error type |
| `cdc_token_refreshes_total` | Counter | OAuth token refresh count, by reason |

---

## Grafana dashboard — recommended panels

Grafana connects to Prometheus at `http://localhost:9090` as its data
source. Suggested panels and their queries:

| Panel | Query | Chart type |
|---|---|---|
| Events per second | `rate(cdc_messages_consumed_total[1m])` | Time series |
| Total events processed | `sum(cdc_messages_consumed_total)` | Stat |
| Landing writes/sec | `rate(cdc_landing_writes_total[1m])` | Time series |
| Current table operations/sec | `rate(cdc_current_writes_total[1m])` | Time series |
| Fabric write errors | `sum(cdc_onelake_errors_total)` | Stat (alert if > 0) |
| Flush latency (95th percentile) | `histogram_quantile(0.95, rate(cdc_flush_duration_seconds_bucket[5m]))` | Gauge |
| Average batch size | `rate(cdc_batch_size_sum[5m]) / rate(cdc_batch_size_count[5m])` | Stat |
| Dead letter queue size | `sum(cdc_messages_failed_total)` | Stat (alert if > 0) |
| Token refreshes | `sum(cdc_token_refreshes_total) by (reason)` | Bar chart |
| Events by source table | `sum(cdc_messages_consumed_total) by (table)` | Pie chart |

Grafana was configured with anonymous read access enabled — appropriate
for an internal monitoring dashboard, not something exposed publicly:

```
GF_AUTH_ANONYMOUS_ENABLED=true
GF_AUTH_ANONYMOUS_ORG_ROLE=Admin
GF_AUTH_DISABLE_LOGIN_FORM=true
```

---

## What healthy logs look like, container by container

Useful reference for quickly telling "everything is fine" from "something
is wrong" when reading logs:

```
kafka             "KafkaServer id=1 started"
                  Hourly: "Creating new KRaft snapshot file" (normal)

debezium          "Kafka Connect started"
                  Every ~10 min if idle: "Rebootstrapping..." (normal when
                  no connector is registered — stops once one is added)
                  Hourly: "Session key updated" (healthy Connect cluster)

schema-registry   "started in X.Xs. Listening on: http://0.0.0.0:8081"

cdc-consumer      "Writer ready..."
                  "Subscribed to: [...]"
                  Then, when data flows: "LANDING: N rows -> ..."
                                          "CURRENT: insert/upsert N rows -> ..."

prometheus        "Loading configuration file" filename=/mnt/nfs/prometheus.yml
                  "Server is ready to receive web requests"

grafana           "HTTP Server Listen" address=[::]:3000
```

Next: [10 — Lakehouse Design](10-lakehouse-design.md)
