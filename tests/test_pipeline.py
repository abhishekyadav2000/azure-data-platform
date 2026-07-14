"""Unit tests for the ETL pipeline. Run: pytest -q"""
import pandas as pd
import pytest

from src.etl.pipeline import transform
from src.etl.quality import run_quality_checks


@pytest.fixture
def raw_df():
    return pd.DataFrame({
        "order_id": ["ORD-1", "ORD-2", "ORD-2", "ORD-3", "ORD-4"],
        "order_date": ["2024-03-01 10:00:00", "2024-03-02 11:00:00",
                       "2024-03-02 11:00:00", "not-a-date", "2024-03-04 09:00:00"],
        "region": ["north", "SOUTH", "SOUTH", "East", ""],
        "channel": ["Online", "in-store", "in-store", "mobile", "Online"],
        "category": ["Electronics"] * 5,
        "product": ["Headphones"] * 5,
        "quantity": ["2", "-1", "-1", "3", "4"],
        "unit_price": ["100", "50", "50", "", "20"],
        "unit_cost": ["60", "30", "30", "40", "12"],
        "customer_id": ["CUST-1", "CUST-2", "CUST-2", "CUST-3", "CUST-4"],
    })


def test_transform_dedupes(raw_df):
    out = transform(raw_df)
    # ORD-2 duplicate removed; ORD-2 also has qty -1 so it's dropped anyway
    assert out["order_id"].tolist().count("ORD-2") == 0


def test_transform_drops_bad_dates_and_qty(raw_df):
    out = transform(raw_df)
    assert "not-a-date" not in out["order_date"].astype(str).tolist()
    assert (out["quantity"] > 0).all()


def test_region_standardized(raw_df):
    out = transform(raw_df)
    assert set(out["region"]).issubset({"North", "South", "East", "West", "Unknown"})


def test_channel_standardized(raw_df):
    out = transform(raw_df)
    assert set(out["channel"]).issubset({"online", "in_store", "mobile"})


def test_revenue_computed(raw_df):
    out = transform(raw_df)
    assert (out["revenue"] == (out["quantity"] * out["unit_price"]).round(2)).all()


def test_missing_price_filled(raw_df):
    out = transform(raw_df)
    assert out["unit_price"].notna().all()


def test_profit_and_margin_computed(raw_df):
    out = transform(raw_df)
    assert (out["profit"] == (out["revenue"] - out["cost"]).round(2)).all()
    # cost can never exceed revenue after cleaning
    assert (out["cost"] <= out["revenue"] + 1e-6).all()
    assert out["margin_pct"].between(-100, 100).all()


def test_cost_falls_back_when_absent(raw_df):
    out = transform(raw_df.drop(columns=["unit_cost"]))
    assert "cost" in out.columns
    assert (out["cost"] >= 0).all()


def test_quality_gate_passes_on_clean_data(raw_df):
    out = transform(raw_df)
    report = run_quality_checks(out)
    assert report.passed, report.failures


def test_quality_gate_catches_bad_data():
    bad = pd.DataFrame({
        "order_id": [None], "order_date": [pd.Timestamp("2024-01-01")],
        "region": ["Mars"], "channel": ["fax"], "category": ["X"],
        "product": ["Y"], "quantity": [-5], "unit_price": [-1.0],
        "revenue": [-5.0], "customer_id": ["C1"],
    })
    report = run_quality_checks(bad)
    assert not report.passed
    assert len(report.failures) >= 3
