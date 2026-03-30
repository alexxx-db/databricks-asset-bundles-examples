# Databricks notebook source
# Lakeflow Declarative Pipeline: Silver Orders
#
# Validates and cleans bronze order events using DLT Expectations.
# Rows that fail data quality checks are dropped (expect_or_drop).
# Adds computed columns: sla_deadline_ts, processing_date.

try:
    import dlt
except ImportError:
    from src.ingestion import _dlt_stub as dlt  # noqa: F401

from pyspark.sql import DataFrame
from pyspark.sql.functions import col, expr, to_date
from pyspark.sql.types import DecimalType, TimestampType


def transform_silver(df: DataFrame, sla_target_hours: int = 24) -> DataFrame:
    """Apply silver-layer transformations to order data.

    This function is extracted as a pure function so it can be tested
    without the DLT runtime. The DLT table definition below calls this
    function on the streaming input.

    Args:
        df: Input DataFrame with bronze order columns.
        sla_target_hours: SLA window in hours for provisioning deadline.

    Returns:
        Cleaned DataFrame with type casts and computed SLA columns.
    """
    return (
        df.withColumn("order_timestamp", col("order_timestamp").cast(TimestampType()))
        .withColumn("order_amount_usd", col("order_amount_usd").cast(DecimalType(12, 2)))
        .withColumn(
            "sla_deadline_ts",
            col("order_timestamp") + expr(f"INTERVAL {int(sla_target_hours)} HOURS"),
        )
        .withColumn("processing_date", to_date(col("order_timestamp")))
    )


@dlt.expect_or_drop("valid_order_id", "order_id IS NOT NULL")
@dlt.expect_or_drop("valid_customer_id", "customer_id IS NOT NULL")
@dlt.expect_or_drop(
    "valid_order_status",
    "order_status IN ('PENDING','PROVISIONING','ACTIVATED','FAILED','CANCELLED')",
)
@dlt.expect_or_drop(
    "valid_order_ts",
    "order_timestamp IS NOT NULL AND order_timestamp <= current_timestamp()",
)
@dlt.expect_or_drop("positive_amount", "order_amount_usd >= 0")
@dlt.table(
    name="silver_orders",
    comment="Validated and cleaned order events with SLA deadline",
    table_properties={"quality": "silver"},
)
def silver_orders() -> DataFrame:
    """Transform bronze orders into validated silver records.

    DLT Expectations enforce data quality constraints:
    - Non-null order_id and customer_id
    - Valid order status from the allowed enum
    - Order timestamp not null and not in the future
    - Non-negative order amount

    Rows failing any expectation are dropped (expect_or_drop).
    """
    sla_hours = int(spark.conf.get("sla_target_hours", "24"))  # noqa: F821
    bronze = dlt.read_stream("bronze_orders")
    return transform_silver(bronze, sla_hours)
