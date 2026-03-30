# Databricks notebook source
# Scoring: Demand Forecasting
#
# Loads the @champion forecast model and generates 24h-ahead demand
# forecasts per network segment. Writes to demand_forecast via Delta MERGE.

from __future__ import annotations

import json

import mlflow
import pandas as pd
from pyspark.sql import SparkSession

# COMMAND ----------

catalog = dbutils.widgets.get("catalog")  # noqa: F821
schema = dbutils.widgets.get("schema")  # noqa: F821
model_name = dbutils.widgets.get("model_name")  # noqa: F821
model_alias = dbutils.widgets.get("model_alias")  # noqa: F821
forecast_horizon_hours = int(dbutils.widgets.get("forecast_horizon_hours"))  # noqa: F821

spark_session: SparkSession = spark  # noqa: F821
full_model_name = f"{catalog}.{schema}.{model_name}"
model_uri = f"models:/{full_model_name}@{model_alias}"
forecast_table = f"{catalog}.{schema}.demand_forecast"
gold_table = f"{catalog}.{schema}.gold_features"

# COMMAND ----------

# Load model
print(f"Loading forecast model: {model_uri}")
model = mlflow.pyfunc.load_model(model_uri)

# Get distinct network segments from gold_features
segments = [
    row["network_segment"]
    for row in spark_session.read.table(gold_table).select("network_segment").distinct().collect()
]
print(f"Forecasting for {len(segments)} segments: {segments}")

# COMMAND ----------

# Build future DataFrame: next forecast_horizon_hours at 15-min granularity
now = pd.Timestamp.now(tz="UTC")
future_ts = pd.date_range(start=now, periods=forecast_horizon_hours * 4, freq="15min")

future_rows = []
for segment in segments:
    for ts in future_ts:
        future_rows.append({"network_segment": segment, "ds": ts})

future_df = pd.DataFrame(future_rows)

# COMMAND ----------

# Score
forecasts = model.predict(future_df)

# Add capacity_mbps by joining from latest gold_features per segment
capacity_df = spark_session.read.table(gold_table).groupBy("network_segment").agg({"utilization_pct": "avg"}).toPandas()

# Merge capacity data
forecasts = forecasts.rename(columns={"ds": "forecast_horizon_ts", "yhat": "forecasted_demand_mbps"})
forecasts["capacity_mbps"] = 1000.0  # default capacity; override from reference data
forecasts["headroom_pct"] = (
    100.0 * (1 - forecasts["forecasted_demand_mbps"] / forecasts["capacity_mbps"].replace(0, float("nan")))
).round(2)
forecasts["scored_at"] = pd.Timestamp.now(tz="UTC")

# COMMAND ----------

# Write to Delta via MERGE on (network_segment, forecast_horizon_ts)
forecast_spark_df = spark_session.createDataFrame(forecasts)
forecast_spark_df.createOrReplaceTempView("new_forecasts")

spark_session.sql(f"""
    MERGE INTO {forecast_table} AS target
    USING new_forecasts AS source
    ON target.network_segment = source.network_segment
       AND target.forecast_horizon_ts = source.forecast_horizon_ts
    WHEN MATCHED THEN UPDATE SET *
    WHEN NOT MATCHED THEN INSERT *
""")

low_headroom = forecasts[forecasts["headroom_pct"] < 15.0]
print(
    json.dumps(
        {
            "segments_forecast": len(segments),
            "forecast_rows": len(forecasts),
            "segments_below_headroom": len(low_headroom["network_segment"].unique()),
        },
        indent=2,
    )
)
