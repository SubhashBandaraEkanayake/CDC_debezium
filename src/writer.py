"""
writer.py — Writes CDC events into the Microsoft Fabric Lakehouse.

Design principle: every Lakehouse path is derived from the event's own
source metadata (_src_db, _src_schema, _src_table) — never from static
config. This is what allows any number of Debezium connectors, watching
any number of source databases, to write into this same Lakehouse without
ever colliding, and without this file ever needing to change.

See docs/06-consumer-app-design.md and docs/14-multi-source-connectors.md
for the full explanation of why this file is shaped the way it is.
"""

import logging
import time

import pyarrow as pa
from deltalake import DeltaTable, write_deltalake
from azure.identity import ClientSecretCredential
from azure.core.exceptions import ClientAuthenticationError

from metrics import (
    FLUSH_DURATION, BATCH_SIZE_OBS, ONELAKE_ERRORS,
    LANDING_WRITES, CURRENT_WRITES, TOKEN_REFRESHES,
)

log = logging.getLogger(__name__)


def _safe(value):
    """
    Turn any string into a safe Lakehouse path component.
    Falls back to 'unknown' for missing/empty values rather than
    producing a broken or ambiguous path.
    """
    if not value:
        return "unknown"
    cleaned = "".join(c if c.isalnum() or c == "_" else "_" for c in value)
    return cleaned.strip("_") or "unknown"


class OneLakeWriter:
    TOKEN_REFRESH_BUFFER_SEC = 300
    MAX_TOKEN_RETRIES = 3

    def __init__(self, tenant, client_id, client_secret,
                 workspace_id, lakehouse_id):
        self._base = (
            f"abfss://{workspace_id}@onelake.dfs.fabric.microsoft.com"
            f"/{lakehouse_id}/Tables"
        )
        self._cred = ClientSecretCredential(tenant, client_id, client_secret)
        self._token = None
        self._token_expiry = 0

    # ── Authentication ──────────────────────────────────────────────
    def _get_storage_opts(self, reason="scheduled"):
        now = time.time()
        if self._token is None or \
                now >= self._token_expiry - self.TOKEN_REFRESH_BUFFER_SEC:
            TOKEN_REFRESHES.labels(reason=reason).inc()
            log.info("Refreshing OneLake token (reason=%s)...", reason)
            for attempt in range(1, self.MAX_TOKEN_RETRIES + 1):
                try:
                    tok = self._cred.get_token(
                        "https://storage.azure.com/.default")
                    self._token = tok.token
                    self._token_expiry = tok.expires_on
                    log.info("Token refreshed. Expires: %s",
                             time.ctime(self._token_expiry))
                    break
                except ClientAuthenticationError as e:
                    log.error("Token attempt %d/%d: %s",
                              attempt, self.MAX_TOKEN_RETRIES, e)
                    if attempt == self.MAX_TOKEN_RETRIES:
                        raise
                    time.sleep(2 ** attempt)
        return {"bearer_token": self._token, "use_fabric_endpoint": "true"}

    # ── Path builders — driven entirely by event metadata ────────────
    def _landing_path(self, row):
        db     = _safe(row.get("_src_db"))
        schema = _safe(row.get("_src_schema"))
        table  = _safe(row.get("_src_table"))
        folder = f"raw_{db}_{schema}"
        return f"{self._base}/{folder}/{table}_landing", folder, table

    def _current_path(self, row):
        db    = _safe(row.get("_src_db"))
        table = _safe(row.get("_src_table"))
        label = f"{db}_{table}"
        return f"{self._base}/live_mirrors/{label}_current", label

    # ── Public entry point ────────────────────────────────────────────
    def flush(self, topic, landing_rows, current_rows):
        if not landing_rows:
            return
        BATCH_SIZE_OBS.observe(len(landing_rows))
        opts = self._get_storage_opts()
        with FLUSH_DURATION.time():
            try:
                self._write_landing(topic, landing_rows, opts)
                self._write_current(topic, current_rows, opts)
            except Exception as e:
                ONELAKE_ERRORS.labels(
                    error_type=type(e).__name__, table=topic).inc()
                if "401" in str(e) or "Unauthorized" in str(e):
                    self._token = None
                    self._get_storage_opts(reason="force_401")
                log.error("Flush failed for %s: %s", topic, e)
                raise

    # ── Landing table — append-only, full history ─────────────────────
    def _write_landing(self, topic, landing_rows, opts):
        path, folder, table = self._landing_path(landing_rows[0])
        arrow = pa.Table.from_pylist(landing_rows)
        write_deltalake(
            path, arrow,
            mode="append",
            storage_options=opts,
            schema_mode="merge",
            engine="rust",
            partition_by=["_cdc_year", "_cdc_month", "_cdc_day"],
        )
        LANDING_WRITES.labels(table=topic).inc(len(landing_rows))
        log.info("LANDING: %d rows -> %s/%s_landing",
                 len(landing_rows), folder, table)

    # ── Current table — synchronized mirror of the source ─────────────
    def _write_current(self, topic, current_rows, opts):
        if not current_rows:
            return
        path, label = self._current_path(current_rows[0]["row"])
        pk_fields   = current_rows[0].get("pk_fields", ["id"])

        inserts = [r for r in current_rows if r["op"] in ("c", "r")]
        updates = [r for r in current_rows if r["op"] == "u"]
        deletes = [r for r in current_rows if r["op"] == "d"]

        if inserts:
            self._merge(path, label,
                        [r["row"] for r in inserts], "insert", pk_fields, opts)
        if updates:
            self._merge(path, label,
                        [r["row"] for r in updates], "upsert", pk_fields, opts)
        if deletes:
            self._delete(path, label,
                         [r["row"] for r in deletes], pk_fields, opts)

    # ── Schema evolution — see docs/11-schema-evolution.md ─────────────
    def _evolve_schema_if_needed(self, path, label, arrow, opts):
        try:
            dt          = DeltaTable(path, storage_options=opts)
            target_cols = set(c.name for c in dt.schema().to_pyarrow())
            source_cols = set(arrow.column_names)
            new_cols    = source_cols - target_cols
            if new_cols:
                log.info("SCHEMA EVOLUTION: new columns %s for %s",
                         new_cols, label)
                write_deltalake(
                    path, arrow.schema.empty_table(),
                    mode="append",
                    storage_options=opts,
                    schema_mode="merge",
                    engine="rust",
                )
        except Exception:
            # Table may not exist yet — that's fine, _merge()'s
            # except branch below handles first-time table creation.
            pass

    # ── MERGE — insert or upsert ────────────────────────────────────────
    def _merge(self, path, label, rows, mode, pk_fields, opts):
        arrow     = pa.Table.from_pylist(rows)
        predicate = " AND ".join(
            f"target.{k} = source.{k}" for k in pk_fields)
        try:
            self._evolve_schema_if_needed(path, label, arrow, opts)
            dt = DeltaTable(path, storage_options=opts)
            m  = dt.merge(source=arrow, predicate=predicate,
                          source_alias="source", target_alias="target")
            if mode == "insert":
                m.when_not_matched_insert_all().execute()
            else:
                m.when_matched_update_all() \
                 .when_not_matched_insert_all() \
                 .execute()
            CURRENT_WRITES.labels(table=label, op=mode).inc(len(rows))
            log.info("CURRENT: %s %d rows -> live_mirrors/%s_current (pk=%s)",
                     mode, len(rows), label, pk_fields)
        except Exception:
            # Table doesn't exist yet — this is the first time we've
            # ever seen this table. Create it fresh.
            write_deltalake(
                path, arrow,
                mode="overwrite",
                storage_options=opts,
                schema_mode="merge",
                engine="rust",
            )
            log.info("CURRENT: created live_mirrors/%s_current (%d rows)",
                     label, len(rows))

    # ── DELETE ──────────────────────────────────────────────────────────
    def _delete(self, path, label, rows, pk_fields, opts):
        try:
            dt = DeltaTable(path, storage_options=opts)
            conditions = []
            for row in rows:
                parts = [
                    f"{k} = '{row.get(k)}'" if isinstance(row.get(k), str)
                    else f"{k} = {row.get(k)}"
                    for k in pk_fields
                ]
                conditions.append(f"({' AND '.join(parts)})")
            dt.delete(" OR ".join(conditions))
            CURRENT_WRITES.labels(table=label, op="delete").inc(len(rows))
            log.info("CURRENT: deleted %d from live_mirrors/%s_current",
                     len(rows), label)
        except Exception as e:
            log.warning("CURRENT: delete skipped for %s: %s", label, e)
