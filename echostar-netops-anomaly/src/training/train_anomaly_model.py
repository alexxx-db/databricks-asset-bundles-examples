# Databricks notebook source
# Training: IsolationForest Anomaly Detector
#
# Trains an IsolationForest on the gold feature table, wraps it in a
# pyfunc model that outputs [0,1] anomaly scores, logs to MLflow, and
# registers to Unity Catalog.

from __future__ import annotations

import json
import os
from typing import Any

import mlflow
import numpy as np
import pandas as pd
from mlflow.models import infer_signature
from sklearn.ensemble import IsolationForest

from src.features.feature_engineering import build_anomaly_feature_matrix


class AnomalyDetectorWrapper(mlflow.pyfunc.PythonModel):
    """MLflow pyfunc wrapper that converts IsolationForest output to [0,1] scores.

    IsolationForest.decision_function returns negative values for anomalies.
    We apply sigmoid rescaling: score = 1 / (1 + exp(decision_function))
    so higher score = more anomalous.
    """

    def __init__(self, model: IsolationForest, feature_names: list[str]) -> None:
        self.model = model
        self.feature_names = feature_names

    def predict(self, context: Any, model_input: pd.DataFrame) -> pd.DataFrame:
        """Score input features and return anomaly scores.

        Args:
            context: MLflow context (unused).
            model_input: DataFrame with feature columns matching training.

        Returns:
            DataFrame with columns: anomaly_score (float 0-1), is_anomaly (bool).
        """
        X = model_input[self.feature_names].values
        decision_scores = self.model.decision_function(X)
        anomaly_scores = 1.0 / (1.0 + np.exp(decision_scores))
        is_anomaly = self.model.predict(X) == -1

        return pd.DataFrame(
            {
                "anomaly_score": anomaly_scores.astype(float),
                "is_anomaly": is_anomaly.astype(bool),
            }
        )


def fit_anomaly_model(
    X: pd.DataFrame,
    n_estimators: int = 200,
    contamination: float = 0.05,
) -> IsolationForest:
    """Fit an IsolationForest on the feature matrix.

    Extracted as a pure function for testability.

    Args:
        X: Feature matrix (numeric columns only, no NaN).
        n_estimators: Number of trees in the forest.
        contamination: Expected fraction of anomalies in training data.

    Returns:
        Fitted IsolationForest model.
    """
    model = IsolationForest(
        n_estimators=n_estimators,
        contamination=contamination,
        random_state=42,
        n_jobs=-1,
    )
    model.fit(X.values)
    return model


# COMMAND ----------

# Entry point — runs when executed as a notebook task
catalog = dbutils.widgets.get("catalog")  # noqa: F821
schema = dbutils.widgets.get("schema")  # noqa: F821
experiment_name = dbutils.widgets.get("experiment_name")  # noqa: F821
model_name = dbutils.widgets.get("model_name")  # noqa: F821

mlflow.set_experiment(experiment_name)
full_model_name = f"{catalog}.{schema}.{model_name}"

# COMMAND ----------

# Read training features — WARNING: .toPandas() collects to driver.
# For very large datasets (>10M rows), use mlflow.pyfunc.spark_udf for scoring instead.
features_df = spark.read.table(f"{catalog}.{schema}.training_features").toPandas()  # noqa: F821

FEATURE_COLS = [
    "avg_throughput_mbps",
    "p95_throughput_mbps",
    "avg_latency_ms",
    "p99_latency_ms",
    "avg_packet_loss_pct",
    "avg_error_rate_pct",
    "max_active_sessions",
    "avg_signal_strength_dbm",
    "event_count",
    "sla_critical_count",
    "utilization_pct",
]

available_cols = [c for c in FEATURE_COLS if c in features_df.columns]
X, final_feature_names = build_anomaly_feature_matrix(features_df, available_cols)

# COMMAND ----------

with mlflow.start_run(run_name="anomaly_detector_training") as run:
    n_estimators = 200
    contamination = 0.05

    model = fit_anomaly_model(X, n_estimators=n_estimators, contamination=contamination)
    wrapper = AnomalyDetectorWrapper(model, final_feature_names)

    # Log params and metrics
    mlflow.log_params(
        {
            "n_estimators": n_estimators,
            "contamination": contamination,
            "training_rows": len(X),
            "feature_count": len(final_feature_names),
        }
    )

    sample_scores = wrapper.predict(None, X.head(100))
    mlflow.log_metrics(
        {
            "mean_anomaly_score": float(sample_scores["anomaly_score"].mean()),
            "anomaly_fraction": float(sample_scores["is_anomaly"].mean()),
        }
    )

    # Log feature names as artifact
    mlflow.log_dict({"feature_names": final_feature_names}, "feature_names.json")

    # Log model with signature
    input_example = X.head(5)
    signature = infer_signature(input_example, wrapper.predict(None, input_example))
    mlflow.pyfunc.log_model(
        artifact_path="model",
        python_model=wrapper,
        input_example=input_example,
        signature=signature,
    )

    # Register to UC
    model_version = mlflow.register_model(f"runs:/{run.info.run_id}/model", full_model_name)

    # Tag the version
    client = mlflow.tracking.MlflowClient()
    git_commit = os.environ.get("BUNDLE_GIT_COMMIT", "unknown")
    client.set_model_version_tag(full_model_name, model_version.version, "training_rows", str(len(X)))
    client.set_model_version_tag(full_model_name, model_version.version, "git_commit", git_commit)
    client.set_model_version_tag(full_model_name, model_version.version, "contamination", str(contamination))

    summary = {
        "model_uri": f"models:/{full_model_name}/{model_version.version}",
        "version": model_version.version,
        "run_id": run.info.run_id,
    }
    print(json.dumps(summary, indent=2))
