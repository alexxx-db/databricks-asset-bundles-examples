# Databricks notebook source
# Workflow task: Quarantine Bad Orders
#
# Conditional branch task that fires when order_quality_check detects
# bad_records > 0. Reads failed/invalid records and writes them to a
# quarantine table for investigation.

import json

from pyspark.sql import SparkSession
from pyspark.sql.functions import col, current_date, current_timestamp, lit, struct, to_json

# COMMAND ----------

catalog = dbutils.widgets.get("catalog")  # noqa: F821
schema = dbutils.widgets.get("schema")  # noqa: F821

spark_session: SparkSession = spark  # noqa: F821
silver_table = f"{catalog}.{schema}.silver_orders"
quarantine_table = f"{catalog}.{schema}.quarantined_orders"

# COMMAND ----------

# Read the bad_records count from the upstream quality check task
bad_records_count = dbutils.jobs.taskValues.get(  # noqa: F821
    taskKey="order_quality_check",
    key="bad_records",
    default=0,
)
print(f"Upstream reported {bad_records_count} bad records")

# COMMAND ----------

# Read failed orders from today
failed_orders = spark_session.read.table(silver_table).filter(
    (col("processing_date") == current_date())
    & (col("order_status").eqNullSafe("FAILED") | col("order_id").isNull() | col("customer_id").isNull())
)

failed_count = failed_orders.count()
print(f"Found {failed_count} failed/invalid orders to quarantine")

# COMMAND ----------

if failed_count > 0:
    quarantine_df = failed_orders.select(
        col("order_id"),
        lit("FAILED_QUALITY_CHECK").alias("failure_reason"),
        to_json(struct("*")).alias("raw_payload"),
        current_timestamp().alias("quarantine_ts"),
    )

    quarantine_df.write.format("delta").mode("append").saveAsTable(quarantine_table)
    print(f"Wrote {failed_count} records to {quarantine_table}")

# COMMAND ----------

# Build alert payload (mock — log only, no external HTTP call)
alert_payload = {
    "alert_type": "order_quality_quarantine",
    "date": str(current_date()),
    "quarantined_count": failed_count,
    "upstream_bad_records": bad_records_count,
    "quarantine_table": quarantine_table,
    "action_required": "Review quarantined orders and reprocess or discard.",
}

print("\n--- Alert Payload (mock) ---")
print(json.dumps(alert_payload, indent=2, default=str))
