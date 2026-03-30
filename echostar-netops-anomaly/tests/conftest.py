"""Pytest fixtures for the netops-anomaly test suite."""

from datetime import datetime, timedelta
from unittest.mock import MagicMock

import numpy as np
import pandas as pd
import pytest


@pytest.fixture(scope="session")
def spark():
    """Create a local SparkSession for testing (if PySpark is available)."""
    try:
        from pyspark.sql import SparkSession

        return (
            SparkSession.builder.master("local[*]")
            .appName("netops-anomaly-tests")
            .config("spark.sql.shuffle.partitions", "1")
            .getOrCreate()
        )
    except ImportError:
        return None


@pytest.fixture
def sample_features_df() -> pd.DataFrame:
    """200-row pandas DataFrame of windowed feature aggregates.

    Simulates output of gold_features with 5 towers, 3 segments, and
    realistic KPI ranges. ~10% of rows have deliberately anomalous values.
    """
    np.random.seed(42)
    n = 200
    now = datetime.now()
    towers = [f"TOWER-{i:03d}" for i in range(5)]
    segments = ["5G-NR", "LTE", "DISH-Home"]

    rows = []
    for i in range(n):
        is_anomalous = i < 20  # first 10% are anomalous
        rows.append(
            {
                "element_id": f"EL-{i:04d}",
                "tower_id": towers[i % 5],
                "network_segment": segments[i % 3],
                "feature_ts": now - timedelta(minutes=15 * (n - i)),
                "avg_throughput_mbps": np.random.uniform(0.1, 5) if is_anomalous else np.random.uniform(50, 200),
                "p95_throughput_mbps": np.random.uniform(0.5, 10) if is_anomalous else np.random.uniform(150, 400),
                "avg_latency_ms": np.random.uniform(500, 2000) if is_anomalous else np.random.uniform(5, 50),
                "p99_latency_ms": np.random.uniform(1000, 5000) if is_anomalous else np.random.uniform(20, 100),
                "avg_packet_loss_pct": np.random.uniform(10, 95) if is_anomalous else np.random.uniform(0, 1),
                "avg_error_rate_pct": np.random.uniform(5, 50) if is_anomalous else np.random.uniform(0, 0.5),
                "max_active_sessions": np.random.uniform(1, 10) if is_anomalous else np.random.uniform(50, 500),
                "avg_signal_strength_dbm": np.random.uniform(-120, -100)
                if is_anomalous
                else np.random.uniform(-80, -40),
                "event_count": np.random.randint(1, 10) if is_anomalous else np.random.randint(50, 200),
                "sla_critical_count": np.random.randint(5, 50) if is_anomalous else np.random.randint(0, 2),
                "utilization_pct": np.random.uniform(95, 100) if is_anomalous else np.random.uniform(20, 70),
            }
        )

    return pd.DataFrame(rows)


@pytest.fixture
def mock_mlflow_client():
    """Mock MlflowClient for model registry operations."""
    mock = MagicMock()
    mock.search_model_versions.return_value = [MagicMock(version="1", run_id="run-123")]
    mock.get_model_version.return_value = MagicMock(version="1")
    mock.set_registered_model_alias = MagicMock()
    return mock


@pytest.fixture
def mock_workspace_client():
    """Mock WorkspaceClient for Lakehouse Monitoring operations."""
    mock = MagicMock()
    mock.quality_monitors.create = MagicMock()
    mock.quality_monitors.update = MagicMock()
    return mock


@pytest.fixture
def mock_dbutils():
    """Mock dbutils for task value operations."""
    mock = MagicMock()
    mock.jobs.taskValues.set = MagicMock()
    mock.jobs.taskValues.get = MagicMock(return_value=0)
    return mock
