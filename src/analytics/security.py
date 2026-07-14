"""Cybersecurity analytics: SOC KPIs, threat landscape, identity risk, anomalies.

Operates on the canonical security frame from ``security_ingest.normalize_security``.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

_SEV_ORDER = ["Critical", "High", "Medium", "Low", "Info"]
_SEV_WEIGHT = {"Critical": 5, "High": 4, "Medium": 3, "Low": 2, "Info": 1}


def security_kpis(df: pd.DataFrame) -> dict:
    """Executive SOC scorecard."""
    n = len(df)
    crit = int((df["severity"] == "Critical").sum()) if "severity" in df else 0
    high = int((df["severity"] == "High").sum()) if "severity" in df else 0
    open_n = 0
    if "status" in df.columns:
        open_n = int(df["status"].str.lower().isin(
            ["open", "new", "active", "investigating", "in progress"]).sum())
    hosts = int(df["host"].nunique()) if "host" in df.columns else 0
    users = int(df["user"].nunique()) if "user" in df.columns else 0
    ips = int(df["source_ip"].nunique()) if "source_ip" in df.columns else 0
    avg_risk = float(df["risk_score"].mean()) if "risk_score" in df.columns else float("nan")
    return {
        "events": n,
        "critical": crit,
        "high": high,
        "open": open_n,
        "hosts": hosts,
        "users": users,
        "source_ips": ips,
        "avg_risk": avg_risk,
        "critical_pct": (crit / n * 100) if n else 0.0,
    }


def severity_breakdown(df: pd.DataFrame) -> pd.DataFrame:
    g = df["severity"].value_counts().reindex(_SEV_ORDER).dropna().reset_index()
    g.columns = ["severity", "count"]
    g["share_pct"] = (g["count"] / g["count"].sum() * 100).round(1)
    return g


def daily_volume(df: pd.DataFrame) -> pd.DataFrame:
    """Daily alert volume by severity (needs event_time)."""
    d = df.copy()
    d["day"] = d["event_time"].dt.floor("D")
    return d.groupby(["day", "severity"]).size().reset_index(name="events")


def event_type_top(df: pd.DataFrame, n: int = 12) -> pd.DataFrame:
    if "event_type" not in df.columns:
        return pd.DataFrame(columns=["event_type", "events", "avg_risk"])
    aggs: dict = {"events": ("event_id", "count")}
    if "risk_score" in df.columns:
        aggs["avg_risk"] = ("risk_score", "mean")
    g = (df.groupby("event_type").agg(**aggs).reset_index()
           .sort_values("events", ascending=False).head(n))
    if "avg_risk" in g.columns:
        g["avg_risk"] = g["avg_risk"].round(1)
    return g


def failed_auth_summary(df: pd.DataFrame) -> pd.DataFrame:
    """Users with the most failed/suspicious auth activity."""
    if "user" not in df.columns:
        return pd.DataFrame()
    mask = pd.Series(False, index=df.index)
    if "event_type" in df.columns:
        mask |= df["event_type"].str.lower().str.contains(
            "fail|brute|auth|login|credential|impossible|mfa", na=False, regex=True)
    if "action" in df.columns:
        mask |= df["action"].str.lower().isin(["failed", "denied", "blocked"])
    subset = df[mask] if mask.any() else df
    aggs: dict = {
        "events": ("event_id", "count"),
        "critical": ("severity", lambda s: (s == "Critical").sum()),
        "avg_risk": ("risk_score", "mean"),
    }
    if "source_ip" in df.columns:
        aggs["unique_ips"] = ("source_ip", "nunique")
    g = (subset.groupby("user").agg(**aggs).reset_index()
             .sort_values("events", ascending=False).head(15))
    g["avg_risk"] = g["avg_risk"].round(1)
    return g


def asset_risk(df: pd.DataFrame) -> pd.DataFrame:
    """Hosts ranked by composite risk (severity-weighted + volume)."""
    if "host" not in df.columns:
        return pd.DataFrame()
    d = df.copy()
    d["sev_w"] = d["severity"].map(_SEV_WEIGHT).fillna(3)
    g = (d.groupby("host")
           .agg(events=("event_id", "count"),
                critical=("severity", lambda s: (s == "Critical").sum()),
                avg_risk=("risk_score", "mean"),
                max_risk=("risk_score", "max"),
                severity_weight=("sev_w", "sum"))
           .reset_index())
    g["risk_index"] = (0.4 * g["avg_risk"]
                       + 0.3 * g["max_risk"]
                       + 0.2 * (g["severity_weight"] / g["events"] * 20)
                       + 0.1 * np.log1p(g["events"]) * 10).round(1)
    return g.sort_values("risk_index", ascending=False).head(20)


def geo_threats(df: pd.DataFrame) -> pd.DataFrame:
    if "country" not in df.columns:
        return pd.DataFrame()
    return (df.groupby("country")
              .agg(events=("event_id", "count"),
                   critical=("severity", lambda s: (s == "Critical").sum()),
                   avg_risk=("risk_score", "mean"))
              .reset_index()
              .sort_values("events", ascending=False)
              .head(15)
              .assign(avg_risk=lambda x: x["avg_risk"].round(1)))


def volume_anomalies(df: pd.DataFrame, z_threshold: float = 2.0) -> pd.DataFrame:
    """Flag days where alert volume exceeds mean + z*std (simple SOC spike detection)."""
    if "event_time" not in df.columns or len(df) < 14:
        return pd.DataFrame()
    daily = (df.assign(day=df["event_time"].dt.floor("D"))
               .groupby("day").size().rename("events").reset_index())
    mu, sigma = daily["events"].mean(), daily["events"].std(ddof=0)
    if not sigma or np.isnan(sigma):
        return pd.DataFrame()
    daily["zscore"] = ((daily["events"] - mu) / sigma).round(2)
    daily["is_anomaly"] = daily["zscore"] >= z_threshold
    return daily.sort_values("day")


def top_risky_ips(df: pd.DataFrame, n: int = 15) -> pd.DataFrame:
    if "source_ip" not in df.columns:
        return pd.DataFrame()
    aggs: dict = {
        "events": ("event_id", "count"),
        "critical": ("severity", lambda s: (s == "Critical").sum()),
        "avg_risk": ("risk_score", "mean"),
    }
    if "host" in df.columns:
        aggs["hosts"] = ("host", "nunique")
    return (df.groupby("source_ip").agg(**aggs).reset_index()
              .sort_values("avg_risk", ascending=False)
              .head(n)
              .assign(avg_risk=lambda x: x["avg_risk"].round(1)))
