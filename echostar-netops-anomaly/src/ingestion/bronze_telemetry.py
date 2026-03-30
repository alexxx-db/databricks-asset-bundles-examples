# Databricks notebook source
# Lakeflow Declarative Pipeline: Bronze Telemetry
#
# Streaming ingest of raw network telemetry events from Kafka or S3 fallback.
# The pipeline is continuous: True — events arrive at sub-minute frequency.

try:
    import dlt
except ImportError:
    pass

from pyspark.sql import DataFrame
from pyspark.sql.functions import col, current_timestamp, from_unixtime, input_file_name, lit
from pyspark.sql.types import DoubleType, LongType, StringType, StructField, StructType

# Fixed schema for telemetry events — used for both Kafka JSON parsing and
# Auto-Loader schema enforcement.
TELEMETRY_SCHEMA = StructType(
    [
        StructField("element_id", StringType(), True),
        StructField("tower_id", StringType(), True),
        StructField("network_segment", StringType(), True),
        StructField("kpi_name", StringType(), True),
        StructField("kpi_value", DoubleType(), True),
        StructField("capacity_mbps", DoubleType(), True),
        StructField("event_ts", LongType(), True),
        StructField("source_system", StringType(), True),
    ]
)


@dlt.table(
    name="bronze_telemetry",
    comment="Raw network telemetry events from Kafka/S3, enriched with ingest metadata",
    table_properties={"quality": "bronze", "pipelines.reset.allowed": "true"},
)
def bronze_telemetry() -> DataFrame:
    """Ingest raw telemetry via Kafka or Auto-Loader fallback.

    Source selection: if kafka_bootstrap_servers is a real endpoint (not
    localhost), read from Kafka. Otherwise fall back to Auto-Loader from S3.
    This allows dev environments without Kafka to function normally.
    """
    kafka_servers = spark.conf.get("kafka_bootstrap_servers", "localhost:9092")  # noqa: F821
    use_kafka = kafka_servers and not kafka_servers.startswith("localhost")

    if use_kafka:
        from pyspark.sql.functions import from_json

        raw = (
            spark.readStream.format("kafka")  # noqa: F821
            .option("kafka.bootstrap.servers", kafka_servers)
            .option("subscribe", spark.conf.get("kafka_telemetry_topic"))  # noqa: F821
            .option("startingOffsets", "latest")
            .option("failOnDataLoss", "false")
            .option("kafka.group.id", spark.conf.get("kafka_consumer_group"))  # noqa: F821
            .load()
            .select(
                from_json(col("value").cast("string"), TELEMETRY_SCHEMA).alias("parsed"),
                col("offset").alias("_kafka_offset"),
            )
            .select("parsed.*", "_kafka_offset")
            .withColumn("_source_file", lit(None).cast("string"))
        )
    else:
        s3_path = spark.conf.get("telemetry_s3_fallback_path")  # noqa: F821
        raw = (
            spark.readStream.format("cloudFiles")  # noqa: F821
            .option("cloudFiles.format", "json")
            .option("cloudFiles.inferColumnTypes", "false")
            .option("cloudFiles.schemaEvolutionMode", "addNewColumns")
            .schema(TELEMETRY_SCHEMA)
            .load(s3_path)
            .withColumn("_kafka_offset", lit(None).cast("long"))
            .withColumn("_source_file", input_file_name())
        )

    return raw.withColumn("_ingest_ts", current_timestamp()).withColumn(
        "event_ts_parsed", from_unixtime(col("event_ts") / 1000).cast("timestamp")
    )
