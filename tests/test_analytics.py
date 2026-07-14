"""Unit tests for the analytics layer (RFM, cohort retention, Pareto, forecast)."""
import numpy as np
import pandas as pd
import pytest

from src.analytics import (
    kpis, rfm_table, rfm_segment_summary, cohort_retention, pareto,
    monthly_series, yoy_growth, seasonal_trend_forecast,
)


@pytest.fixture
def fact():
    """Small deterministic fact frame spanning 3 customers over several months."""
    rows = []
    # customer A: monthly repeat buyer Jan-Jun (loyal, high frequency)
    for i, m in enumerate(range(1, 7)):
        rows.append(("A", f"OA{i}", f"2024-{m:02d}-05", 100, 40, 2, "Electronics"))
    # customer B: two early orders then churns (Jan, Feb)
    rows.append(("B", "OB1", "2024-01-10", 50, 20, 1, "Grocery"))
    rows.append(("B", "OB2", "2024-02-10", 50, 20, 1, "Grocery"))
    # customer C: one recent big order (Jun)
    rows.append(("C", "OC1", "2024-06-20", 500, 250, 5, "Toys"))
    df = pd.DataFrame(rows, columns=[
        "customer_id", "order_id", "order_date", "revenue", "profit",
        "quantity", "category"])
    df["order_date"] = pd.to_datetime(df["order_date"])
    df["product"] = df["category"] + "-item"
    df["region"] = "North"
    df["channel"] = "online"
    return df


def test_kpis(fact):
    k = kpis(fact)
    assert k["revenue"] == pytest.approx(fact["revenue"].sum())
    assert k["orders"] == fact["order_id"].nunique()
    assert k["customers"] == 3
    assert k["margin_pct"] == pytest.approx(
        fact["profit"].sum() / fact["revenue"].sum() * 100)


def test_rfm_table_shape_and_segments(fact):
    rfm = rfm_table(fact)
    assert len(rfm) == 3
    assert {"r", "f", "m", "segment"}.issubset(rfm.columns)
    # frequent recent buyer A should out-score the churned B on frequency
    a = rfm.set_index("customer_id").loc["A"]
    b = rfm.set_index("customer_id").loc["B"]
    assert a["frequency"] > b["frequency"]


def test_rfm_segment_summary_shares_sum_100(fact):
    summ = rfm_segment_summary(rfm_table(fact))
    assert summ["revenue_share_pct"].sum() == pytest.approx(100, abs=0.5)


def test_cohort_retention_first_period_full(fact):
    coh = cohort_retention(fact)
    # month-0 retention is always 100% by definition
    assert (coh[0].dropna() == 100).all()
    assert coh.to_numpy()[~np.isnan(coh.to_numpy())].max() <= 100


def test_pareto_cumulative_monotonic_and_100(fact):
    p = pareto(fact, "category", "revenue")
    assert p["cumulative_pct"].is_monotonic_increasing
    assert p["cumulative_pct"].iloc[-1] == pytest.approx(100, abs=0.1)


def test_monthly_series_and_yoy(fact):
    s = monthly_series(fact, "revenue")
    assert s.sum() == pytest.approx(fact["revenue"].sum())
    g = yoy_growth(fact, "revenue")
    assert "yoy_pct" in g.columns  # not enough data -> NaN, but column exists


def test_forecast_extends_series():
    idx = pd.date_range("2023-01-01", periods=24, freq="MS")
    trend = np.linspace(1000, 3000, 24)
    season = 1 + 0.3 * np.sin(np.arange(24) / 12 * 2 * np.pi)
    series = pd.Series(trend * season, index=idx)
    fc = seasonal_trend_forecast(series, periods=6)
    future = fc[fc["forecast"].notna()]
    assert len(future) == 6
    assert (future["forecast"] > 0).all()
    assert (future["upper"] >= future["forecast"]).all()
    assert (future["lower"] <= future["forecast"]).all()


def test_forecast_needs_min_history():
    with pytest.raises(ValueError):
        seasonal_trend_forecast(pd.Series([1.0, 2.0],
                                index=pd.date_range("2024-01-01", periods=2, freq="MS")))
