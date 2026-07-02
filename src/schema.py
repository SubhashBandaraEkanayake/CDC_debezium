"""
schema.py — Optional integration with the Apicurio Schema Registry.

Validates incoming events against registered schemas when a registry URL
is configured. If the registry is unreachable or not configured, validation
is skipped and events are processed normally — the pipeline never blocks
on this being available.
"""

import logging

import requests

log = logging.getLogger(__name__)


class SchemaRegistry:
    def __init__(self, url):
        self._url = url.rstrip("/") if url else None
        self._available = self._check()

    def _check(self):
        if not self._url:
            return False
        try:
            resp = requests.get(f"{self._url}/health", timeout=3)
            return resp.status_code == 200
        except Exception as e:
            log.warning("Schema registry not reachable at startup: %s", e)
            return False

    def is_available(self):
        return self._available
