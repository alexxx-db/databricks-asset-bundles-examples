"""Tests for feature engineering pure functions.

All tests operate on pandas DataFrames — no Spark or DLT dependency.
"""

import numpy as np
import pandas as pd
import pytest

from src.features.feature_engineering import (
    build_anomaly_feature_matrix,
    build_forecast_dataframe,
    compute_lag_features,
    compute_rolling_stats,
    compute_z_scores,
)


class TestComputeZScores:
    def test_zero_mean_unit_std(self):
        df = pd.DataFrame({"a": [1.0, 2.0, 3.0, 4.0, 5.0], "b": [10.0, 20.0, 30.0, 40.0, 50.0]})
        result = compute_z_scores(df, ["a", "b"])
        assert abs(result["a_zscore"].mean()) < 1e-10
        assert abs(result["a_zscore"].std(ddof=0) - 1.0) < 0.2  # approximate

    def test_handles_zero_variance_column(self):
        df = pd.DataFrame({"a": [5.0, 5.0, 5.0, 5.0]})
        result = compute_z_scores(df, ["a"])
        assert (result["a_zscore"] == 0.0).all()
        assert not result["a_zscore"].isna().any()

    def test_empty_df_raises(self):
        df = pd.DataFrame({"a": pd.Series([], dtype=float)})
        with pytest.raises(ValueError, match="empty"):
            compute_z_scores(df, ["a"])

    def test_missing_column_raises(self):
        df = pd.DataFrame({"a": [1.0]})
        with pytest.raises(ValueError, match="not found"):
            compute_z_scores(df, ["missing_col"])


class TestComputeRollingStats:
    def test_correct_window(self):
        df = pd.DataFrame({"group": ["A"] * 4, "val": [1.0, 2.0, 3.0, 4.0]})
        result = compute_rolling_stats(df, "val", [3], ["group"])
        # rolling mean of [1,2,3,4] with window=3: [1.0, 1.5, 2.0, 3.0] (min_periods=1)
        assert abs(result["val_roll_mean_3"].iloc[2] - 2.0) < 1e-10

    def test_empty_df_raises(self):
        df = pd.DataFrame({"val": pd.Series([], dtype=float)})
        with pytest.raises(ValueError, match="empty"):
            compute_rolling_stats(df, "val", [3], [])


class TestComputeLagFeatures:
    def test_correct_shift(self):
        df = pd.DataFrame({"group": ["A"] * 3, "val": [10.0, 20.0, 30.0]})
        result = compute_lag_features(df, "val", [1], ["group"])
        assert np.isnan(result["val_lag_1"].iloc[0])
        assert result["val_lag_1"].iloc[1] == 10.0
        assert result["val_lag_1"].iloc[2] == 20.0

    def test_missing_column_raises(self):
        df = pd.DataFrame({"a": [1.0]})
        with pytest.raises(ValueError, match="not found"):
            compute_lag_features(df, "nonexistent", [1], [])


class TestBuildAnomalyFeatureMatrix:
    def test_no_nan_in_output(self, sample_features_df):
        feature_cols = ["avg_throughput_mbps", "avg_latency_ms", "avg_packet_loss_pct"]
        matrix, col_names = build_anomaly_feature_matrix(sample_features_df, feature_cols)
        assert not matrix.isna().any().any(), "Feature matrix should have no NaN after imputation"

    def test_returns_feature_columns(self, sample_features_df):
        feature_cols = ["avg_throughput_mbps", "avg_latency_ms"]
        matrix, col_names = build_anomaly_feature_matrix(sample_features_df, feature_cols)
        assert len(col_names) > 0
        assert all(c in matrix.columns for c in col_names)

    def test_empty_df_raises(self):
        df = pd.DataFrame({"avg_throughput_mbps": pd.Series([], dtype=float)})
        with pytest.raises(ValueError, match="empty"):
            build_anomaly_feature_matrix(df, ["avg_throughput_mbps"])


class TestBuildForecastDataframe:
    def test_structure(self, sample_features_df):
        result = build_forecast_dataframe(
            sample_features_df, ts_col="feature_ts", value_col="avg_throughput_mbps", group_col="network_segment"
        )
        assert isinstance(result, dict)
        assert len(result) > 0
        for segment, df in result.items():
            assert "ds" in df.columns
            assert "y" in df.columns
            assert pd.api.types.is_datetime64_any_dtype(df["ds"])

    def test_empty_df_raises(self):
        df = pd.DataFrame({"ts": [], "val": [], "seg": []})
        with pytest.raises(ValueError, match="empty"):
            build_forecast_dataframe(df, "ts", "val", "seg")

    def test_missing_columns_raises(self):
        df = pd.DataFrame({"a": [1]})
        with pytest.raises(ValueError, match="missing"):
            build_forecast_dataframe(df, "ts", "val", "seg")
