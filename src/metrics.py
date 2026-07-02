"""
metrics.py — Prometheus metrics exposed by the consumer application.

Served on port 8000 (see start_metrics_server below), scraped by
Prometheus every 15 seconds per docs/09-monitoring.md.
"""

from prometheus_client import start_http_server, Counter, Histogram

MESSAGES_CONSUMED = Counter(
    "cdc_messages_consumed_total",
    "CDC events read from Kafka",
    ["topic", "op", "table"],
)

MESSAGES_FAILED = Counter(
    "cdc_messages_failed_total",
    "CDC events that failed to parse and were sent to the DLQ",
    ["topic", "reason"],
)

LANDING_WRITES = Counter(
    "cdc_landing_writes_total",
    "Rows appended to landing tables",
    ["table"],
)

CURRENT_WRITES = Counter(
    "cdc_current_writes_total",
    "Rows merged into current mirror tables",
    ["table", "op"],
)

FLUSH_DURATION = Histogram(
    "cdc_flush_duration_seconds",
    "Time taken to flush a buffer to the Lakehouse",
)

BATCH_SIZE_OBS = Histogram(
    "cdc_batch_size",
    "Number of events in each flushed batch",
    buckets=(10, 50, 100, 250, 500, 1000, 2500, 5000),
)

ONELAKE_ERRORS = Counter(
    "cdc_onelake_errors_total",
    "Errors writing to OneLake/Fabric",
    ["error_type", "table"],
)

TOKEN_REFRESHES = Counter(
    "cdc_token_refreshes_total",
    "OAuth token refresh events",
    ["reason"],
)


def start_metrics_server(port):
    start_http_server(port)
