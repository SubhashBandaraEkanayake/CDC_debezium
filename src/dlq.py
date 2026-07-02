"""
dlq.py — Dead Letter Queue producer.

Events that fail to parse are sent here instead of silently dropped or
allowed to block the whole pipeline. Each source topic gets its own DLQ
topic (dlq.<original-topic-prefix>), so failures from different source
databases stay separated too.
"""

import json
import logging

from confluent_kafka import Producer

log = logging.getLogger(__name__)


class DLQProducer:
    def __init__(self, bootstrap_servers):
        self._producer = Producer({"bootstrap.servers": bootstrap_servers})

    def send(self, original_topic, raw_value, error):
        dlq_topic = f"dlq.{original_topic.split('.')[0]}"
        envelope = {
            "original_topic": original_topic,
            "error": str(error),
            "raw_value": raw_value.decode("utf-8", errors="replace")
                         if isinstance(raw_value, (bytes, bytearray))
                         else str(raw_value),
        }
        try:
            self._producer.produce(
                dlq_topic,
                value=json.dumps(envelope).encode("utf-8"),
            )
            self._producer.poll(0)
        except Exception as e:
            log.error("Failed to write to DLQ topic %s: %s", dlq_topic, e)

    def flush(self):
        self._producer.flush(timeout=10)
