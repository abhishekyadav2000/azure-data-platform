"""Tests for flexible ingestion of arbitrary company data."""
import pandas as pd
import pytest

from src.etl.ingest import auto_map, normalize


def test_auto_map_common_export_names():
    cols = ["InvoiceDate", "InvoiceNo", "CustomerID", "Description",
            "Quantity", "UnitPrice", "Country"]
    m = auto_map(cols)
    assert m["order_date"] == "InvoiceDate"
    assert m["order_id"] == "InvoiceNo"
    assert m["customer_id"] == "CustomerID"
    assert m["quantity"] == "Quantity"
    assert m["unit_price"] == "UnitPrice"
    assert m["region"] == "Country"       # country -> region
    assert m["product"] == "Description"  # description -> product


def test_normalize_derives_revenue_from_qty_price():
    df = pd.DataFrame({
        "InvoiceDate": ["2024-01-01", "2024-02-01", "2024-03-01"],
        "Quantity": [2, 3, 1],
        "UnitPrice": [10.0, 20.0, 5.0],
    })
    m = auto_map(list(df.columns))
    out, caps = normalize(df, m)
    assert list(out["revenue"]) == [20.0, 60.0, 5.0]
    assert caps.has_date
    assert not caps.has_profit          # no cost provided
    assert not caps.has_customer


def test_normalize_requires_revenue_or_price():
    df = pd.DataFrame({"foo": [1, 2], "bar": ["a", "b"]})
    with pytest.raises(ValueError):
        normalize(df, auto_map(list(df.columns)))


def test_normalize_profit_and_capabilities():
    df = pd.DataFrame({
        "date": pd.date_range("2024-01-01", periods=6, freq="MS"),
        "customer": ["c1", "c2", "c1", "c3", "c2", "c1"],
        "sales": [100, 200, 150, 300, 120, 90],
        "cost": [60, 120, 90, 180, 70, 55],
        "category": ["A", "B", "A", "B", "A", "B"],
    })
    m = auto_map(list(df.columns))
    out, caps = normalize(df, m)
    assert caps.has_profit and caps.has_customer and caps.has_time_series
    assert (out["profit"] == out["revenue"] - out["cost"]).all()
    assert "category" in caps.dimensions


def test_normalize_synthesizes_order_id():
    df = pd.DataFrame({"amount": [10, 20, 30]})
    out, caps = normalize(df, auto_map(list(df.columns)))
    assert out["order_id"].nunique() == 3
