"""Tests for anomaly model training logic.

Tests the pure fit_anomaly_model function and AnomalyDetectorWrapper
without MLflow or Spark side effects.
"""

import numpy as np
from sklearn.ensemble import IsolationForest

from src.features.feature_engineering import build_anomaly_feature_matrix
from src.training.train_anomaly_model import AnomalyDetectorWrapper, fit_anomaly_model


class TestFitAnomalyModel:
    def test_model_fits_without_error(self, sample_features_df):
        feature_cols = ["avg_throughput_mbps", "avg_latency_ms", "avg_packet_loss_pct"]
        X, _ = build_anomaly_feature_matrix(sample_features_df, feature_cols)
        model = fit_anomaly_model(X, n_estimators=10, contamination=0.05)
        assert isinstance(model, IsolationForest)

    def test_anomaly_score_range(self, sample_features_df):
        feature_cols = ["avg_throughput_mbps", "avg_latency_ms", "avg_packet_loss_pct"]
        X, col_names = build_anomaly_feature_matrix(sample_features_df, feature_cols)
        model = fit_anomaly_model(X, n_estimators=10, contamination=0.05)
        wrapper = AnomalyDetectorWrapper(model, col_names)
        predictions = wrapper.predict(None, X)
        assert (predictions["anomaly_score"] >= 0.0).all()
        assert (predictions["anomaly_score"] <= 1.0).all()

    def test_known_anomaly_scores_higher(self, sample_features_df):
        """Rows with extreme values (first 20 in sample) should score higher."""
        feature_cols = ["avg_throughput_mbps", "avg_latency_ms", "avg_packet_loss_pct"]
        X, col_names = build_anomaly_feature_matrix(sample_features_df, feature_cols)
        model = fit_anomaly_model(X, n_estimators=50, contamination=0.10)
        wrapper = AnomalyDetectorWrapper(model, col_names)
        predictions = wrapper.predict(None, X)

        anomalous_scores = predictions["anomaly_score"].iloc[:20].mean()
        normal_scores = predictions["anomaly_score"].iloc[20:].mean()
        assert anomalous_scores > normal_scores, (
            f"Anomalous mean ({anomalous_scores:.3f}) should be > normal mean ({normal_scores:.3f})"
        )

    def test_wrapper_output_schema(self, sample_features_df):
        feature_cols = ["avg_throughput_mbps", "avg_latency_ms"]
        X, col_names = build_anomaly_feature_matrix(sample_features_df, feature_cols)
        model = fit_anomaly_model(X, n_estimators=10, contamination=0.05)
        wrapper = AnomalyDetectorWrapper(model, col_names)
        predictions = wrapper.predict(None, X)
        assert "anomaly_score" in predictions.columns
        assert "is_anomaly" in predictions.columns
        assert predictions["anomaly_score"].dtype == np.float64
        assert predictions["is_anomaly"].dtype == bool
