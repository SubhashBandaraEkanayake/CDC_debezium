"""
consumer.py — Main entry point for the CDC pipeline's consumer application.

Reads change events from Kafka (as produced by Debezium), buffers them per
Kafka topic, and periodically flushes those buffers into the Fabric
Lakehouse via writer.py.

Design principle: this file makes NO assumptions about which or how many
source databases exist. Everything needed — topic matching, buffer
separation, primary key detection — is derived automatically, so adding
a new Debezium connector never requires touching this file or redeploying
the image. See docs/14-multi-source-connectors.md for the full story of
why this matters.
"""

import os
import json
import logging
import signal
import time
from datetime import datetime, timezone

from confluent_kafka import Consumer

from metrics import start_metrics_server, MESSAGES_CONSUMED, MESSAGES_FAILED
from health import start_health_server, set_ready, set_live
from dlq import DLQProducer
from schema import SchemaRegistry
from writer import OneLakeWriter

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s"
)
log = logging.getLogger(__name__)

BOOTSTRAP   = os.environ["KAFKA_BOOTSTRAP"]
GROUP_ID    = os.environ.get("KAFKA_GROUP_ID",         "cdc-onelake-writer")
BATCH_SIZE  = int(os.environ.get("BATCH_SIZE",         "500"))
FLUSH_SECS  = int(os.environ.get("FLUSH_INTERVAL_SEC", "60"))
MAX_RETRIES = int(os.environ.get("MAX_RETRIES",        "5"))

# Catches any Debezium-style topic (prefix.database.schema.table)
# automatically, while excluding Kafka/Connect's own internal topics.
# Adding a new connector NEVER requires changing this or redeploying —
# see docs/12-troubleshooting-journal.md for why this can't use a
# negative-lookahead regex (confluent-kafka's underlying C library,
# librdkafka, doesn't support that regex feature).
TOPICS_ENV = os.environ.get(
    "KAFKA_TOPICS",
    "^[^_].+\\..+\\..+"
)


def _extract_pk_fields(key_bytes, data_row):
    """
    Debezium's Kafka message KEY always contains just the primary key
    column(s) of the source row. Reading it directly means this consumer
    never needs to be told a table's primary key in advance — it works
    automatically for single-column keys, composite keys, and any table
    that appears in the future.
    """
    if key_bytes:
        try:
            key = json.loads(key_bytes)
            pk_data = key.get("payload", key)
            if isinstance(pk_data, dict) and pk_data:
                return list(pk_data.keys())
        except Exception:
            pass
    if data_row:
        return [list(data_row.keys())[0]]
    return ["id"]


def parse(raw, key_bytes=None):
    """
    Splits one raw Debezium Kafka message into:
      - landing_row: the full raw event + CDC metadata (kept forever)
      - current_row: just the actual source columns (used for MERGE)
      - op: the operation code (c/u/d/r)
      - pk_fields: the auto-detected primary key column(s)
    """
    try:
        msg     = json.loads(raw)
        payload = msg.get("payload", msg)
        schema  = msg.get("schema", {})
        src     = payload.get("source", {})
        op      = payload.get("op")

        data_row = payload.get("after") if op != "d" else payload.get("before")
        if not data_row:
            return None, None, "empty_payload", []

        now       = datetime.now(timezone.utc)
        src_ts    = src.get("ts_ms")
        change_dt = (
            datetime.fromtimestamp(src_ts / 1000, tz=timezone.utc)
            if src_ts else now
        )

        landing_row = {
            "_schema":         json.dumps(schema),
            "_payload":        json.dumps(payload),
            "_src_db":         src.get("db"),
            "_src_schema":     src.get("schema"),
            "_src_table":      src.get("table"),
            "_src_lsn":        src.get("lsn"),
            "_src_txid":       src.get("txId"),
            "_src_ts_ms":      src.get("ts_ms"),
            "_cdc_snapshot":   str(src.get("snapshot", "false")),
            "_cdc_op_raw":     op,
            "_debezium_ts_ms": payload.get("ts_ms"),
            "_cdc_year":       str(change_dt.year),
            "_cdc_month":      f"{change_dt.month:02d}",
            "_cdc_day":        f"{change_dt.day:02d}",
        }

        # Carry source identity into current_row too, so writer.py can
        # build the correct Lakehouse path from the row alone — no
        # extra parameters needed anywhere downstream.
        current_row = dict(data_row)
        current_row["_src_db"]     = src.get("db")
        current_row["_src_table"]  = src.get("table")
        current_row["_src_schema"] = src.get("schema")

        pk_fields = _extract_pk_fields(key_bytes, data_row)
        return landing_row, current_row, op, pk_fields

    except Exception as e:
        return None, None, str(e), []


def flush_retry(writer, topic, landing_rows, current_rows, retries):
    for attempt in range(1, retries + 1):
        try:
            writer.flush(topic, landing_rows, current_rows)
            return
        except Exception as e:
            log.error("Attempt %d/%d for %s: %s", attempt, retries, topic, e)
            if attempt < retries:
                time.sleep(2 ** attempt)
    raise RuntimeError(f"All {retries} flush attempts failed for {topic}")


def main():
    start_metrics_server(8000)
    start_health_server(8001)
    log.info("Metrics :8000  Health :8001")

    writer = OneLakeWriter(
        tenant        = os.environ["AZURE_TENANT_ID"],
        client_id     = os.environ["AZURE_CLIENT_ID"],
        client_secret = os.environ["AZURE_CLIENT_SECRET"],
        workspace_id  = os.environ["FABRIC_WORKSPACE_ID"],
        lakehouse_id  = os.environ["FABRIC_LAKEHOUSE_ID"],
    )
    log.info("Writer ready — paths driven by payload metadata. "
             "No redeployment needed for new connectors.")

    dlq      = DLQProducer(BOOTSTRAP)
    registry = SchemaRegistry(os.environ.get("SCHEMA_REGISTRY_URL", ""))

    consumer = Consumer({
        "bootstrap.servers":                  BOOTSTRAP,
        "group.id":                           GROUP_ID,
        "auto.offset.reset":                  "earliest",
        "enable.auto.commit":                 False,
        "max.poll.interval.ms":               300000,
        "session.timeout.ms":                 45000,
        "heartbeat.interval.ms":              15000,
        # Default (5 min) is too slow for discovering new tables quickly.
        # 30s means new tables/connectors are picked up within 30 seconds.
        "topic.metadata.refresh.interval.ms": 30000,
    })

    topics = [TOPICS_ENV] if TOPICS_ENV.startswith("^") \
             else [t.strip() for t in TOPICS_ENV.split(",")]
    consumer.subscribe(topics)
    log.info("Subscribed to: %s", topics)
    log.info("New connectors auto-discovered within 30s — no redeployment needed")

    # Buffers keyed by FULL KAFKA TOPIC NAME (not table name alone).
    # This guarantees zero collision even when multiple source databases
    # happen to have identically-named tables — see
    # docs/14-multi-source-connectors.md for why this matters.
    landing_buffers = {}
    current_buffers = {}
    last_flush      = {}
    shutdown        = False

    def on_sigterm(*_):
        nonlocal shutdown
        shutdown = True
        set_live(False)

    signal.signal(signal.SIGTERM, on_sigterm)
    signal.signal(signal.SIGINT,  on_sigterm)
    set_ready(True)

    try:
        while not shutdown:
            for msg in consumer.consume(num_messages=100, timeout=1.0):
                if msg.error():
                    continue

                topic = msg.topic()
                landing_row, current_row, meta, pk_fields = parse(
                    msg.value(), msg.key())

                if landing_row is None:
                    MESSAGES_FAILED.labels(topic=topic, reason=meta).inc()
                    dlq.send(topic, msg.value(), error=meta)
                    continue

                MESSAGES_CONSUMED.labels(
                    topic=topic,
                    op=meta or "unknown",
                    table=landing_row.get("_src_table", "unknown")
                ).inc()

                landing_buffers.setdefault(topic, []).append(landing_row)
                current_buffers.setdefault(topic, []).append({
                    "row": current_row, "op": meta, "pk_fields": pk_fields
                })
                last_flush.setdefault(topic, time.time())

                if len(landing_buffers[topic]) >= BATCH_SIZE:
                    try:
                        flush_retry(writer, topic,
                                    landing_buffers[topic],
                                    current_buffers[topic], MAX_RETRIES)
                        landing_buffers[topic] = []
                        current_buffers[topic] = []
                        last_flush[topic]      = time.time()
                        consumer.commit(asynchronous=False)
                    except Exception as e:
                        log.error("Permanent failure %s: %s", topic, e)
                        landing_buffers[topic] = []
                        current_buffers[topic] = []
                        consumer.commit(asynchronous=False)

            # Time-based flush — catches slow-trickling topics that
            # never reach BATCH_SIZE on their own.
            for topic in list(landing_buffers.keys()):
                if landing_buffers[topic] and \
                        (time.time() - last_flush.get(topic, 0)) >= FLUSH_SECS:
                    try:
                        flush_retry(writer, topic,
                                    landing_buffers[topic],
                                    current_buffers[topic], MAX_RETRIES)
                        landing_buffers[topic] = []
                        current_buffers[topic] = []
                        last_flush[topic]      = time.time()
                        consumer.commit(asynchronous=False)
                    except Exception as e:
                        log.error("Time-flush failed %s: %s", topic, e)

    finally:
        # Best-effort final flush on shutdown so nothing buffered is lost.
        for topic in list(landing_buffers.keys()):
            if landing_buffers[topic]:
                try:
                    flush_retry(writer, topic,
                                landing_buffers[topic],
                                current_buffers[topic], MAX_RETRIES)
                except Exception:
                    pass
        consumer.commit(asynchronous=False)
        consumer.close()
        dlq.flush()


if __name__ == "__main__":
    main()
