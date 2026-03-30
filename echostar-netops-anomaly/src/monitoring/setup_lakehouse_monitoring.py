# Databricks notebook source
# Lakehouse Monitoring Setup & Schema Initialization
#
# Creates/updates Lakehouse Monitors for data drift and model drift detection.
# Also handles one-time schema initialization (CREATE TABLE IF NOT EXISTS).

from __future__ import annotations

from databricks.sdk import WorkspaceClient
from databricks.sdk.errors import ResourceConflict
from databricks.sdk.service.catalog import MonitorInferenceLog, MonitorTimeSeries

# COMMAND ----------


def get_or_create_monitor(
    w: WorkspaceClient,
    table_name: str,
    assets_dir: str,
    output_schema: str,
    slicing_exprs: list[str],
    monitor_config: dict,
) -> None:
    """Create or update a Lakehouse Monitor (idempotent).

    If the monitor already exists (ResourceConflict), calls update instead.
    This makes the function safe to run on every deploy.

    Args:
        w: Authenticated WorkspaceClient.
        table_name: Full UC table name to monitor.
        assets_dir: Workspace path for monitoring assets.
        output_schema: UC schema for monitoring output tables.
        slicing_exprs: List of column expressions for slicing.
        monitor_config: Dict with either 'time_series' or 'inference_log' key
            containing the corresponding monitor config object.
    """
    create_kwargs = {
        "table_name": table_name,
        "assets_dir": assets_dir,
        "output_schema_name": output_schema,
        "slicing_exprs": slicing_exprs,
        "skip_builtin_dashboard": False,
        **monitor_config,
    }

    try:
        w.quality_monitors.create(**create_kwargs)
        print(f"Created monitor for {table_name}")
    except ResourceConflict:
        # Monitor already exists — update instead
        update_kwargs = {k: v for k, v in create_kwargs.items() if k != "table_name"}
        w.quality_monitors.update(table_name=table_name, **update_kwargs)
        print(f"Updated existing monitor for {table_name}")


def init_schema(catalog: str, schema: str) -> None:
    """Create Delta tables with explicit schemas for the bundle.

    Called once after bundle deploy to initialize all required tables.
    Uses CREATE TABLE IF NOT EXISTS for idempotency.
    """
    tables = {
        "training_features": """
            CREATE TABLE IF NOT EXISTS {catalog}.{schema}.training_features (
                element_id STRING, tower_id STRING, network_segment STRING,
                feature_ts TIMESTAMP,
                avg_throughput_mbps DOUBLE, p95_throughput_mbps DOUBLE,
                avg_latency_ms DOUBLE, p99_latency_ms DOUBLE,
                avg_packet_loss_pct DOUBLE, avg_error_rate_pct DOUBLE,
                max_active_sessions DOUBLE, avg_signal_strength_dbm DOUBLE,
                event_count LONG, sla_critical_count LONG,
                utilization_pct DOUBLE
            ) USING DELTA
        """,
        "anomaly_scores_inference": """
            CREATE TABLE IF NOT EXISTS {catalog}.{schema}.anomaly_scores_inference (
                element_id STRING, tower_id STRING, network_segment STRING,
                feature_ts TIMESTAMP, anomaly_score DOUBLE, is_anomaly BOOLEAN,
                scored_at TIMESTAMP, model_version STRING, model_alias STRING,
                score_window_minutes INT
            ) USING DELTA
        """,
        "demand_forecast": """
            CREATE TABLE IF NOT EXISTS {catalog}.{schema}.demand_forecast (
                network_segment STRING, forecast_horizon_ts TIMESTAMP,
                forecasted_demand_mbps DOUBLE, yhat_lower DOUBLE, yhat_upper DOUBLE,
                capacity_mbps DOUBLE, headroom_pct DOUBLE, scored_at TIMESTAMP
            ) USING DELTA
        """,
        "model_validation_results": """
            CREATE TABLE IF NOT EXISTS {catalog}.{schema}.model_validation_results (
                model_name STRING, model_version STRING, validation_date STRING,
                precision DOUBLE, recall DOUBLE, f1 DOUBLE,
                passed BOOLEAN, run_id STRING
            ) USING DELTA
        """,
        "anomaly_validation_labels": """
            CREATE TABLE IF NOT EXISTS {catalog}.{schema}.anomaly_validation_labels (
                element_id STRING, event_ts TIMESTAMP, true_anomaly BOOLEAN
            ) USING DELTA
        """,
    }

    for name, ddl in tables.items():
        spark.sql(ddl.format(catalog=catalog, schema=schema))  # noqa: F821
        print(f"Ensured table exists: {catalog}.{schema}.{name}")


def setup_monitors(catalog: str, schema: str, slicing_exprs: list[str]) -> None:
    """Set up Lakehouse Monitors for data drift and model drift.

    Monitor 1 — silver_telemetry (TimeSeries): tracks data distribution drift
    (e.g., if a KPI's value range shifts, suggesting sensor miscalibration
    rather than a real anomaly).

    Monitor 2 — anomaly_scores_inference (InferenceLog): tracks model output
    drift — if the anomaly score distribution shifts over time, that signals
    the need to retrain.

    Together they close the MLOps feedback loop.
    """
    w = WorkspaceClient()

    # Monitor 1: Time-series monitor on silver_telemetry
    get_or_create_monitor(
        w=w,
        table_name=f"{catalog}.{schema}.silver_telemetry",
        assets_dir=f"/Shared/netops-monitoring/{schema}/silver_telemetry",
        output_schema=f"{catalog}.{schema}",
        slicing_exprs=slicing_exprs + ["kpi_name", "sla_class"],
        monitor_config={
            "time_series": MonitorTimeSeries(
                timestamp_col="event_ts_parsed",
                granularities=["5 minutes", "1 hour", "1 day"],
            ),
        },
    )

    # Monitor 2: Inference log monitor on anomaly_scores_inference
    get_or_create_monitor(
        w=w,
        table_name=f"{catalog}.{schema}.anomaly_scores_inference",
        assets_dir=f"/Shared/netops-monitoring/{schema}/anomaly_scores_inference",
        output_schema=f"{catalog}.{schema}",
        slicing_exprs=slicing_exprs,
        monitor_config={
            "inference_log": MonitorInferenceLog(
                timestamp_col="scored_at",
                granularities=["15 minutes", "1 hour", "1 day"],
                model_id_col="model_version",
                prediction_col="anomaly_score",
                problem_type="PROBLEM_TYPE_REGRESSION",
            ),
        },
    )


# COMMAND ----------

catalog = dbutils.widgets.get("catalog")  # noqa: F821
schema = dbutils.widgets.get("schema")  # noqa: F821
action = dbutils.widgets.get("action")  # noqa: F821

if action == "init_schema":
    init_schema(catalog, schema)
elif action == "setup_monitors":
    slicing_str = dbutils.widgets.get("slicing_exprs")  # noqa: F821
    slicing_list = [s.strip() for s in slicing_str.split(",") if s.strip()]
    setup_monitors(catalog, schema, slicing_list)
else:
    init_schema(catalog, schema)
    slicing_str = dbutils.widgets.get("slicing_exprs")  # noqa: F821
    slicing_list = [s.strip() for s in slicing_str.split(",") if s.strip()]
    setup_monitors(catalog, schema, slicing_list)
