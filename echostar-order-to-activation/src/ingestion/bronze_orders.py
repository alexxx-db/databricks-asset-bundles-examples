# Databricks notebook source
# Lakeflow Declarative Pipeline: Bronze Orders
#
# Ingests raw order JSON events from S3 via Auto-Loader into the bronze layer.
# Schema evolution is enabled so new fields in the JSON are automatically added.

try:
    import dlt
except ImportError:
    from src.ingestion import _dlt_stub as dlt  # noqa: F401

from pyspark.sql import DataFrame
from pyspark.sql.functions import current_timestamp, input_file_name


@dlt.table(
    name="bronze_orders",
    comment="Raw order events ingested from S3 via Auto-Loader",
    table_properties={"quality": "bronze"},
)
def bronze_orders() -> DataFrame:
    """Ingest raw JSON order events from S3 using Auto-Loader.

    Auto-Loader (cloudFiles) provides:
    - Incremental processing: only new files are read each pipeline run
    - Schema inference and evolution: new JSON fields are added automatically
    - Exactly-once guarantees via checkpoint tracking

    Metadata columns `_ingest_ts` and `_source_file` are added for lineage.
    """
    s3_path = spark.conf.get("s3_orders_path")  # noqa: F821

    return (
        spark.readStream.format("cloudFiles")  # noqa: F821
        .option("cloudFiles.format", "json")
        .option("cloudFiles.inferColumnTypes", "true")
        .option("cloudFiles.schemaEvolutionMode", "addNewColumns")
        .load(s3_path)
        .withColumn("_ingest_ts", current_timestamp())
        .withColumn("_source_file", input_file_name())
    )
