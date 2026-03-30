"""Pure-Python feature engineering functions for ML training pipeline.

All functions operate on pandas.DataFrame for testability — no Spark or DLT
dependency. These are called by the training job to transform gold_features
into the model-ready feature matrix.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def compute_z_scores(df: pd.DataFrame, feature_cols: list[str]) -> pd.DataFrame:
    """Z-score normalize specified columns.

    Adds columns with `_zscore` suffix. Columns with zero variance produce
    all-zero z-scores (not NaN or inf).

    Args:
        df: Input DataFrame.
        feature_cols: Column names to normalize.

    Returns:
        DataFrame with original columns plus z-scored versions.

    Raises:
        ValueError: If df is empty or feature_cols contains missing columns.
    """
    if df.empty:
        raise ValueError("Cannot compute z-scores on an empty DataFrame")
    missing = set(feature_cols) - set(df.columns)
    if missing:
        raise ValueError(f"Columns not found in DataFrame: {missing}")

    result = df.copy()
    for col in feature_cols:
        mean = result[col].mean()
        std = result[col].std()
        if std == 0 or np.isnan(std):
            result[f"{col}_zscore"] = 0.0
        else:
            result[f"{col}_zscore"] = (result[col] - mean) / std
    return result


def compute_rolling_stats(
    df: pd.DataFrame,
    value_col: str,
    window_sizes: list[int],
    group_cols: list[str],
) -> pd.DataFrame:
    """Add rolling mean and standard deviation for given window sizes per group.

    Args:
        df: Input DataFrame, assumed sorted by time within each group.
        value_col: Column to compute rolling stats for.
        window_sizes: List of window sizes in rows (e.g., [4, 96] for 1h, 24h
            lags at 15-min granularity).
        group_cols: Columns to group by before rolling.

    Returns:
        DataFrame with added `{value_col}_roll_mean_{w}` and
        `{value_col}_roll_std_{w}` columns.

    Raises:
        ValueError: If value_col is not in df or df is empty.
    """
    if df.empty:
        raise ValueError("Cannot compute rolling stats on an empty DataFrame")
    if value_col not in df.columns:
        raise ValueError(f"Column '{value_col}' not found in DataFrame")

    result = df.copy()
    for w in window_sizes:
        for stat_name, stat_func in [("mean", "mean"), ("std", "std")]:
            col_name = f"{value_col}_roll_{stat_name}_{w}"
            result[col_name] = result.groupby(group_cols)[value_col].transform(
                lambda x: x.rolling(window=w, min_periods=1).agg(stat_func)
            )
    return result


def compute_lag_features(
    df: pd.DataFrame,
    value_col: str,
    lag_periods: list[int],
    group_cols: list[str],
) -> pd.DataFrame:
    """Add lagged values for specified periods per group.

    Args:
        df: Input DataFrame, assumed sorted by time within each group.
        value_col: Column to compute lags for.
        lag_periods: List of lag periods in rows (e.g., [1, 4, 96] for
            15min, 1h, 24h lags at 15-min granularity).
        group_cols: Columns to group by before shifting.

    Returns:
        DataFrame with added `{value_col}_lag_{p}` columns.

    Raises:
        ValueError: If value_col is not in df or df is empty.
    """
    if df.empty:
        raise ValueError("Cannot compute lag features on an empty DataFrame")
    if value_col not in df.columns:
        raise ValueError(f"Column '{value_col}' not found in DataFrame")

    result = df.copy()
    for p in lag_periods:
        col_name = f"{value_col}_lag_{p}"
        result[col_name] = result.groupby(group_cols)[value_col].shift(p)
    return result


def build_anomaly_feature_matrix(
    df: pd.DataFrame,
    feature_cols: list[str],
) -> tuple[pd.DataFrame, list[str]]:
    """Combine z-scores, rolling stats, and lags into the final feature matrix.

    Handles NaN from rolling/lag computations with median imputation.

    Args:
        df: Gold features DataFrame with windowed aggregates.
        feature_cols: Base feature column names to engineer from.

    Returns:
        Tuple of (feature_matrix_df, final_feature_column_names).
        The matrix contains only numeric feature columns with no NaN values.

    Raises:
        ValueError: If df is empty or feature_cols are missing.
    """
    if df.empty:
        raise ValueError("Cannot build feature matrix from an empty DataFrame")

    group_cols = ["element_id"]
    result = df.copy()

    # Z-score normalization
    result = compute_z_scores(result, feature_cols)

    # Rolling stats for primary features
    for col in feature_cols[:3]:  # top 3 features get rolling stats
        result = compute_rolling_stats(result, col, window_sizes=[4, 96], group_cols=group_cols)

    # Lag features for primary features
    for col in feature_cols[:3]:
        result = compute_lag_features(result, col, lag_periods=[1, 4, 96], group_cols=group_cols)

    # Collect all engineered feature columns
    final_cols = [
        c
        for c in result.columns
        if any(
            c.endswith(suffix)
            for suffix in (
                "_zscore",
                "_roll_mean_4",
                "_roll_mean_96",
                "_roll_std_4",
                "_roll_std_96",
                "_lag_1",
                "_lag_4",
                "_lag_96",
            )
        )
    ]
    final_cols = sorted(set(final_cols))

    # Median imputation for NaN values from rolling/lag edge effects
    for col in final_cols:
        median_val = result[col].median()
        if pd.isna(median_val):
            median_val = 0.0
        result[col] = result[col].fillna(median_val)

    return result[final_cols], final_cols


def build_forecast_dataframe(
    df: pd.DataFrame,
    ts_col: str,
    value_col: str,
    group_col: str,
) -> dict[str, pd.DataFrame]:
    """Reshape wide-format telemetry into per-segment Prophet-ready DataFrames.

    Args:
        df: Input DataFrame with timestamp, value, and group columns.
        ts_col: Name of the timestamp column.
        value_col: Name of the value column (e.g., avg_throughput_mbps).
        group_col: Name of the grouping column (e.g., network_segment).

    Returns:
        Dict mapping segment name to a DataFrame with columns ['ds', 'y']
        sorted by ds, suitable for Prophet input.

    Raises:
        ValueError: If required columns are missing or df is empty.
    """
    if df.empty:
        raise ValueError("Cannot build forecast DataFrame from empty input")
    missing = {ts_col, value_col, group_col} - set(df.columns)
    if missing:
        raise ValueError(f"Required columns missing: {missing}")

    result = {}
    for segment, group_df in df.groupby(group_col):
        prophet_df = (
            pd.DataFrame(
                {
                    "ds": pd.to_datetime(group_df[ts_col]),
                    "y": group_df[value_col].astype(float),
                }
            )
            .sort_values("ds")
            .reset_index(drop=True)
        )
        result[str(segment)] = prophet_df

    return result
