# Bronze Layer Transformation — Fabric Notebook
#
# Reads landing tables (raw JSON payload + metadata) and produces
# "bronze" tables with proper, typed before_<col>/after_<col> columns —
# discovered automatically, no hardcoded column list per table.
#
# See docs/10-lakehouse-design.md for the full explanation of why this
# layer exists and what it looks like.
#
# Each "# ─── Cell N ───" marker below is meant to be pasted into its
# own separate cell in a Fabric Notebook.

# ─── Cell 1 — Configuration ─────────────────────────────────────────────
LANDING_SCHEMA  = "raw_public"       # folder containing landing tables
BRONZE_SCHEMA   = "bronze_layer"     # folder for bronze output
LANDING_SUFFIX  = "_landing"
BRONZE_SUFFIX   = "_bronze"
SAMPLE_ROWS     = 500                # rows sampled to discover columns

print(f"Landing : Tables/{LANDING_SCHEMA}/")
print(f"Bronze  : Tables/{BRONZE_SCHEMA}/")


# ─── Cell 2 — Imports ────────────────────────────────────────────────────
from pyspark.sql.functions import (
    col, get_json_object, current_timestamp,
    to_date, concat_ws, lit
)
from pyspark.sql.types import StringType
from notebookutils import mssparkutils
import json


# ─── Cell 3 — Discover all landing tables ────────────────────────────────
def list_landing_tables(schema_folder, suffix):
    """Lists every landing table name inside the given schema folder."""
    try:
        items = mssparkutils.fs.ls(f"Tables/{schema_folder}/")
        return [
            f.name.rstrip("/")
            for f in items
            if f.name.rstrip("/").endswith(suffix)
        ]
    except Exception as e:
        print(f"Could not list tables: {e}")
        return []

landing_tables = list_landing_tables(LANDING_SCHEMA, LANDING_SUFFIX)

print(f"Found {len(landing_tables)} landing tables:\n")
for t in landing_tables:
    base   = t.replace(LANDING_SUFFIX, "")
    bronze = base + BRONZE_SUFFIX
    print(f"  {LANDING_SCHEMA}/{t:30s}  ->  {BRONZE_SCHEMA}/{bronze}")


# ─── Cell 4 — Column discovery helper ────────────────────────────────────
def discover_payload_columns(df, sample_rows=500):
    """
    Samples the _payload column to discover every 'before' and 'after'
    field name that has appeared. Returns a sorted, de-duplicated list —
    no hardcoded column list needed for any table.
    """
    sample = df.select("_payload").limit(sample_rows).collect()

    before_cols = set()
    after_cols  = set()

    for row in sample:
        raw = row["_payload"]
        if not raw:
            continue
        try:
            payload = json.loads(raw)
            before  = payload.get("before") or {}
            after   = payload.get("after")  or {}
            before_cols.update(before.keys())
            after_cols.update(after.keys())
        except Exception:
            pass

    all_cols = sorted(before_cols | after_cols)
    print(f"  Discovered {len(all_cols)} columns: {all_cols}")
    return all_cols


# ─── Cell 5 — Transform one landing table into its bronze version ───────
def transform_to_bronze(table_name, landing_schema, bronze_schema,
                        suffix_in, suffix_out, sample_rows=500):
    """
    Bronze schema produced:
      - CDC metadata columns, kept as-is
      - cdc_date          (collapsed from _cdc_year/_cdc_month/_cdc_day)
      - before_<col>       for every discovered source column
      - after_<col>          for every discovered source column
      - bronze_ts              (when this transform ran)
    """
    base        = table_name.replace(suffix_in, "")
    bronze_name = base + suffix_out
    src_path    = f"Tables/{landing_schema}/{table_name}"
    tgt_path    = f"Tables/{bronze_schema}/{bronze_name}"

    print(f"\n{'-'*60}")
    print(f"Processing : {landing_schema}/{table_name}")
    print(f"Target     : {bronze_schema}/{bronze_name}")

    df = spark.read.format("delta").load(src_path)
    print(f"  Rows read : {df.count():,}")

    all_cols = discover_payload_columns(df, sample_rows)
    if not all_cols:
        print("  WARNING: no payload columns found — skipping")
        return None

    exprs = []

    # 1. CDC metadata columns
    meta_cols = [
        "_src_db", "_src_schema", "_src_table",
        "_src_lsn", "_src_txid", "_src_ts_ms",
        "_cdc_snapshot", "_cdc_op_raw", "_debezium_ts_ms"
    ]
    for c in meta_cols:
        if c in df.columns:
            exprs.append(col(c))

    # 2. cdc_date — collapse year/month/day into one real date column
    exprs.append(
        to_date(
            concat_ws("-", col("_cdc_year"), col("_cdc_month"), col("_cdc_day")),
            "yyyy-MM-dd"
        ).alias("cdc_date")
    )

    # 3. before_<col> — row state BEFORE the change
    for c in all_cols:
        exprs.append(
            get_json_object(col("_payload"), f"$.before.{c}")
            .cast(StringType())
            .alias(f"before_{c}")
        )

    # 4. after_<col> — row state AFTER the change
    for c in all_cols:
        exprs.append(
            get_json_object(col("_payload"), f"$.after.{c}")
            .cast(StringType())
            .alias(f"after_{c}")
        )

    # 5. bronze_ts — when this transform ran
    exprs.append(current_timestamp().alias("bronze_ts"))

    bronze_df = df.select(*exprs)

    (
        bronze_df.write
        .format("delta")
        .mode("overwrite")
        .option("overwriteSchema", "true")
        .partitionBy("cdc_date")
        .save(tgt_path)
    )

    print(f"  Written   : {bronze_df.count():,} rows | {len(bronze_df.columns)} columns")
    return bronze_df


# ─── Cell 6 — Run across every landing table ─────────────────────────────
results = {}
failed  = []

for table in landing_tables:
    try:
        bronze_df = transform_to_bronze(
            table_name     = table,
            landing_schema = LANDING_SCHEMA,
            bronze_schema  = BRONZE_SCHEMA,
            suffix_in      = LANDING_SUFFIX,
            suffix_out     = BRONZE_SUFFIX,
            sample_rows    = SAMPLE_ROWS,
        )
        if bronze_df:
            results[table] = True
    except Exception as e:
        print(f"\n  ERROR processing {table}: {e}")
        failed.append(table)

print(f"\n{'='*60}")
print(f"DONE — Success: {len(results)}  |  Failed: {len(failed)}")
if failed:
    print(f"Failed tables: {failed}")


# ─── Cell 7 — Verify one table ────────────────────────────────────────────
VERIFY_TABLE = "employees"   # change to any table name, without the suffix

bronze_path = f"Tables/{BRONZE_SCHEMA}/{VERIFY_TABLE}{BRONZE_SUFFIX}"
df_check    = spark.read.format("delta").load(bronze_path)

print(f"Bronze table: {VERIFY_TABLE}_bronze")
print(f"Total rows  : {df_check.count():,}")
print(f"Columns ({len(df_check.columns)}):")
for c in df_check.columns:
    print(f"  {c}")

df_check.show(5, truncate=60)


# ─── Cell 8 — Before/after comparison by operation type ──────────────────
# Update the column names below to match your actual table's columns.

print("-- INSERTs (before=null, after=values) --")
df_check.filter(col("_cdc_op_raw") == "c").select(
    "after_id", "before_id", "_cdc_op_raw", "cdc_date", "bronze_ts"
).show(5, truncate=40)

print("-- UPDATEs (before=old values, after=new values) --")
df_check.filter(col("_cdc_op_raw") == "u").select(
    "after_id", "before_id", "_cdc_op_raw", "cdc_date", "bronze_ts"
).show(5, truncate=40)

print("-- DELETEs (before=values, after=null) --")
df_check.filter(col("_cdc_op_raw") == "d").select(
    "before_id", "after_id", "_cdc_op_raw", "cdc_date", "bronze_ts"
).show(5, truncate=40)
