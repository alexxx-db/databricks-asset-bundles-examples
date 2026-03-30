"""Tests for anomaly scoring logic.

Tests the pure apply_scoring function without Spark or Databricks runtime.
"""

import pandas as pd

from src.features.feature_engineering import build_anomaly_feature_matrix
from src.scoring.score_anomalies import apply_scoring
from src.training.train_anomaly_model import AnomalyDetectorWrapper, fit_anomaly_model


def _build_test_model(sample_features_df):
    """Helper to build a small test model + feature matrix."""
    feature_cols = ["avg_throughput_mbps", "avg_latency_ms", "avg_packet_loss_pct"]
    X, col_names = build_anomaly_feature_matrix(sample_features_df, feature_cols)
    model = fit_anomaly_model(X, n_estimators=10, contamination=0.05)
    wrapper = AnomalyDetectorWrapper(model, col_names)
    return X, wrapper


class TestApplyScoring:
    def test_score_output_has_required_columns(self, sample_features_df):
        X, wrapper = _build_test_model(sample_features_df)
        result = apply_scoring(X, wrapper)
        assert "anomaly_score" in result.columns
        assert "is_anomaly" in result.columns

    def test_score_is_deterministic(self, sample_features_df):
        X, wrapper = _build_test_model(sample_features_df)
        result1 = apply_scoring(X, wrapper)
        result2 = apply_scoring(X, wrapper)
        pd.testing.assert_frame_equal(result1, result2)

    def test_all_scores_in_valid_range(self, sample_features_df):
        X, wrapper = _build_test_model(sample_features_df)
        result = apply_scoring(X, wrapper)
        assert (result["anomaly_score"] >= 0.0).all()
        assert (result["anomaly_score"] <= 1.0).all()

    def test_empty_input_returns_empty_output(self):
        empty_df = pd.DataFrame()
        # apply_scoring should handle empty input gracefully
        result = apply_scoring(empty_df, None)
        assert len(result) == 0
