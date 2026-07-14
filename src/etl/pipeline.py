#!/usr/bin/env python3
"""
Retail sales ETL pipeline.

Extract  -> read raw CSV (local, or Azure Blob when configured)
Transform-> clean, standardize, validate, and enrich into an analytics-ready model
Load     -> write partitioned Parquet + a SQLite warehouse (stands in for Azure SQL)

The same code path runs locally and in CI; the only thing that changes in Azure is
the source/sink connection strings (see config.py). This keeps the pipeline testable
without cloud credentials while remaining deployable to Azure Data Factory / Functions.

Usage:
  python -m src.etl.pipeline --input data/raw/sales_raw.csv
"""
from __future__ import annotations

import argparse
import logging
import sqlite3
from pathlib import Path

import pandas as pd

from .config import Settings
from .quality import run_quality_checks

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
)
log = logging.getLogger("etl")


# --------------------------------------------------------------------------- #
# Extract
# --------------------------------------------------------------------------- #
def extract(source: str) -> pd.DataFrame:
    """Read raw sales data. Local path today; swap for Azure Blob in the cloud."""
    log.info("Extract: reading %s", source)
    df = pd.read_csv(source, dtype=str)  # read as str, coerce deliberately later
    log.info("Extract: %d raw rows", len(df))
    return df


# --------------------------------------------------------------------------- #
# Transform
# --------------------------------------------------------------------------- #
def transform(df: pd.DataFrame) -> pd.DataFrame:
    """Clean and standardize into an analytics-ready fact table."""
    start = len(df)

    # work on a private copy so we never mutate a slice of the caller's frame
    df = df.drop_duplicates().copy()
    log.info("Transform: dropped %d duplicate rows", start - len(df))

    # 2. type coercion
    df["quantity"] = pd.to_numeric(df["quantity"], errors="coerce")
    df["unit_price"] = pd.to_numeric(df["unit_price"], errors="coerce")
    df["order_date"] = pd.to_datetime(df["order_date"], errors="coerce")
    # unit_cost is optional (older extracts may not have it); default from price later
    if "unit_cost" in df.columns:
        df["unit_cost"] = pd.to_numeric(df["unit_cost"], errors="coerce")

    # 3. standardize categoricals (fix casing / whitespace)
    df["region"] = (df["region"].fillna("Unknown").str.strip().str.title()
                    .replace({"": "Unknown"}))
    df["channel"] = df["channel"].str.strip().str.lower().replace(
        {"in-store": "in_store", "online": "online", "mobile": "mobile"})

    # 4. handle missing / invalid values
    before = len(df)
    df = df.dropna(subset=["order_date"]).copy()          # no date = unusable
    df = df[df["quantity"] > 0].copy()                    # drop returns/bad qty
    median_price = df["unit_price"].median()
    df["unit_price"] = df["unit_price"].fillna(median_price)
    log.info("Transform: removed %d invalid rows (bad date/qty)", before - len(df))

    # 5. outlier capping (winsorize price at 99th percentile)
    cap = df["unit_price"].quantile(0.99)
    df.loc[df["unit_price"] > cap, "unit_price"] = cap

    # 6. unit economics: derive cost -> profit -> margin
    if "unit_cost" not in df.columns:
        df["unit_cost"] = (df["unit_price"] * 0.6).round(2)  # fallback 40% margin
    # implied cost ratio on trustworthy rows (cost present & <= price)
    valid = df["unit_cost"].notna() & (df["unit_price"] > 0) \
        & (df["unit_cost"] <= df["unit_price"])
    median_ratio = (df.loc[valid, "unit_cost"] / df.loc[valid, "unit_price"]).median()
    if pd.isna(median_ratio):
        median_ratio = 0.6
    # repair costs that are missing, exceed price, or imply an absurd (>90%) margin
    # (the latter flags rows whose price was inflated by a fat-finger outlier)
    implied_margin = 1 - (df["unit_cost"] / df["unit_price"])
    bad_cost = df["unit_cost"].isna() | (df["unit_cost"] > df["unit_price"]) \
        | (implied_margin > 0.90)
    df.loc[bad_cost, "unit_cost"] = (df.loc[bad_cost, "unit_price"]
                                     * median_ratio).round(2)
    df["unit_cost"] = df[["unit_cost", "unit_price"]].min(axis=1).clip(lower=0)

    # 7. enrich: derived analytics columns
    df["revenue"] = (df["quantity"] * df["unit_price"]).round(2)
    df["cost"] = (df["quantity"] * df["unit_cost"]).round(2)
    df["profit"] = (df["revenue"] - df["cost"]).round(2)
    df["margin_pct"] = (df["profit"] / df["revenue"] * 100).round(2)
    df["order_year"] = df["order_date"].dt.year
    df["order_month"] = df["order_date"].dt.month
    df["order_ym"] = df["order_date"].dt.strftime("%Y-%m")
    df["order_dow"] = df["order_date"].dt.day_name()

    df = df.reset_index(drop=True)
    log.info("Transform: %d clean rows, $%s revenue, $%s profit (%.1f%% margin)",
             len(df), f"{df['revenue'].sum():,.2f}", f"{df['profit'].sum():,.2f}",
             df["profit"].sum() / df["revenue"].sum() * 100)
    return df


# --------------------------------------------------------------------------- #
# Load
# --------------------------------------------------------------------------- #
def load(df: pd.DataFrame, settings: Settings) -> None:
    """Write partitioned Parquet + load a SQLite warehouse (Azure SQL stand-in)."""
    out_dir = Path(settings.processed_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    parquet_path = out_dir / "sales_clean.parquet"
    df.to_parquet(parquet_path, index=False)
    log.info("Load: wrote %s", parquet_path)

    # warehouse: fact table + pre-aggregated marts the dashboard/BI tools read
    con = sqlite3.connect(settings.warehouse_path)
    df.to_sql("fact_sales", con, if_exists="replace", index=False)

    # monthly mart: revenue + profit by month/region/category
    mart = (df.groupby(["order_year", "order_month", "region", "category"],
                       as_index=False)
              .agg(revenue=("revenue", "sum"),
                   profit=("profit", "sum"),
                   orders=("order_id", "nunique"),
                   units=("quantity", "sum")))
    mart["revenue"] = mart["revenue"].round(2)
    mart["profit"] = mart["profit"].round(2)
    mart.to_sql("mart_monthly_sales", con, if_exists="replace", index=False)

    # customer mart: one row per customer with RFM inputs + lifetime value
    snapshot = df["order_date"].max()
    cust = (df.groupby("customer_id")
              .agg(first_order=("order_date", "min"),
                   last_order=("order_date", "max"),
                   frequency=("order_id", "nunique"),
                   monetary=("revenue", "sum"),
                   profit=("profit", "sum"),
                   units=("quantity", "sum"))
              .reset_index())
    cust["recency_days"] = (snapshot - cust["last_order"]).dt.days
    cust["tenure_days"] = (cust["last_order"] - cust["first_order"]).dt.days
    cust["cohort_month"] = cust["first_order"].dt.strftime("%Y-%m")
    cust["monetary"] = cust["monetary"].round(2)
    cust["profit"] = cust["profit"].round(2)
    for c in ("first_order", "last_order"):
        cust[c] = cust[c].dt.strftime("%Y-%m-%d")
    cust.to_sql("mart_customer", con, if_exists="replace", index=False)

    con.commit()
    con.close()
    log.info("Load: warehouse ready at %s "
             "(fact_sales + mart_monthly_sales + mart_customer)",
             settings.warehouse_path)


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #
def run(source: str, settings: Settings | None = None) -> pd.DataFrame:
    settings = settings or Settings()
    raw = extract(source)
    clean = transform(raw)
    report = run_quality_checks(clean)
    if not report.passed:
        raise SystemExit(f"Data quality gate FAILED: {report.failures}")
    log.info("Quality: all %d checks passed", report.total)
    load(clean, settings)
    return clean


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="data/raw/sales_raw.csv")
    args = ap.parse_args()
    run(args.input)


if __name__ == "__main__":
    main()
