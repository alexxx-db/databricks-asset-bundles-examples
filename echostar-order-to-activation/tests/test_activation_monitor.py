"""Tests for the activation monitor SLA attainment logic.

Tests the pure `compute_sla_attainment` function extracted from the
workflow task notebook. Does NOT import dlt or require Databricks runtime.
"""

from datetime import datetime, timedelta

from pyspark.sql import SparkSession
from pyspark.sql.types import StringType, StructField, StructType, TimestampType

from src.assurance.activation_monitor import compute_sla_attainment


def _make_orders_df(spark: SparkSession, rows: list):
    """Helper to create a test DataFrame with the required schema."""
    schema = StructType(
        [
            StructField("order_id", StringType(), False),
            StructField("sla_deadline_ts", TimestampType(), False),
            StructField("provisioning_status", StringType(), False),
            StructField("activation_ts", TimestampType(), True),
        ]
    )
    return spark.createDataFrame(rows, schema)


class TestComputeSlaAttainment:
    def test_sla_met_when_activation_within_window(self, spark: SparkSession):
        """Orders activated before the SLA deadline should be SLA_MET."""
        now = datetime.now()
        deadline = now + timedelta(hours=24)
        activated_at = now + timedelta(hours=12)  # well within 24h window

        df = _make_orders_df(spark, [("ORD-1", deadline, "QUEUED", activated_at)])
        result = compute_sla_attainment(df, sla_hours=24)
        row = result.collect()[0]
        assert row["sla_status"] == "SLA_MET"

    def test_sla_breached_when_activation_late(self, spark: SparkSession):
        """Orders activated after the SLA deadline should be SLA_BREACHED."""
        now = datetime.now()
        deadline = now + timedelta(hours=24)
        activated_at = now + timedelta(hours=30)  # past 24h window

        df = _make_orders_df(spark, [("ORD-2", deadline, "QUEUED", activated_at)])
        result = compute_sla_attainment(df, sla_hours=24)
        row = result.collect()[0]
        assert row["sla_status"] == "SLA_BREACHED"

    def test_null_activation_ts_is_still_pending(self, spark: SparkSession):
        """Orders with no activation_ts should be marked PENDING."""
        now = datetime.now()
        deadline = now + timedelta(hours=24)

        df = _make_orders_df(spark, [("ORD-3", deadline, "QUEUED", None)])
        result = compute_sla_attainment(df, sla_hours=24)
        row = result.collect()[0]
        assert row["sla_status"] == "PENDING"

    def test_multiple_orders_mixed_status(self, spark: SparkSession):
        """Multiple orders should each get the correct SLA status."""
        now = datetime.now()
        deadline = now + timedelta(hours=24)

        df = _make_orders_df(
            spark,
            [
                ("ORD-A", deadline, "QUEUED", now + timedelta(hours=12)),  # MET
                ("ORD-B", deadline, "QUEUED", now + timedelta(hours=30)),  # BREACHED
                ("ORD-C", deadline, "QUEUED", None),  # PENDING
            ],
        )
        result = compute_sla_attainment(df, sla_hours=24)
        statuses = {r["order_id"]: r["sla_status"] for r in result.collect()}
        assert statuses["ORD-A"] == "SLA_MET"
        assert statuses["ORD-B"] == "SLA_BREACHED"
        assert statuses["ORD-C"] == "PENDING"

    def test_activation_exactly_at_deadline_is_met(self, spark: SparkSession):
        """Activation exactly at the deadline should be SLA_MET (<=)."""
        now = datetime.now()
        deadline = now + timedelta(hours=24)

        df = _make_orders_df(spark, [("ORD-E", deadline, "QUEUED", deadline)])
        result = compute_sla_attainment(df, sla_hours=24)
        row = result.collect()[0]
        assert row["sla_status"] == "SLA_MET"
