"""Pytest fixtures for the order-to-activation test suite."""

from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest
from pyspark.sql import SparkSession
from pyspark.sql.types import (
    DecimalType,
    StringType,
    StructField,
    StructType,
    TimestampType,
)


@pytest.fixture(scope="session")
def spark() -> SparkSession:
    """Create a local SparkSession for testing."""
    return (
        SparkSession.builder.master("local[*]")
        .appName("order-to-activation-tests")
        .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
        .config(
            "spark.sql.catalog.spark_catalog",
            "org.apache.spark.sql.delta.catalog.DeltaCatalog",
        )
        .config("spark.sql.shuffle.partitions", "1")
        .getOrCreate()
    )


@pytest.fixture
def sample_orders_df(spark: SparkSession):
    """Create a DataFrame of 20 synthetic order rows for testing.

    Covers all order_status values, includes rows with nulls to trigger
    DQ failures, and uses timestamps within the last 24 hours.
    """
    now = datetime.now()
    base_ts = now - timedelta(hours=12)

    schema = StructType(
        [
            StructField("order_id", StringType(), True),
            StructField("customer_id", StringType(), True),
            StructField("order_status", StringType(), True),
            StructField("order_timestamp", TimestampType(), True),
            StructField("order_amount_usd", DecimalType(12, 2), True),
            StructField("activation_ts", TimestampType(), True),
            StructField("service_type", StringType(), True),
        ]
    )

    rows = [
        # Normal PENDING orders (5)
        ("ORD-001", "CUST-001", "PENDING", base_ts, 49.99, None, "internet"),
        ("ORD-002", "CUST-002", "PENDING", base_ts + timedelta(minutes=10), 79.99, None, "tv"),
        ("ORD-003", "CUST-003", "PENDING", base_ts + timedelta(minutes=20), 29.99, None, "phone"),
        ("ORD-004", "CUST-004", "PENDING", base_ts + timedelta(minutes=30), 99.99, None, "bundle"),
        ("ORD-005", "CUST-005", "PENDING", base_ts + timedelta(minutes=40), 59.99, None, "internet"),
        # PROVISIONING orders (3)
        ("ORD-006", "CUST-006", "PROVISIONING", base_ts - timedelta(hours=2), 49.99, None, "tv"),
        ("ORD-007", "CUST-007", "PROVISIONING", base_ts - timedelta(hours=3), 79.99, None, "internet"),
        ("ORD-008", "CUST-008", "PROVISIONING", base_ts - timedelta(hours=4), 29.99, None, "phone"),
        # ACTIVATED orders — SLA met (3)
        (
            "ORD-009",
            "CUST-009",
            "ACTIVATED",
            base_ts - timedelta(hours=6),
            49.99,
            base_ts - timedelta(hours=2),
            "internet",
        ),
        (
            "ORD-010",
            "CUST-010",
            "ACTIVATED",
            base_ts - timedelta(hours=8),
            79.99,
            base_ts - timedelta(hours=4),
            "tv",
        ),
        (
            "ORD-011",
            "CUST-011",
            "ACTIVATED",
            base_ts - timedelta(hours=10),
            29.99,
            base_ts - timedelta(hours=6),
            "phone",
        ),
        # ACTIVATED orders — SLA breached (2)
        (
            "ORD-012",
            "CUST-012",
            "ACTIVATED",
            base_ts - timedelta(hours=30),
            49.99,
            base_ts - timedelta(hours=2),
            "internet",
        ),
        (
            "ORD-013",
            "CUST-013",
            "ACTIVATED",
            base_ts - timedelta(hours=28),
            79.99,
            base_ts - timedelta(hours=1),
            "tv",
        ),
        # FAILED orders (2)
        ("ORD-014", "CUST-014", "FAILED", base_ts + timedelta(minutes=50), 99.99, None, "bundle"),
        ("ORD-015", "CUST-015", "FAILED", base_ts + timedelta(hours=1), 59.99, None, "internet"),
        # CANCELLED orders (2)
        ("ORD-016", "CUST-016", "CANCELLED", base_ts + timedelta(hours=2), 49.99, None, "tv"),
        ("ORD-017", "CUST-017", "CANCELLED", base_ts + timedelta(hours=3), 29.99, None, "phone"),
        # Rows with nulls to trigger DQ failures (3)
        (None, "CUST-018", "PENDING", base_ts, 49.99, None, "internet"),
        ("ORD-019", None, "PENDING", base_ts, 79.99, None, "tv"),
        ("ORD-020", "CUST-020", "BOGUS", base_ts, 29.99, None, "phone"),
    ]

    return spark.createDataFrame(rows, schema)


@pytest.fixture
def mock_dbutils():
    """Mock dbutils for task value operations."""
    mock = MagicMock()
    mock.jobs.taskValues.set = MagicMock()
    mock.jobs.taskValues.get = MagicMock(return_value=0)
    return mock
