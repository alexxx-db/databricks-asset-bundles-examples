"""Tests for the order quality check logic.

Tests the pure `compute_bad_record_count` function extracted from the
workflow task notebook. Does NOT import dlt or require Databricks runtime.
"""

from pyspark.sql import SparkSession
from pyspark.sql.functions import col

from src.validation.order_quality_check import compute_bad_record_count


class TestComputeBadRecordCount:
    def test_no_bad_records_in_clean_data(self, spark: SparkSession, sample_orders_df):
        """Clean rows (valid status, non-null IDs) should yield 0 bad records."""
        clean_df = sample_orders_df.filter(
            col("order_id").isNotNull()
            & col("customer_id").isNotNull()
            & col("order_status").isin("PENDING", "PROVISIONING", "ACTIVATED", "CANCELLED")
        )
        result = compute_bad_record_count(clean_df)
        assert result["bad_records"] == 0
        assert result["pass_rate_pct"] == 100.0

    def test_detects_failed_status_records(self, sample_orders_df):
        """Rows with order_status = 'FAILED' should be counted as bad."""
        result = compute_bad_record_count(sample_orders_df)
        # sample_orders_df has 2 FAILED + 1 null order_id + 1 null customer_id = at least 2
        assert result["bad_records"] >= 2

    def test_detects_null_order_id(self, spark: SparkSession):
        """Rows with null order_id should be counted as bad."""
        df = spark.createDataFrame(
            [(None, "C1", "PENDING"), ("O2", "C2", "PENDING")],
            ["order_id", "customer_id", "order_status"],
        )
        result = compute_bad_record_count(df)
        assert result["bad_records"] == 1
        assert result["total_orders"] == 2

    def test_summary_json_structure(self, sample_orders_df):
        """Summary dict should have required keys."""
        result = compute_bad_record_count(sample_orders_df)
        assert "date" in result
        assert "total_orders" in result
        assert "bad_records" in result
        assert "pass_rate_pct" in result
        assert isinstance(result["pass_rate_pct"], float)

    def test_empty_dataframe(self, spark: SparkSession):
        """Empty DataFrame should return 0 bad records and 100% pass rate."""
        df = spark.createDataFrame([], "order_id STRING, customer_id STRING, order_status STRING")
        result = compute_bad_record_count(df)
        assert result["bad_records"] == 0
        assert result["total_orders"] == 0
        assert result["pass_rate_pct"] == 100.0
