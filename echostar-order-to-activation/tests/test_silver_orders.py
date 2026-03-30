"""Tests for the silver orders transformation logic.

Tests the pure `transform_silver` function extracted from the DLT notebook.
Does NOT import dlt — all testable logic is in the helper function.
"""

from datetime import timedelta

from pyspark.sql.functions import col
from pyspark.sql.types import DecimalType

from src.ingestion.silver_orders import transform_silver


class TestTransformSilver:
    def test_null_order_id_is_preserved(self, sample_orders_df):
        """transform_silver does not filter rows — DLT expectations do that.

        The function only applies type casts and computed columns.
        Null order_id rows should pass through (DLT expect_or_drop handles filtering).
        """
        result = transform_silver(sample_orders_df, sla_target_hours=24)
        null_ids = result.filter(col("order_id").isNull()).count()
        # The null row from sample data should still be present
        assert null_ids >= 1

    def test_sla_deadline_calculated(self, sample_orders_df):
        """sla_deadline_ts should be order_timestamp + N hours."""
        result = transform_silver(sample_orders_df, sla_target_hours=24)
        row = result.filter(col("order_id") == "ORD-001").collect()[0]
        expected_deadline = row["order_timestamp"] + timedelta(hours=24)
        assert row["sla_deadline_ts"] == expected_deadline

    def test_sla_deadline_respects_custom_hours(self, sample_orders_df):
        """SLA deadline should use the provided sla_target_hours."""
        result = transform_silver(sample_orders_df, sla_target_hours=48)
        row = result.filter(col("order_id") == "ORD-001").collect()[0]
        expected_deadline = row["order_timestamp"] + timedelta(hours=48)
        assert row["sla_deadline_ts"] == expected_deadline

    def test_schema_output_columns(self, sample_orders_df):
        """Output DataFrame must contain all expected computed columns."""
        result = transform_silver(sample_orders_df, sla_target_hours=24)
        columns = set(result.columns)
        assert "sla_deadline_ts" in columns
        assert "processing_date" in columns
        assert "order_amount_usd" in columns
        assert "order_timestamp" in columns

    def test_order_amount_cast_to_decimal(self, sample_orders_df):
        """order_amount_usd should be cast to DecimalType(12, 2)."""
        result = transform_silver(sample_orders_df, sla_target_hours=24)
        amount_field = next(f for f in result.schema.fields if f.name == "order_amount_usd")
        assert isinstance(amount_field.dataType, DecimalType)
