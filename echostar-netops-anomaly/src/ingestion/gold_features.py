# Databricks notebook source
# Lakeflow Declarative Pipeline: Gold Features
#
# Windowed feature aggregations for anomaly detection and demand forecasting.
# Materialized view (batch) — refreshes automatically when silver is updated.

try:
    import dlt
except ImportError:
    pass

from pyspark.sql import DataFrame


@dlt.table(
    name="gold_features",
    comment="15-minute windowed feature aggregations for ML scoring",
    table_properties={"quality": "gold"},
)
def gold_features() -> DataFrame:
    """Aggregate silver telemetry into ML-ready feature windows.

    This is a batch materialized view (not streaming) because:
    - The anomaly model is scored on windowed aggregates, not raw events
    - Materialized views in DLT automatically refresh when silver updates
    - Separating aggregation from the stream keeps the continuous pipeline lightweight

    Features are grouped by (element_id, tower_id, network_segment) over
    15-minute windows and include statistical summaries per KPI type.
    """
    silver = dlt.read("silver_telemetry")

    return silver.selectExpr(
        "element_id",
        "tower_id",
        "network_segment",
        "window(event_ts_parsed, '15 minutes').start AS feature_ts",
        # Throughput features
        "AVG(CASE WHEN kpi_name = 'throughput_mbps' THEN kpi_value END) AS avg_throughput_mbps",
        "PERCENTILE_APPROX(CASE WHEN kpi_name = 'throughput_mbps' THEN kpi_value END, 0.95) AS p95_throughput_mbps",
        # Latency features
        "AVG(CASE WHEN kpi_name = 'latency_ms' THEN kpi_value END) AS avg_latency_ms",
        "PERCENTILE_APPROX(CASE WHEN kpi_name = 'latency_ms' THEN kpi_value END, 0.99) AS p99_latency_ms",
        # Loss / error features
        "AVG(CASE WHEN kpi_name = 'packet_loss_pct' THEN kpi_value END) AS avg_packet_loss_pct",
        "AVG(CASE WHEN kpi_name = 'error_rate_pct' THEN kpi_value END) AS avg_error_rate_pct",
        # Session & signal features
        "MAX(CASE WHEN kpi_name = 'active_sessions' THEN kpi_value END) AS max_active_sessions",
        "AVG(CASE WHEN kpi_name = 'signal_strength_dbm' THEN kpi_value END) AS avg_signal_strength_dbm",
        # Metadata
        "COUNT(*) AS event_count",
        "SUM(CASE WHEN sla_class = 'CRITICAL' THEN 1 ELSE 0 END) AS sla_critical_count",
        "ROUND(100.0 * AVG(CASE WHEN kpi_name = 'throughput_mbps' THEN kpi_value END)"
        " / NULLIF(MAX(capacity_mbps), 0), 2) AS utilization_pct",
    ).groupBy("element_id", "tower_id", "network_segment", "feature_ts")
