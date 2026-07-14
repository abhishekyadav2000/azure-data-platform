"""Descriptive + behavioural analytics over the sales fact table.

Every function takes the cleaned fact frame (columns: order_id, customer_id,
order_date, revenue, profit, quantity, category, region, channel, product, ...)
and returns tidy pandas objects ready to chart or serialize.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


# --------------------------------------------------------------------------- #
# Headline KPIs
# --------------------------------------------------------------------------- #
def kpis(df: pd.DataFrame) -> dict:
    """Headline metrics for a (possibly filtered) fact frame.

    Robust to missing optional columns (profit / customer_id / quantity): those
    metrics come back as NaN so callers can choose to hide them.
    """
    revenue = float(df["revenue"].sum())
    has_profit = "profit" in df.columns and df["profit"].notna().any()
    profit = float(df["profit"].sum()) if has_profit else float("nan")
    orders = int(df["order_id"].nunique()) if "order_id" in df.columns else len(df)
    has_customer = "customer_id" in df.columns and df["customer_id"].notna().any()
    return {
        "revenue": revenue,
        "profit": profit,
        "margin_pct": (profit / revenue * 100) if (has_profit and revenue) else float("nan"),
        "orders": orders,
        "units": int(df["quantity"].sum()) if "quantity" in df.columns else 0,
        "customers": int(df["customer_id"].nunique()) if has_customer else 0,
        "aov": (revenue / orders) if orders else 0.0,
    }


# --------------------------------------------------------------------------- #
# Time series
# --------------------------------------------------------------------------- #
def monthly_series(df: pd.DataFrame, value: str = "revenue") -> pd.Series:
    """Monthly total of ``value`` indexed by month-start timestamp."""
    s = (df.assign(_m=df["order_date"].dt.to_period("M"))
           .groupby("_m")[value].sum())
    s.index = s.index.to_timestamp()
    return s.sort_index()


def yoy_growth(df: pd.DataFrame, value: str = "revenue") -> pd.DataFrame:
    """Year-over-year growth per calendar month (needs >= 13 months of data)."""
    s = monthly_series(df, value)
    frame = s.reset_index()
    frame.columns = ["month", value]
    frame["prev_year"] = frame[value].shift(12)
    frame["yoy_pct"] = np.where(
        frame["prev_year"].notna() & (frame["prev_year"] != 0),
        (frame[value] - frame["prev_year"]) / frame["prev_year"] * 100,
        np.nan,
    ).round(1)
    return frame


# --------------------------------------------------------------------------- #
# RFM customer segmentation
# --------------------------------------------------------------------------- #
_RFM_SEGMENTS = {
    "Champions": lambda r, f, m: r >= 4 and f >= 4,
    "Loyal": lambda r, f, m: f >= 4 and r >= 2,
    "Big Spenders": lambda r, f, m: m >= 4 and f <= 3,
    "Promising": lambda r, f, m: r >= 4 and f <= 2,
    "At Risk": lambda r, f, m: r <= 2 and f >= 3,
    "Hibernating": lambda r, f, m: r <= 2 and f <= 2,
}


def _quintile(series: pd.Series, reverse: bool = False) -> pd.Series:
    """Score 1-5 via quantile ranking (reverse=True => lower value scores higher)."""
    ranks = series.rank(method="first", pct=True)
    score = np.ceil(ranks * 5).clip(1, 5)
    if reverse:
        score = 6 - score
    return score.astype(int)


def rfm_table(df: pd.DataFrame, snapshot: pd.Timestamp | None = None) -> pd.DataFrame:
    """One row per customer with R/F/M scores and a named segment."""
    snapshot = snapshot or df["order_date"].max()
    g = (df.groupby("customer_id")
           .agg(recency_days=("order_date", lambda s: (snapshot - s.max()).days),
                frequency=("order_id", "nunique"),
                monetary=("revenue", "sum"),
                profit=("profit", "sum"))
           .reset_index())
    g["r"] = _quintile(g["recency_days"], reverse=True)   # recent = high score
    g["f"] = _quintile(g["frequency"])
    g["m"] = _quintile(g["monetary"])

    def label(row):
        for name, rule in _RFM_SEGMENTS.items():
            if rule(row["r"], row["f"], row["m"]):
                return name
        return "Needs Attention"

    g["segment"] = g.apply(label, axis=1)
    g["monetary"] = g["monetary"].round(2)
    g["profit"] = g["profit"].round(2)
    return g


def rfm_segment_summary(rfm: pd.DataFrame) -> pd.DataFrame:
    """Aggregate an rfm_table() into a per-segment scorecard."""
    out = (rfm.groupby("segment")
              .agg(customers=("customer_id", "count"),
                   avg_recency=("recency_days", "mean"),
                   avg_frequency=("frequency", "mean"),
                   total_revenue=("monetary", "sum"),
                   avg_ltv=("monetary", "mean"))
              .reset_index()
              .sort_values("total_revenue", ascending=False))
    for c in ("avg_recency", "avg_frequency", "avg_ltv"):
        out[c] = out[c].round(1)
    out["total_revenue"] = out["total_revenue"].round(2)
    out["revenue_share_pct"] = (out["total_revenue"] /
                                out["total_revenue"].sum() * 100).round(1)
    return out


# --------------------------------------------------------------------------- #
# Cohort retention
# --------------------------------------------------------------------------- #
def cohort_retention(df: pd.DataFrame, max_periods: int = 12) -> pd.DataFrame:
    """Retention matrix: rows = acquisition cohort month, cols = months since,
    values = % of the cohort still active that month."""
    d = df[["customer_id", "order_date"]].copy()
    d["order_month"] = d["order_date"].dt.to_period("M")
    d["cohort"] = d.groupby("customer_id")["order_month"].transform("min")
    d["period"] = (d["order_month"] - d["cohort"]).apply(lambda x: x.n)
    d = d[d["period"] <= max_periods]

    active = (d.groupby(["cohort", "period"])["customer_id"]
                .nunique().reset_index(name="active"))
    sizes = active[active["period"] == 0].set_index("cohort")["active"]
    active["cohort_size"] = active["cohort"].map(sizes)
    active["retention"] = (active["active"] / active["cohort_size"] * 100).round(1)

    matrix = active.pivot(index="cohort", columns="period", values="retention")
    matrix.index = matrix.index.astype(str)
    return matrix


# --------------------------------------------------------------------------- #
# Pareto (80/20) contribution
# --------------------------------------------------------------------------- #
def pareto(df: pd.DataFrame, dim: str = "product",
           value: str = "revenue") -> pd.DataFrame:
    """Contribution table sorted desc with cumulative share of ``value``."""
    g = (df.groupby(dim)[value].sum().sort_values(ascending=False)
           .reset_index())
    total = g[value].sum()
    g["share_pct"] = (g[value] / total * 100).round(2)
    g["cumulative_pct"] = g["share_pct"].cumsum().round(2)
    g[value] = g[value].round(2)
    return g
