# Databricks notebook source
# Validation and Champion Promotion
#
# Evaluates trained models against holdout data, writes validation results,
# and optionally promotes passing models to @champion alias.

from __future__ import annotations

import json
from datetime import date

import mlflow
import numpy as np
import pandas as pd
from sklearn.metrics import f1_score, precision_score, recall_score

try:
    from databricks.sdk.runtime import dbutils as _dbutils
except ImportError:
    _dbutils = None


def evaluate_anomaly_predictions(
    y_true: pd.Series,
    scores: pd.Series,
    threshold: float = 0.5,
) -> dict:
    """Evaluate anomaly model predictions against labeled data.

    Args:
        y_true: Boolean series of true anomaly labels.
        scores: Float series of predicted anomaly scores [0, 1].
        threshold: Score threshold for binary classification.

    Returns:
        Dict with precision, recall, f1, and passed (bool) keys.
    """
    y_pred = (scores > threshold).astype(int)
    y_actual = y_true.astype(int)

    prec = float(precision_score(y_actual, y_pred, zero_division=0))
    rec = float(recall_score(y_actual, y_pred, zero_division=0))
    f1 = float(f1_score(y_actual, y_pred, zero_division=0))

    # Gate: recall >= 0.70 AND precision >= 0.50
    # Higher recall than precision priority: better to catch anomalies
    # than to avoid false positives in a NOC context.
    passed = rec >= 0.70 and prec >= 0.50

    return {
        "precision": round(prec, 4),
        "recall": round(rec, 4),
        "f1": round(f1, 4),
        "passed": passed,
    }


def promote_champions(
    catalog: str,
    schema: str,
    anomaly_model_name: str,
    forecast_model_name: str,
    anomaly_passed: bool,
    forecast_passed: bool,
) -> None:
    """Promote validated model versions to @champion alias.

    Champion/Challenger promotion is atomic: if either model fails validation,
    neither is promoted. Uses MlflowClient.set_registered_model_alias (not
    deprecated stage names).

    Args:
        catalog: UC catalog name.
        schema: UC schema name.
        anomaly_model_name: Anomaly detector registered model name.
        forecast_model_name: Forecast registered model name.
        anomaly_passed: Whether anomaly model passed validation.
        forecast_passed: Whether forecast model passed validation.

    Raises:
        ValueError: If either model failed validation.
    """
    if not anomaly_passed or not forecast_passed:
        failures = []
        if not anomaly_passed:
            failures.append("anomaly_detector")
        if not forecast_passed:
            failures.append("demand_forecaster")
        raise ValueError(f"Validation failed for: {', '.join(failures)}. Neither model promoted to @champion.")

    client = mlflow.tracking.MlflowClient()

    for model_name in [anomaly_model_name, forecast_model_name]:
        full_name = f"{catalog}.{schema}.{model_name}"
        versions = client.search_model_versions(f"name='{full_name}'", order_by=["version_number DESC"])
        if versions:
            latest_version = versions[0].version
            client.set_registered_model_alias(full_name, "champion", latest_version)
            print(f"Promoted {full_name} version {latest_version} to @champion")


# COMMAND ----------

catalog = dbutils.widgets.get("catalog")  # noqa: F821
schema = dbutils.widgets.get("schema")  # noqa: F821
action = dbutils.widgets.get("action") if "action" in [w.name for w in dbutils.widgets.getAll()] else "validate"  # noqa: F821
anomaly_model_name = dbutils.widgets.get("anomaly_model_name")  # noqa: F821
forecast_model_name = dbutils.widgets.get("forecast_model_name")  # noqa: F821

# COMMAND ----------

if action == "promote":
    # Read task values from validate_models task
    anomaly_passed = (
        dbutils.jobs.taskValues.get(  # noqa: F821
            taskKey="validate_models", key="anomaly_validation_passed", default="false"
        )
        == "true"
    )
    forecast_passed = (
        dbutils.jobs.taskValues.get(  # noqa: F821
            taskKey="validate_models", key="forecast_validation_passed", default="false"
        )
        == "true"
    )

    promote_champions(catalog, schema, anomaly_model_name, forecast_model_name, anomaly_passed, forecast_passed)

elif action == "validate":
    # --- Anomaly model validation ---
    full_anomaly_name = f"{catalog}.{schema}.{anomaly_model_name}"
    client = mlflow.tracking.MlflowClient()
    versions = client.search_model_versions(f"name='{full_anomaly_name}'", order_by=["version_number DESC"])

    anomaly_passed = False
    if versions:
        latest = versions[0]
        model_uri = f"models:/{full_anomaly_name}/{latest.version}"
        model = mlflow.pyfunc.load_model(model_uri)

        # Load holdout labels
        labels_table = f"{catalog}.{schema}.anomaly_validation_labels"
        try:
            labels_df = spark.read.table(labels_table).toPandas()  # noqa: F821
            if len(labels_df) >= 50:
                scored = model.predict(labels_df)
                results = evaluate_anomaly_predictions(labels_df["true_anomaly"], scored["anomaly_score"])
                anomaly_passed = results["passed"]

                # Write validation results
                result_row = {
                    "model_name": anomaly_model_name,
                    "model_version": str(latest.version),
                    "validation_date": str(date.today()),
                    "precision": results["precision"],
                    "recall": results["recall"],
                    "f1": results["f1"],
                    "passed": results["passed"],
                    "run_id": latest.run_id,
                }
                spark.createDataFrame([result_row]).write.format("delta").mode("append").saveAsTable(  # noqa: F821
                    f"{catalog}.{schema}.model_validation_results"
                )
                print(json.dumps(results, indent=2))
            else:
                print(f"WARNING: {labels_table} has < 50 rows. Skipping validation.")
        except Exception as e:
            print(f"WARNING: Could not load {labels_table}: {e}. Skipping validation.")

    dbutils.jobs.taskValues.set(key="anomaly_validation_passed", value=str(anomaly_passed).lower())  # noqa: F821

    # --- Forecast model validation ---
    forecast_passed = False
    full_forecast_name = f"{catalog}.{schema}.{forecast_model_name}"
    f_versions = client.search_model_versions(f"name='{full_forecast_name}'", order_by=["version_number DESC"])

    if f_versions:
        # Compute MAPE on last 7 days of actuals
        try:
            actuals = (
                spark.read.table(f"{catalog}.{schema}.gold_features")  # noqa: F821
                .filter("feature_ts >= current_timestamp() - INTERVAL 7 DAYS")
                .toPandas()
            )
            if len(actuals) > 0:
                f_uri = f"models:/{full_forecast_name}/{f_versions[0].version}"
                f_model = mlflow.pyfunc.load_model(f_uri)
                input_df = actuals[["network_segment", "feature_ts"]].rename(columns={"feature_ts": "ds"})
                scored = f_model.predict(input_df)
                merged = actuals.merge(
                    scored,
                    left_on=["network_segment", "feature_ts"],
                    right_on=["network_segment", "ds"],
                )
                if len(merged) > 0 and "yhat" in merged.columns:
                    actual_vals = merged["avg_throughput_mbps"].replace(0, np.nan)
                    mape = float(np.mean(np.abs((merged["avg_throughput_mbps"] - merged["yhat"]) / actual_vals)))
                    forecast_passed = mape < 0.15
                    print(f"Forecast MAPE: {mape:.4f}, passed: {forecast_passed}")
        except Exception as e:
            print(f"WARNING: Forecast validation error: {e}")

    dbutils.jobs.taskValues.set(key="forecast_validation_passed", value=str(forecast_passed).lower())  # noqa: F821
    print(f"Anomaly passed: {anomaly_passed}, Forecast passed: {forecast_passed}")
