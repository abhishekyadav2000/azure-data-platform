"""Reusable analytics: KPIs, RFM segmentation, cohort retention, Pareto, forecasting.

These functions operate on the cleaned ``fact_sales`` frame produced by the ETL
pipeline and are shared by the dashboard, the SQL parity checks, and the tests.
Keeping them here (rather than inline in the Streamlit app) makes the "analysis"
layer unit-testable and portable.
"""
from .insights import (
    kpis,
    rfm_table,
    rfm_segment_summary,
    cohort_retention,
    pareto,
    monthly_series,
    yoy_growth,
)
from .forecast import seasonal_trend_forecast
from .security import (
    security_kpis,
    severity_breakdown,
    asset_risk,
    volume_anomalies,
)

__all__ = [
    "kpis",
    "rfm_table",
    "rfm_segment_summary",
    "cohort_retention",
    "pareto",
    "monthly_series",
    "yoy_growth",
    "seasonal_trend_forecast",
    "security_kpis",
    "severity_breakdown",
    "asset_risk",
    "volume_anomalies",
]
