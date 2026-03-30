# Databricks notebook source
# Lakeflow Declarative Pipeline: Gold SLA Metrics
#
# Aggregated materialized view computing daily SLA attainment metrics
# from the silver_orders table. Used by the SLA dashboard and alert.

try:
    import dlt
except ImportError:
    from src.ingestion import _dlt_stub as dlt  # noqa: F401

from pyspark.sql import DataFrame


@dlt.table(
    name="gold_sla_metrics",
    comment="Daily SLA attainment metrics aggregated from silver orders",
    table_properties={"quality": "gold"},
)
def gold_sla_metrics() -> DataFrame:
    """Compute daily SLA metrics as a materialized view.

    Aggregates silver_orders by processing_date and order_status to produce:
    - order_count: total orders per date/status
    - sla_met_count: orders where activation_ts <= sla_deadline_ts
    - sla_breached_count: orders where activation_ts > sla_deadline_ts
    - avg_activation_minutes: average time from order to activation
    - sla_breached: boolean flag true if any breach exists for the date

    This is a batch read (not streaming) since it aggregates the full
    silver table. Lakeflow runs it as a materialized view that refreshes
    each pipeline execution.
    """
    silver = dlt.read("silver_orders")

    return silver.selectExpr(
        "processing_date AS metric_date",
        "order_status",
        "COUNT(*) AS order_count",
        """SUM(CASE WHEN activation_ts IS NOT NULL
                    AND activation_ts <= sla_deadline_ts THEN 1 ELSE 0 END)
           AS sla_met_count""",
        """SUM(CASE WHEN activation_ts IS NOT NULL
                    AND activation_ts > sla_deadline_ts THEN 1 ELSE 0 END)
           AS sla_breached_count""",
        """AVG(CASE WHEN activation_ts IS NOT NULL
                   THEN TIMESTAMPDIFF(MINUTE, order_timestamp, activation_ts)
                   ELSE NULL END)
           AS avg_activation_minutes""",
        """MAX(CASE WHEN activation_ts IS NOT NULL
                    AND activation_ts > sla_deadline_ts THEN 1 ELSE 0 END) = 1
           AS sla_breached""",
        "current_timestamp() AS last_updated_ts",
    ).groupBy("metric_date", "order_status")
