# Databricks notebook source
# Workflow task: Trigger Provisioning
#
# Reads PENDING orders from silver_orders for today, writes them to the
# provisioning_queue Delta table, and updates the source status to PROVISIONING.

from pyspark.sql import SparkSession
from pyspark.sql.functions import col, current_date, current_timestamp, lit

# COMMAND ----------

catalog = dbutils.widgets.get("catalog")  # noqa: F821
schema = dbutils.widgets.get("schema")  # noqa: F821

spark_session: SparkSession = spark  # noqa: F821
silver_table = f"{catalog}.{schema}.silver_orders"
queue_table = f"{catalog}.{schema}.provisioning_queue"

# COMMAND ----------

# Read today's PENDING orders
pending_orders = spark_session.read.table(silver_table).filter(
    (col("order_status") == "PENDING") & (col("processing_date") == current_date())
)

pending_count = pending_orders.count()
print(f"Found {pending_count} PENDING orders to provision")

if pending_count == 0:
    print("No orders to provision. Exiting.")
    dbutils.notebook.exit("0")  # noqa: F821

# COMMAND ----------

# Write to provisioning queue with metadata columns
queue_df = (
    pending_orders.select(
        "order_id",
        "customer_id",
        "order_timestamp",
        "order_amount_usd",
        "sla_deadline_ts",
        "processing_date",
    )
    .withColumn("provisioning_triggered_ts", current_timestamp())
    .withColumn("provisioning_status", lit("QUEUED"))
    .withColumn("activation_ts", lit(None).cast("timestamp"))
    .withColumn("sla_status", lit(None).cast("string"))
)

queue_df.write.format("delta").mode("append").saveAsTable(queue_table)
print(f"Wrote {pending_count} orders to {queue_table}")

# COMMAND ----------

# Update source orders to PROVISIONING status via MERGE (idempotent on order_id)
spark_session.sql(f"""
    MERGE INTO {silver_table} AS target
    USING (
        SELECT order_id
        FROM {queue_table}
        WHERE provisioning_status = 'QUEUED'
          AND processing_date = current_date()
    ) AS source
    ON target.order_id = source.order_id
    WHEN MATCHED AND target.order_status = 'PENDING'
    THEN UPDATE SET target.order_status = 'PROVISIONING'
""")

print(f"Updated {pending_count} orders to PROVISIONING status in {silver_table}")
