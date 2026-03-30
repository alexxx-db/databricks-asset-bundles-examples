"""Tests for model validation and champion promotion logic."""

from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from src.training.validate_models import evaluate_anomaly_predictions, promote_champions


class TestEvaluateAnomalyPredictions:
    def test_perfect_recall_perfect_precision(self):
        y_true = pd.Series([True, True, False, False])
        scores = pd.Series([0.9, 0.8, 0.1, 0.2])
        result = evaluate_anomaly_predictions(y_true, scores, threshold=0.5)
        assert result["precision"] == 1.0
        assert result["recall"] == 1.0
        assert result["passed"] is True

    def test_zero_recall_fails_gate(self):
        y_true = pd.Series([True, True, False, False])
        scores = pd.Series([0.1, 0.2, 0.1, 0.2])  # all below threshold
        result = evaluate_anomaly_predictions(y_true, scores, threshold=0.5)
        assert result["recall"] == 0.0
        assert result["passed"] is False

    def test_low_precision_fails_gate(self):
        y_true = pd.Series([True, False, False, False, False])
        scores = pd.Series([0.9, 0.9, 0.9, 0.9, 0.9])  # all above threshold
        result = evaluate_anomaly_predictions(y_true, scores, threshold=0.5)
        assert result["precision"] == 0.2  # 1/5
        assert result["passed"] is False

    def test_all_zeros(self):
        y_true = pd.Series([False, False, False])
        scores = pd.Series([0.1, 0.2, 0.1])
        result = evaluate_anomaly_predictions(y_true, scores, threshold=0.5)
        assert result["passed"] is False  # recall=0 (no positives)


class TestPromoteChampions:
    def test_raises_on_anomaly_failure(self):
        with pytest.raises(ValueError, match="anomaly_detector"):
            promote_champions("cat", "sch", "anomaly", "forecast", anomaly_passed=False, forecast_passed=True)

    def test_raises_on_forecast_failure(self):
        with pytest.raises(ValueError, match="demand_forecaster"):
            promote_champions("cat", "sch", "anomaly", "forecast", anomaly_passed=True, forecast_passed=False)

    def test_raises_on_both_failure(self):
        with pytest.raises(ValueError, match="anomaly_detector.*demand_forecaster|demand_forecaster.*anomaly_detector"):
            promote_champions("cat", "sch", "anomaly", "forecast", anomaly_passed=False, forecast_passed=False)

    @patch("src.training.validate_models.mlflow")
    def test_calls_set_alias_on_success(self, mock_mlflow):
        mock_client = MagicMock()
        mock_client.search_model_versions.return_value = [MagicMock(version="3")]
        mock_mlflow.tracking.MlflowClient.return_value = mock_client

        promote_champions("cat", "sch", "anomaly", "forecast", anomaly_passed=True, forecast_passed=True)

        # Should call set_registered_model_alias for both models
        assert mock_client.set_registered_model_alias.call_count == 2
        calls = mock_client.set_registered_model_alias.call_args_list
        aliases = [call.args[1] if len(call.args) > 1 else call.kwargs.get("alias") for call in calls]
        assert all(a == "champion" for a in aliases)
