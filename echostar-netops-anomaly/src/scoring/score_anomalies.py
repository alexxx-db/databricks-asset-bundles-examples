# Databricks notebook source
# Scoring: Anomaly Detection
#
# Loads the @champion anomaly model from UC registry and scores recent
# gold_features windows. Writes results to anomaly_scores_inference via
# Delta MERGE for idempotency.

from __future__ import annotations

import json

import mlflow
import pandas as pd
from pyspark.sql import SparkSession
from pyspark.sql.functions import col, current_timestamp, lit

try:
    from databricks.sdk.runtime import dbutils as _dbutils
except ImportError:
    _dbutils = None


def apply_scoring(feature_df: pd.DataFrame, model: mlflow.pyfunc.PyFuncModel) -> pd.DataFrame:
    """Score a feature DataFrame using a loaded pyfunc model.

    Extracted as a pure function for testability.

    Args:
        feature_df: DataFrame with feature columns matching the model's input schema.
        model: Loaded MLflow pyfunc model.

    Returns:
        DataFrame with anomaly_score and is_anomaly columns added.
    """
    if feature_df.empty:
        return pd.DataFrame(columns=["anomaly_score", "is_anomaly"])
    predictions = model.predict(feature_df)
    return predictions


# COMMAND ----------

catalog = dbutils.widgets.get("catalog")  # noqa: F821
schema = dbutils.widgets.get("schema")  # noqa: F821
action = dbutils.widgets.get("action") if "action" in [w.name for w in dbutils.widgets.getAll()] else "score"  # noqa: F821

spark_session: SparkSession = spark  # noqa: F821

# COMMAND ----------

if action == "evaluate_alert":
    # Evaluate whether the alert condition is met
    threshold = float(dbutils.widgets.get("anomaly_score_threshold"))  # noqa: F821
    scores_table = f"{catalog}.{schema}.anomaly_scores_inference"

    max_score_row = spark_session.sql(f"""
        SELECT MAX(anomaly_score) AS max_score,
               COUNT(*) AS anomalous_count
        FROM {scores_table}
        WHERE scored_at >= current_timestamp() - INTERVAL 15 MINUTES
          AND anomaly_score > {threshold}
    """).collect()[0]

    alert_triggered = max_score_row["anomalous_count"] > 0
    dbutils.jobs.taskValues.set(key="alert_triggered", value=str(alert_triggered).lower())  # noqa: F821
    print(
        f"Alert triggered: {alert_triggered}, max_score: {max_score_row['max_score']}, "
        f"count: {max_score_row['anomalous_count']}"
    )

else:
    # Score anomalies using spark_udf for distributed scoring.
    # Why spark_udf instead of .toPandas() + .predict():
    #   The gold_features table can have millions of rows per scoring window
    #   across all network elements. spark_udf keeps scoring distributed and
    #   avoids OOM on the driver. This is the production-correct pattern for
    #   batch ML scoring in Databricks.
    model_name = dbutils.widgets.get("model_name")  # noqa: F821
    model_alias = dbutils.widgets.get("model_alias")  # noqa: F821
    score_window_minutes = int(dbutils.widgets.get("score_window_minutes"))  # noqa: F821

    full_model_name = f"{catalog}.{schema}.{model_name}"
    model_uri = f"models:/{full_model_name}@{model_alias}"

    print(f"Loading model: {model_uri}")
    print(f"Score window: last {score_window_minutes} minutes")

    gold_table = f"{catalog}.{schema}.gold_features"
    scores_table = f"{catalog}.{schema}.anomaly_scores_inference"

    gold_df = spark_session.read.table(gold_table).filter(
        col("feature_ts") >= f"current_timestamp() - INTERVAL {score_window_minutes} MINUTES"
    )

    # Get model version for tracking
    client = mlflow.tracking.MlflowClient()
    alias_info = client.get_model_version_by_alias(full_model_name, model_alias)
    model_version = alias_info.version

    # Use spark_udf for distributed scoring
    predict_udf = mlflow.pyfunc.spark_udf(spark_session, model_uri, result_type="double")

    feature_cols = [c for c in gold_df.columns if c not in ("element_id", "tower_id", "network_segment", "feature_ts")]

    scored_df = (
        gold_df.withColumn("anomaly_score", predict_udf(*[col(c) for c in feature_cols]))
        .withColumn("is_anomaly", col("anomaly_score") > 0.5)
        .withColumn("scored_at", current_timestamp())
        .withColumn("model_version", lit(str(model_version)))
        .withColumn("model_alias", lit(model_alias))
        .withColumn("score_window_minutes", lit(score_window_minutes))
    )

    # MERGE for idempotency on (element_id, feature_ts)
    scored_df.createOrReplaceTempView("new_scores")
    spark_session.sql(f"""
        MERGE INTO {scores_table} AS target
        USING new_scores AS source
        ON target.element_id = source.element_id AND target.feature_ts = source.feature_ts
        WHEN MATCHED THEN UPDATE SET *
        WHEN NOT MATCHED THEN INSERT *
    """)

    scored_count = scored_df.count()
    max_score = scored_df.agg({"anomaly_score": "max"}).collect()[0][0]
    above_threshold = scored_df.filter(col("anomaly_score") > 0.72).count()

    dbutils.jobs.taskValues.set(key="max_anomaly_score", value=float(max_score or 0))  # noqa: F821

    print(
        json.dumps(
            {
                "scored_rows": scored_count,
                "max_anomaly_score": float(max_score or 0),
                "above_threshold": above_threshold,
                "model_version": model_version,
            },
            indent=2,
        )
    )
