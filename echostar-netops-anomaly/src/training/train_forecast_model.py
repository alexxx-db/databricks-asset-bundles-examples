# Databricks notebook source
# Training: Prophet Demand Forecaster
#
# Fits a Prophet model per network segment on rolling 90-day demand data.
# Produces 24h-ahead forecasts. Logs to MLflow and registers to UC.

from __future__ import annotations

import json
import os
from typing import Any

import mlflow
import pandas as pd
from mlflow.models import infer_signature

from src.features.feature_engineering import build_forecast_dataframe

try:
    from prophet import Prophet
    from prophet.diagnostics import cross_validation, performance_metrics
except ImportError:
    Prophet = None


class ForecastWrapper(mlflow.pyfunc.PythonModel):
    """MLflow pyfunc wrapper for per-segment Prophet forecasting.

    Accepts a DataFrame with [network_segment, ds] columns and returns
    [network_segment, ds, yhat, yhat_lower, yhat_upper].
    """

    def __init__(self, models: dict[str, Any]) -> None:
        self.models = models  # {segment_name: fitted Prophet model}

    def predict(self, context: Any, model_input: pd.DataFrame) -> pd.DataFrame:
        """Generate forecasts for the given segments and timestamps.

        Args:
            context: MLflow context (unused).
            model_input: DataFrame with 'network_segment' and 'ds' columns.

        Returns:
            DataFrame with forecast columns added.
        """
        results = []
        for segment, group_df in model_input.groupby("network_segment"):
            segment_str = str(segment)
            if segment_str not in self.models:
                continue
            prophet_model = self.models[segment_str]
            future = pd.DataFrame({"ds": pd.to_datetime(group_df["ds"])})
            forecast = prophet_model.predict(future)
            forecast["network_segment"] = segment_str
            results.append(forecast[["network_segment", "ds", "yhat", "yhat_lower", "yhat_upper"]])

        if not results:
            return pd.DataFrame(columns=["network_segment", "ds", "yhat", "yhat_lower", "yhat_upper"])
        return pd.concat(results, ignore_index=True)


def fit_forecast_model(
    segment_data: dict[str, pd.DataFrame],
) -> dict[str, Any]:
    """Fit Prophet models per segment.

    Args:
        segment_data: Dict mapping segment name to Prophet-ready DataFrame
            with ['ds', 'y'] columns.

    Returns:
        Dict mapping segment name to fitted Prophet model.
    """
    models = {}
    for segment, df in segment_data.items():
        if len(df) < 14:  # need at least 2 weeks of data
            continue
        m = Prophet(
            weekly_seasonality=True,
            daily_seasonality=True,
            yearly_seasonality=False,
            changepoint_prior_scale=0.05,
        )
        m.fit(df)
        models[segment] = m
    return models


# COMMAND ----------

catalog = dbutils.widgets.get("catalog")  # noqa: F821
schema = dbutils.widgets.get("schema")  # noqa: F821
experiment_name = dbutils.widgets.get("experiment_name")  # noqa: F821
model_name = dbutils.widgets.get("model_name")  # noqa: F821

mlflow.set_experiment(experiment_name)
full_model_name = f"{catalog}.{schema}.{model_name}"

# COMMAND ----------

features_df = spark.read.table(f"{catalog}.{schema}.training_features").toPandas()  # noqa: F821

segment_data = build_forecast_dataframe(
    features_df,
    ts_col="feature_ts",
    value_col="avg_throughput_mbps",
    group_col="network_segment",
)

# COMMAND ----------

with mlflow.start_run(run_name="demand_forecaster_training") as run:
    models = fit_forecast_model(segment_data)
    wrapper = ForecastWrapper(models)

    mlflow.log_params(
        {
            "segments_trained": len(models),
            "forecast_horizon_hours": 24,
            "changepoint_prior_scale": 0.05,
        }
    )

    # Cross-validation MAPE per segment
    mape_scores = {}
    for segment, m in models.items():
        try:
            cv_results = cross_validation(m, initial="60 days", period="7 days", horizon="24 hours")
            perf = performance_metrics(cv_results)
            mape_scores[segment] = float(perf["mape"].mean())
        except Exception:
            mape_scores[segment] = float("nan")

    avg_mape = pd.Series(mape_scores).dropna().mean()
    mlflow.log_metric("avg_mape", float(avg_mape) if not pd.isna(avg_mape) else 0.0)
    mlflow.log_dict(mape_scores, "mape_per_segment.json")

    # Log model
    sample_input = pd.DataFrame(
        {
            "network_segment": [list(models.keys())[0]] if models else ["unknown"],
            "ds": [pd.Timestamp.now()],
        }
    )
    try:
        sample_output = wrapper.predict(None, sample_input)
        signature = infer_signature(sample_input, sample_output)
    except Exception:
        signature = None

    mlflow.pyfunc.log_model(
        artifact_path="model",
        python_model=wrapper,
        signature=signature,
    )

    model_version = mlflow.register_model(f"runs:/{run.info.run_id}/model", full_model_name)

    client = mlflow.tracking.MlflowClient()
    client.set_model_version_tag(full_model_name, model_version.version, "segments_trained", str(len(models)))
    client.set_model_version_tag(full_model_name, model_version.version, "avg_mape", f"{avg_mape:.4f}")
    client.set_model_version_tag(
        full_model_name, model_version.version, "git_commit", os.environ.get("BUNDLE_GIT_COMMIT", "unknown")
    )

    summary = {
        "model_uri": f"models:/{full_model_name}/{model_version.version}",
        "version": model_version.version,
        "run_id": run.info.run_id,
        "avg_mape": avg_mape,
    }
    print(json.dumps(summary, indent=2, default=str))
