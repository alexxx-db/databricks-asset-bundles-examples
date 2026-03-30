# Databricks notebook source
# Lakeflow Declarative Pipeline: Silver Telemetry
#
# Validates, deduplicates, and enriches bronze telemetry.
# Watermarking handles late-arriving events from distributed OSS probes.

try:
    import dlt
except ImportError:
    pass

from pyspark.sql import DataFrame
from pyspark.sql.functions import col, date_trunc, when


def transform_silver(df: DataFrame) -> DataFrame:
    """Apply silver-layer transformations to telemetry data.

    Extracted as a pure function for testability (no DLT dependency).

    Transformations:
    - Per-KPI range clipping (throughput ≤ 100000, latency ≥ 0, etc.)
    - processing_minute partition column
    - sla_class derived column based on packet_loss_pct thresholds
    """
    return (
        df.withColumn(
            "kpi_value",
            when(
                (col("kpi_name") == "throughput_mbps") & (col("kpi_value") > 100000),
                100000.0,
            )
            .when(
                (col("kpi_name") == "packet_loss_pct") & (col("kpi_value") > 100),
                100.0,
            )
            .when(col("kpi_value") < 0, 0.0)
            .otherwise(col("kpi_value")),
        )
        .withColumn("processing_minute", date_trunc("MINUTE", col("event_ts_parsed")))
        .withColumn(
            "sla_class",
            when(
                (col("kpi_name") == "packet_loss_pct") & (col("kpi_value") > 5),
                "CRITICAL",
            )
            .when(
                (col("kpi_name") == "packet_loss_pct") & (col("kpi_value") > 2),
                "WARNING",
            )
            .otherwise("OK"),
        )
    )


@dlt.expect_all_or_drop(
    {
        "valid_element_id": "element_id IS NOT NULL",
        "valid_tower_id": "tower_id IS NOT NULL",
        "valid_kpi_name": (
            "kpi_name IN ('throughput_mbps','latency_ms','packet_loss_pct',"
            "'signal_strength_dbm','error_rate_pct','active_sessions')"
        ),
        "valid_kpi_value": "kpi_value IS NOT NULL AND kpi_value >= 0",
        "valid_event_ts": "event_ts_parsed IS NOT NULL",
        "non_future_event": "event_ts_parsed <= current_timestamp() + INTERVAL 60 SECONDS",
    }
)
@dlt.table(
    name="silver_telemetry",
    comment="Cleaned and validated network telemetry with watermark for late-arrival handling",
    table_properties={"quality": "silver"},
)
def silver_telemetry() -> DataFrame:
    """Clean, validate, and deduplicate bronze telemetry.

    Watermarking: A 5-minute watermark allows late events from distributed
    OSS probes to be included in the correct time window without holding the
    stream open indefinitely. This is critical for accurate per-window KPI
    aggregations used by the anomaly detection model.

    Deduplication uses dropDuplicatesWithinWatermark on (element_id,
    event_ts_parsed) to handle duplicate events from retry-prone OSS probes.
    """
    bronze = dlt.read_stream("bronze_telemetry").withWatermark("event_ts_parsed", "5 minutes")

    deduped = bronze.dropDuplicatesWithinWatermark(["element_id", "event_ts_parsed"])

    return transform_silver(deduped)
