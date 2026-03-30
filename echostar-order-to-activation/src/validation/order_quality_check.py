# Databricks notebook source
# Workflow task: Order Quality Check
#
# Reads today's silver orders and counts bad/failed records.
# Sets the `bad_records` task value for conditional branching:
# - bad_records > 0 → quarantine path
# - bad_records == 0 → provisioning path

import json
from datetime import date

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql.functions import col, current_date

try:
    from databricks.sdk.runtime import dbutils as _dbutils
except ImportError:
    _dbutils = None


def _get_dbutils():
    """Return dbutils if available, else None (for local testing)."""
    return _dbutils


def compute_bad_record_count(df: DataFrame) -> dict:
    """Compute the number of bad records in today's silver orders.

    A record is considered "bad" if:
    - order_status is 'FAILED'
    - order_id is null (should not happen after silver cleaning, but defensive)
    - customer_id is null

    Args:
        df: Silver orders DataFrame filtered to today's processing_date.

    Returns:
        Summary dict with total_orders, bad_records, and pass_rate_pct.
    """
    total = df.count()
    bad = df.filter(
        col("order_status").eqNullSafe("FAILED") | col("order_id").isNull() | col("customer_id").isNull()
    ).count()

    pass_rate = round((total - bad) / total * 100, 2) if total > 0 else 100.0

    return {
        "date": str(date.today()),
        "total_orders": total,
        "bad_records": bad,
        "pass_rate_pct": pass_rate,
    }


# COMMAND ----------

catalog = dbutils.widgets.get("catalog")  # noqa: F821
schema = dbutils.widgets.get("schema")  # noqa: F821

spark_session: SparkSession = spark  # noqa: F821
table_name = f"{catalog}.{schema}.silver_orders"

print(f"Reading today's orders from: {table_name}")

today_orders = spark_session.read.table(table_name).filter(col("processing_date") == current_date())

summary = compute_bad_record_count(today_orders)

# Log structured summary
print(json.dumps(summary, indent=2))

# Set task value for downstream conditional branching.
# The branch_on_quality condition task reads this via:
#   {{tasks.order_quality_check.values.bad_records}}
dbutils.jobs.taskValues.set(key="bad_records", value=summary["bad_records"])  # noqa: F821

if summary["bad_records"] > 0:
    print(f"WARNING: {summary['bad_records']} bad records detected. Quarantine path will fire.")
else:
    print("All records passed quality checks. Provisioning path will fire.")
