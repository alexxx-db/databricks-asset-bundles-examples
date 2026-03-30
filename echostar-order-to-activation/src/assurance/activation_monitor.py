# Databricks notebook source
# Workflow task: Activation Monitor
#
# Checks provisioned orders for activation status and computes SLA attainment.
# Updates provisioning_queue with activation_ts and sla_status.

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql.functions import col, when

try:
    from databricks.sdk.runtime import dbutils as _dbutils
except ImportError:
    _dbutils = None

# COMMAND ----------


def compute_sla_attainment(orders_df: DataFrame, sla_hours: int = 24) -> DataFrame:
    """Compute SLA attainment for provisioned orders.

    For each order, determines:
    - SLA_MET: activation_ts exists and is before sla_deadline_ts
    - SLA_BREACHED: activation_ts exists and is after sla_deadline_ts
    - PENDING: activation_ts is null (not yet activated)

    Args:
        orders_df: DataFrame with order_id, activation_ts, sla_deadline_ts.
        sla_hours: SLA window in hours (used for documentation only, the
            deadline is already computed in silver).

    Returns:
        DataFrame with computed sla_status column.
    """
    return orders_df.withColumn(
        "sla_status",
        when(col("activation_ts").isNull(), "PENDING")
        .when(col("activation_ts") <= col("sla_deadline_ts"), "SLA_MET")
        .otherwise("SLA_BREACHED"),
    )


# COMMAND ----------

catalog = dbutils.widgets.get("catalog")  # noqa: F821
schema = dbutils.widgets.get("schema")  # noqa: F821
sla_target_hours = int(dbutils.widgets.get("sla_target_hours"))  # noqa: F821

spark_session: SparkSession = spark  # noqa: F821
queue_table = f"{catalog}.{schema}.provisioning_queue"
silver_table = f"{catalog}.{schema}.silver_orders"

# COMMAND ----------

# Read queued/in-progress orders
queued_orders = spark_session.read.table(queue_table).filter(col("provisioning_status").isin("QUEUED", "IN_PROGRESS"))

queued_count = queued_orders.count()
print(f"Checking {queued_count} orders in provisioning queue")

if queued_count == 0:
    print("No orders pending activation. Exiting.")
    dbutils.jobs.taskValues.set(key="sla_breach_count", value=0)  # noqa: F821
    dbutils.notebook.exit("0")  # noqa: F821

# COMMAND ----------

# Join with silver_orders to pick up activation_ts (set by external provisioning system)
joined = (
    queued_orders.alias("q")
    .join(
        spark_session.read.table(silver_table).alias("s"),
        col("q.order_id") == col("s.order_id"),
        "left",
    )
    .select(
        col("q.order_id"),
        col("q.sla_deadline_ts"),
        col("q.provisioning_status"),
        col("s.activation_ts"),
    )
)

# Compute SLA attainment
attainment = compute_sla_attainment(joined, sla_target_hours)

# COMMAND ----------

# Collect summary stats
sla_met = attainment.filter(col("sla_status") == "SLA_MET").count()
sla_breached = attainment.filter(col("sla_status") == "SLA_BREACHED").count()
still_pending = attainment.filter(col("sla_status") == "PENDING").count()

print(f"SLA Met:      {sla_met}")
print(f"SLA Breached: {sla_breached}")
print(f"Still Pending: {still_pending}")

# COMMAND ----------

# Update provisioning_queue via MERGE
attainment.createOrReplaceTempView("sla_results")

spark_session.sql(f"""
    MERGE INTO {queue_table} AS target
    USING sla_results AS source
    ON target.order_id = source.order_id
    WHEN MATCHED AND source.activation_ts IS NOT NULL
    THEN UPDATE SET
        target.activation_ts = source.activation_ts,
        target.sla_status = source.sla_status,
        target.provisioning_status = 'COMPLETED'
""")

print("Updated provisioning_queue with SLA status")

# Set task value for downstream context
dbutils.jobs.taskValues.set(key="sla_breach_count", value=sla_breached)  # noqa: F821
