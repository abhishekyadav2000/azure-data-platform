"""
Security-event ingestion for arbitrary SOC / SIEM / vulnerability exports.

Mirrors the sales ingest pattern: auto-map column synonyms → canonical schema →
``Capabilities`` so the cybersecurity dashboard only shows what the data supports.

Common sources this handles: Splunk CSV, Defender, CrowdStrike, Qualys, Nessus,
Okta/Auth0 auth logs, Cloudflare/WAF exports, generic incident trackers.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import pandas as pd

SECURITY_SYNONYMS: dict[str, list[str]] = {
    "event_time": ["event_time", "timestamp", "time", "datetime", "date",
                   "created_at", "detected_at", "alert_time", "log_time",
                   "occurrence_time", "first_seen", "eventdate", "event_date"],
    "event_id": ["event_id", "alert_id", "incident_id", "id", "ticket_id",
                 "case_id", "uid", "alertid"],
    "severity": ["severity", "priority", "urgency", "level", "sev",
                 "alert_severity", "risk_level", "criticality"],
    "event_type": ["event_type", "alert_type", "category", "threat_type",
                   "incident_type", "attack_type", "technique", "rule_name",
                   "signature", "title", "alert_name", "event"],
    "source_ip": ["source_ip", "src_ip", "srcip", "client_ip", "attacker_ip",
                  "ip", "ip_address", "origin_ip", "remote_ip"],
    "dest_ip": ["dest_ip", "dst_ip", "dstip", "destination_ip", "target_ip",
                "server_ip"],
    "user": ["user", "username", "account", "user_id", "userid", "actor",
             "principal", "email", "login", "identity"],
    "host": ["host", "hostname", "asset", "device", "computer", "endpoint",
             "machine", "server", "fqdn", "asset_name"],
    "status": ["status", "state", "disposition", "resolution", "ticket_status",
               "alert_status"],
    "action": ["action", "outcome", "result", "response", "verdict",
               "block_action"],
    "country": ["country", "geo", "geo_country", "nation", "region", "location"],
    "risk_score": ["risk_score", "score", "risk", "cvss", "cvss_score",
                   "threat_score", "confidence"],
}

SECURITY_MAPPABLE = list(SECURITY_SYNONYMS.keys())

_SEVERITY_RANK = {
    "critical": 5, "crit": 5, "p1": 5, "sev1": 5, "1": 5,
    "high": 4, "p2": 4, "sev2": 4, "2": 4,
    "medium": 3, "med": 3, "moderate": 3, "p3": 3, "sev3": 3, "3": 3,
    "low": 2, "p4": 2, "sev4": 2, "4": 2,
    "info": 1, "informational": 1, "none": 1, "p5": 1, "5": 1,
}
_SEVERITY_LABEL = {5: "Critical", 4: "High", 3: "Medium", 2: "Low", 1: "Info"}


@dataclass
class SecurityCapabilities:
    rows_in: int = 0
    rows_out: int = 0
    has_time: bool = False
    has_time_series: bool = False
    has_severity: bool = False
    has_user: bool = False
    has_host: bool = False
    has_ip: bool = False
    has_status: bool = False
    has_risk_score: bool = False
    dimensions: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def detect_domain(columns: list[str]) -> str:
    """Guess 'security' vs 'sales' from column headers. Ties break to sales."""
    sales_hits = {"revenue", "sales", "order", "invoice", "unitprice", "quantity",
                  "customer", "product", "sku", "gmv", "cogs"}
    sec_hits = {"severity", "alert", "threat", "srcip", "sourceip", "cvss",
                "hostname", "malware", "incident", "firewall", "auth",
                "failedlogin", "ipsignature", "ioc", "cve"}
    norms = {_norm(c) for c in columns}
    s = sum(1 for h in sales_hits if any(h in n for n in norms))
    c = sum(1 for h in sec_hits if any(h in n for n in norms))
    if c > s:
        return "security"
    if s > c:
        return "sales"
    # shared words like date/user alone aren't enough — prefer manual pick
    return "unknown"


def auto_map_security(columns: list[str]) -> dict[str, str]:
    norm_cols = {c: _norm(c) for c in columns}
    mapping: dict[str, str] = {}
    used: set[str] = set()
    for field_name, syns in SECURITY_SYNONYMS.items():
        norm_syns = {_norm(s) for s in syns}
        for col, nc in norm_cols.items():
            if col not in used and nc in norm_syns:
                mapping[field_name] = col
                used.add(col)
                break
    for field_name, syns in SECURITY_SYNONYMS.items():
        if field_name in mapping:
            continue
        norm_syns = [_norm(s) for s in syns]
        for col, nc in norm_cols.items():
            if col in used:
                continue
            if any(nc == s or (len(s) >= 4 and (s in nc or nc in s)) for s in norm_syns):
                mapping[field_name] = col
                used.add(col)
                break
    return mapping


def _standardize_severity(series: pd.Series) -> pd.Series:
    """Map free-text / numeric severity (or CVSS) onto Critical…Info labels."""
    raw = series.astype("string").str.strip().str.lower()
    ranks = raw.map(lambda x: _SEVERITY_RANK.get(x) if pd.notna(x) else None)
    nums = pd.to_numeric(series, errors="coerce")
    for i in ranks.index[ranks.isna() & nums.notna()]:
        v = float(nums.loc[i])
        ranks.loc[i] = (5 if v >= 9 else 4 if v >= 7 else 3 if v >= 4
                        else 2 if v >= 0.1 else 1)
    ranks = ranks.fillna(3).astype(int).clip(1, 5)
    return ranks.map(_SEVERITY_LABEL)


def normalize_security(df: pd.DataFrame,
                       mapping: dict[str, str]) -> tuple[pd.DataFrame, SecurityCapabilities]:
    """Produce a canonical security events frame."""
    caps = SecurityCapabilities(rows_in=len(df))
    out = pd.DataFrame(index=df.index)

    # require at least severity OR event_type OR an IP/host to analyse
    if not any(mapping.get(k) in df.columns
               for k in ("severity", "event_type", "source_ip", "host", "user")):
        raise ValueError(
            "Couldn't find security fields. Map at least severity, event type, "
            "source IP, host, or user.")

    for fld in ("event_id", "event_type", "source_ip", "dest_ip", "user", "host",
                "status", "action", "country"):
        if mapping.get(fld) in df.columns:
            out[fld] = df[mapping[fld]].astype("string").str.strip()

    if mapping.get("event_time") in df.columns:
        out["event_time"] = pd.to_datetime(df[mapping["event_time"]], errors="coerce")
        caps.has_time = out["event_time"].notna().any()

    if mapping.get("severity") in df.columns:
        out["severity"] = _standardize_severity(df[mapping["severity"]])
        caps.has_severity = True
    else:
        out["severity"] = "Medium"
        caps.notes.append("No severity column — defaulted to Medium.")
        caps.has_severity = True

    if mapping.get("risk_score") in df.columns:
        out["risk_score"] = pd.to_numeric(df[mapping["risk_score"]], errors="coerce")
        # CVSS-like 0-10 -> 0-100 dashboard scale
        if out["risk_score"].notna().any() and float(out["risk_score"].max()) <= 10:
            out["risk_score"] = (out["risk_score"] * 10).round(1)

    if "event_id" not in out.columns:
        out["event_id"] = [f"EVT-{i}" for i in range(len(out))]
        caps.notes.append("No event id — synthesised per row.")

    if caps.has_time:
        out = out.dropna(subset=["event_time"]).copy()
        out["event_date"] = out["event_time"].dt.date
        out["event_hour"] = out["event_time"].dt.hour
        out["event_dow"] = out["event_time"].dt.day_name()
        out["event_ym"] = out["event_time"].dt.strftime("%Y-%m")
        caps.has_time_series = out["event_time"].dt.to_period("D").nunique() >= 7

    # always compute severity-based risk; fill gaps in explicit score
    sev_to_rank = {v: k for k, v in _SEVERITY_LABEL.items()}
    base = out["severity"].map(sev_to_rank).fillna(3) * 18
    bump = pd.Series(0.0, index=out.index)
    if "status" in out.columns:
        bump += out["status"].str.lower().isin(
            ["open", "new", "active", "investigating"]).astype(float) * 8
    if "action" in out.columns:
        bump += out["action"].str.lower().isin(
            ["blocked", "denied", "failed", "alert"]).astype(float) * 5
    if "event_type" in out.columns:
        hot = out["event_type"].str.lower().str.contains(
            "malware|ransom|exfil|privilege|brute|phish|zero.?day|c2|mfa",
            na=False, regex=True)
        bump += hot.astype(float) * 12
    derived = (base + bump).clip(0, 100).round(1)
    if "risk_score" not in out.columns:
        out["risk_score"] = derived
        caps.notes.append("Risk score derived from severity + status + event signals.")
    else:
        missing = int(out["risk_score"].isna().sum())
        out["risk_score"] = out["risk_score"].fillna(derived)
        if missing:
            caps.notes.append(
                f"Filled {missing} missing risk scores from severity signals.")
    caps.has_risk_score = True

    caps.has_user = "user" in out.columns and out["user"].notna().any()
    caps.has_host = "host" in out.columns and out["host"].notna().any()
    caps.has_ip = "source_ip" in out.columns and out["source_ip"].notna().any()
    caps.has_status = "status" in out.columns and out["status"].notna().any()
    for d in ("event_type", "country", "action", "host", "user"):
        if d in out.columns and out[d].notna().any():
            caps.dimensions.append(d)
    caps.rows_out = len(out)
    return out.reset_index(drop=True), caps
