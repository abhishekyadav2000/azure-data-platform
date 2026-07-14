"""Lightweight time-series forecasting (no heavy ML deps).

Implements classic **trend + seasonal decomposition** (additive):

  1. Fit a linear trend to the monthly series (least squares).
  2. Estimate additive monthly seasonal offsets (normalised to sum ~0).
  3. Forecast = extrapolated trend + seasonal offset for the target month.
  4. Prediction interval from the residual standard deviation.

Additive (rather than multiplicative) seasonality is used because it stays stable
when the trend line passes near or below zero in early periods — a multiplicative
index would otherwise divide by ~0 and flip sign. Revenue-style series can't be
negative, so fitted/forecast values are clipped at 0.

This is the same idea behind Holt-Winters / seasonal-naive baselines, kept in pure
NumPy so it runs anywhere the pipeline runs (CI included) with no extra install.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def seasonal_trend_forecast(series: pd.Series, periods: int = 6,
                            season_length: int = 12) -> pd.DataFrame:
    """Forecast ``periods`` months ahead from a monthly series.

    Parameters
    ----------
    series : pd.Series
        Monthly totals indexed by month-start timestamps (see
        ``analytics.insights.monthly_series``).
    periods : int
        Number of future months to project.
    season_length : int
        Seasonal cycle length in months (12 = yearly).

    Returns
    -------
    pd.DataFrame with columns [month, actual, fitted, forecast, lower, upper].
    """
    series = series.sort_index()
    y = series.to_numpy(dtype=float)
    n = len(y)
    if n < 3:
        raise ValueError("need at least 3 months of history to forecast")

    t = np.arange(n)
    slope, intercept = np.polyfit(t, y, 1)
    trend = slope * t + intercept

    # additive seasonal offsets by position within the season
    seasonal = np.zeros(season_length)
    if n >= season_length:
        detrended = y - trend
        for k in range(season_length):
            vals = detrended[k::season_length]
            if len(vals):
                seasonal[k] = vals.mean()
        seasonal -= seasonal.mean()  # normalise so offsets neither add nor remove level

    fitted = trend + seasonal[t % season_length]
    resid_std = float(np.std(y - fitted)) if n > 2 else 0.0

    future_t = np.arange(n, n + periods)
    future_trend = slope * future_t + intercept
    future_fc = future_trend + seasonal[future_t % season_length]

    last = series.index[-1]
    future_idx = pd.date_range(last, periods=periods + 1, freq="MS")[1:]

    hist = pd.DataFrame({
        "month": series.index,
        "actual": y,
        "fitted": fitted.clip(min=0).round(2),
        "forecast": np.nan,
        "lower": np.nan,
        "upper": np.nan,
    })
    fut = pd.DataFrame({
        "month": future_idx,
        "actual": np.nan,
        "fitted": np.nan,
        "forecast": future_fc.clip(min=0).round(2),
        "lower": (future_fc - 1.96 * resid_std).clip(min=0).round(2),
        "upper": (future_fc + 1.96 * resid_std).clip(min=0).round(2),
    })
    return pd.concat([hist, fut], ignore_index=True)
