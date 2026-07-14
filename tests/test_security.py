"""Tests for cybersecurity ingest + analytics."""
import pandas as pd
import pytest

from src.etl.security_ingest import (
    auto_map_security, normalize_security, detect_domain,
)
from src.analytics.security import (
    security_kpis, severity_breakdown, asset_risk, volume_anomalies,
    failed_auth_summary,
)


def test_detect_domain():
    assert detect_domain(["InvoiceDate", "UnitPrice", "CustomerID", "Quantity"]) == "sales"
    assert detect_domain(["timestamp", "severity", "src_ip", "hostname", "alert_type"]) == "security"


def test_auto_map_security_siem_style():
    cols = ["timestamp", "alert_id", "severity", "alert_type", "src_ip",
            "hostname", "username", "status", "country", "cvss_score"]
    m = auto_map_security(cols)
    assert m["event_time"] == "timestamp"
    assert m["severity"] == "severity"
    assert m["source_ip"] == "src_ip"
    assert m["host"] == "hostname"
    assert m["user"] == "username"
    assert m["risk_score"] == "cvss_score"


def test_normalize_security_and_kpis():
    df = pd.DataFrame({
        "timestamp": pd.date_range("2024-10-01", periods=20, freq="D").astype(str),
        "severity": ["Critical", "High", "Medium", "Low"] * 5,
        "alert_type": ["Failed Login", "Malware Detected"] * 10,
        "src_ip": ["1.1.1.1", "2.2.2.2"] * 10,
        "hostname": ["srv-web-01", "srv-db-01"] * 10,
        "username": ["user1", "admin"] * 10,
        "status": ["open", "closed"] * 10,
    })
    out, caps = normalize_security(df, auto_map_security(list(df.columns)))
    assert caps.has_time and caps.has_host and caps.has_user and caps.has_ip
    assert "risk_score" in out.columns
    k = security_kpis(out)
    assert k["events"] == 20
    assert k["critical"] == 5
    assert not severity_breakdown(out).empty
    assert not asset_risk(out).empty
    assert not failed_auth_summary(out).empty


def test_volume_anomalies_flags_spike():
    days = pd.date_range("2024-10-01", periods=30, freq="D")
    # 29 quiet days + 1 spike
    rows = []
    for d in days:
        n = 80 if d == days[15] else 10
        for i in range(n):
            rows.append({"event_time": d, "severity": "Medium",
                         "event_id": f"e{d.day}-{i}", "risk_score": 40})
    df = pd.DataFrame(rows)
    anom = volume_anomalies(df, z_threshold=2.0)
    assert anom["is_anomaly"].any()


def test_normalize_requires_signal():
    with pytest.raises(ValueError):
        normalize_security(pd.DataFrame({"foo": [1], "bar": [2]}), {})
