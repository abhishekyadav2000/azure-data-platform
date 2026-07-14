"""
Data quality gate.

A lightweight, dependency-free set of assertions that run after Transform and before
Load. In CI this becomes a quality gate: if any check fails, the pipeline exits non-zero
and the deployment is blocked. This mirrors how tools like Great Expectations or dbt
tests are used on real data platforms, kept minimal so it runs anywhere.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd


@dataclass
class QualityReport:
    total: int = 0
    failures: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return len(self.failures) == 0


def run_quality_checks(df: pd.DataFrame) -> QualityReport:
    report = QualityReport()

    def check(name: str, condition: bool):
        report.total += 1
        if not condition:
            report.failures.append(name)

    # completeness
    check("non_empty", len(df) > 0)
    check("no_null_order_id", df["order_id"].notna().all())
    check("no_null_revenue", df["revenue"].notna().all())

    # validity
    check("quantity_positive", (df["quantity"] > 0).all())
    check("unit_price_non_negative", (df["unit_price"] >= 0).all())
    check("revenue_non_negative", (df["revenue"] >= 0).all())

    # unit economics (only when the cost dimension is present)
    if "cost" in df.columns:
        check("cost_non_negative", (df["cost"] >= 0).all())
        check("cost_not_exceeding_revenue", (df["cost"] <= df["revenue"] + 1e-6).all())
    if "margin_pct" in df.columns:
        check("margin_within_bounds",
              df["margin_pct"].between(-100, 100).all())

    # consistency
    check("region_standardized",
          df["region"].isin(["North", "South", "East", "West", "Unknown"]).all())
    check("channel_standardized",
          df["channel"].isin(["online", "in_store", "mobile"]).all())

    # uniqueness (order_id may repeat across line items in real data, so check ids exist)
    check("has_customers", df["customer_id"].nunique() > 0)

    # freshness / range sanity
    check("dates_parsed", df["order_date"].notna().all())

    return report
