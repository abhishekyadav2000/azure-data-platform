"""Cybersecurity analytics views for the Streamlit dashboard."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from src.analytics.security import (
    security_kpis, severity_breakdown, daily_volume, event_type_top,
    failed_auth_summary, asset_risk, geo_threats, volume_anomalies, top_risky_ips,
)
from src.etl.security_ingest import (
    auto_map_security, normalize_security, SECURITY_MAPPABLE, SecurityCapabilities,
    detect_domain,
)

WAREHOUSE = Path(__file__).resolve().parents[2] / "data" / "processed" / "warehouse.db"

SEC_TEMPLATE = (
    "timestamp,alert_id,severity,alert_type,src_ip,hostname,username,status,action,country\n"
    "2024-11-01 09:15:00,ALT-1,High,Failed Login,185.220.101.45,srv-vpn-01,user012,open,failed,RU\n"
    "2024-11-01 09:16:22,ALT-2,Critical,Malware Detected,10.0.1.44,srv-web-02,svc_etl,investigating,quarantined,US\n"
)

_SEV_COLORS = alt.Scale(
    domain=["Critical", "High", "Medium", "Low", "Info"],
    range=["#E45756", "#F58518", "#EECA3B", "#54A24B", "#4C78A8"],
)


@st.cache_data
def load_sample_security():
    con = sqlite3.connect(WAREHOUSE)
    try:
        fact = pd.read_sql("SELECT * FROM fact_security_events", con)
    except Exception:  # noqa: BLE001
        con.close()
        return None, None
    con.close()
    if fact.empty:
        return None, None
    fact["event_time"] = pd.to_datetime(fact["event_time"])
    caps = SecurityCapabilities(
        rows_in=len(fact), rows_out=len(fact), has_time=True, has_time_series=True,
        has_severity=True, has_user="user" in fact.columns,
        has_host="host" in fact.columns, has_ip="source_ip" in fact.columns,
        has_status="status" in fact.columns, has_risk_score="risk_score" in fact.columns,
        dimensions=[d for d in ("event_type", "country", "action", "host", "user")
                    if d in fact.columns])
    return fact, caps


def _upload_instructions():
    st.title("Cybersecurity Analytics")
    st.markdown(
        "Upload **any SOC / SIEM / EDR / vulnerability / auth log export** "
        "(CSV or Excel). Columns are auto-mapped; analysis adapts to what you have.")
    c1, c2 = st.columns(2)
    with c1:
        st.subheader("Minimum")
        st.markdown("- At least one of: **severity**, **alert/event type**, "
                    "**source IP**, **host**, or **user**")
        st.subheader("Unlocks more")
        st.markdown("- **Timestamp** → volume trends & anomaly detection\n"
                    "- **Severity** → severity mix & critical prioritisation\n"
                    "- **User** → failed-auth / identity risk\n"
                    "- **Host / asset** → asset risk ranking\n"
                    "- **Source IP / country** → attacker concentration & geo")
    with c2:
        st.subheader("How to start")
        st.markdown("1. Domain → **Cybersecurity**\n"
                    "2. **Upload your data**\n"
                    "3. Confirm column mapping\n"
                    "4. Explore SOC tabs")
        st.caption("Works with Splunk/Defender/CrowdStrike/Qualys/Okta-style exports. "
                   "Nothing leaves your machine.")


def source_ui(read_upload):
    """Returns (events_df, caps) or (None, None)."""
    st.sidebar.header("Data source")
    mode = st.sidebar.radio("Security data", ["Sample SOC telemetry", "Upload your data"],
                            key="sec_mode", label_visibility="collapsed")

    if mode == "Sample SOC telemetry":
        loaded = load_sample_security()
        if loaded[0] is None:
            st.error("No security sample in the warehouse. Run:\n"
                     "`python scripts/generate_security_data.py && "
                     "python -m src.etl.security_pipeline`")
            return None, None
        return loaded

    st.sidebar.download_button("Download security CSV template", SEC_TEMPLATE,
                               file_name="security_template.csv", mime="text/csv",
                               key="sec_tpl")
    up = st.sidebar.file_uploader("Upload CSV or Excel", type=["csv", "xlsx", "xls"],
                                  key="sec_up")
    if up is None:
        _upload_instructions()
        return None, None

    try:
        raw = read_upload(up.name, up.getvalue())
    except Exception as e:  # noqa: BLE001
        st.error(f"Couldn't read the file: {e}")
        return None, None

    guessed_domain = detect_domain(list(raw.columns))
    if guessed_domain == "sales":
        st.warning("These columns look more like **sales** data. Switch the Domain "
                   "selector to Sales Analytics, or keep going if this is intentional.")

    st.success(f"Loaded **{len(raw):,} rows** / **{len(raw.columns)} columns** "
               f"from `{up.name}`.")
    guess = auto_map_security(list(raw.columns))
    with st.expander("Column mapping — auto-detected, adjust if needed", expanded=True):
        cols = ["— not available —"] + list(raw.columns)
        mapping = {}
        grid = st.columns(3)
        for i, fld in enumerate(SECURITY_MAPPABLE):
            default = guess.get(fld)
            idx = cols.index(default) if default in cols else 0
            sel = grid[i % 3].selectbox(fld, cols, index=idx, key=f"sec_map_{fld}")
            if sel != "— not available —":
                mapping[fld] = sel
    try:
        fact, caps = normalize_security(raw, mapping)
    except ValueError as e:
        st.error(str(e))
        return None, None
    st.info(f"Prepared **{caps.rows_out:,}** security events. "
            + (" · ".join(caps.notes) if caps.notes else ""))
    return fact, caps


def apply_filters(fact: pd.DataFrame, caps: SecurityCapabilities):
    with st.sidebar:
        st.header("Filters")
        start = end = None
        if caps.has_time:
            dmin = fact["event_time"].min().date()
            dmax = fact["event_time"].max().date()
            dr = st.date_input("Date range", (dmin, dmax), min_value=dmin,
                               max_value=dmax, key="sec_dates")
            if isinstance(dr, (list, tuple)) and len(dr) == 2:
                start = pd.Timestamp(dr[0])
                end = pd.Timestamp(dr[1]) + pd.Timedelta(days=1)

        selections = {}
        if caps.has_severity:
            sevs = [s for s in ["Critical", "High", "Medium", "Low", "Info"]
                    if s in set(fact["severity"])]
            selections["severity"] = st.multiselect("Severity", sevs, default=sevs,
                                                   key="sec_sev")
        if "event_type" in caps.dimensions:
            opts = sorted(fact["event_type"].dropna().unique())
            if len(opts) <= 30:
                selections["event_type"] = st.multiselect(
                    "Event type", opts, default=opts, key="sec_etype")

    mask = pd.Series(True, index=fact.index)
    if start is not None:
        mask &= (fact["event_time"] >= start) & (fact["event_time"] < end)
    for col, vals in selections.items():
        mask &= fact[col].isin(vals)
    return fact[mask].copy()


def tab_overview(f, caps):
    k = security_kpis(f)
    metrics = [
        ("Events", f"{k['events']:,}"),
        ("Critical", f"{k['critical']:,}"),
        ("High", f"{k['high']:,}"),
        ("Open", f"{k['open']:,}" if caps.has_status else "—"),
        ("Avg risk", f"{k['avg_risk']:.0f}" if not pd.isna(k["avg_risk"]) else "—"),
        ("Assets", f"{k['hosts']:,}" if caps.has_host else "—"),
    ]
    for col, (label, val) in zip(st.columns(len(metrics)), metrics):
        col.metric(label, val)

    st.divider()
    left, right = st.columns(2)
    with left:
        sev = severity_breakdown(f)
        st.altair_chart(
            alt.Chart(sev).mark_bar().encode(
                x=alt.X("count:Q", title="Events"),
                y=alt.Y("severity:N", sort=_SEV_COLORS.domain, title=None),
                color=alt.Color("severity:N", scale=_SEV_COLORS, legend=None),
                tooltip=["severity", "count", "share_pct"])
            .properties(height=260, title="Severity mix"),
            use_container_width=True)
    with right:
        et = event_type_top(f, 10)
        if not et.empty:
            st.altair_chart(
                alt.Chart(et).mark_bar().encode(
                    x=alt.X("events:Q", title="Events"),
                    y=alt.Y("event_type:N", sort="-x", title=None),
                    color=alt.value("#E45756"),
                    tooltip=["event_type", "events", "avg_risk"])
                .properties(height=260, title="Top alert types"),
                use_container_width=True)


def tab_threats(f, caps):
    st.subheader("Threat landscape over time")
    if caps.has_time:
        vol = daily_volume(f)
        st.altair_chart(
            alt.Chart(vol).mark_area(opacity=0.7).encode(
                x=alt.X("day:T", title=None),
                y=alt.Y("events:Q", title="Events", stack="normalize"),
                color=alt.Color("severity:N", scale=_SEV_COLORS, title="Severity"),
                tooltip=["day", "severity", "events"])
            .properties(height=280, title="Daily severity mix (normalised)"),
            use_container_width=True)
        st.altair_chart(
            alt.Chart(vol).mark_bar().encode(
                x=alt.X("day:T", title=None),
                y=alt.Y("events:Q", title="Events", stack="zero"),
                color=alt.Color("severity:N", scale=_SEV_COLORS, title="Severity"),
                tooltip=["day", "severity", "events"])
            .properties(height=260, title="Daily alert volume"),
            use_container_width=True)

    left, right = st.columns(2)
    with left:
        geo = geo_threats(f)
        if not geo.empty:
            st.altair_chart(
                alt.Chart(geo).mark_bar().encode(
                    x=alt.X("events:Q"), y=alt.Y("country:N", sort="-x", title=None),
                    color=alt.Color("avg_risk:Q", scale=alt.Scale(scheme="orangered")),
                    tooltip=["country", "events", "critical", "avg_risk"])
                .properties(height=280, title="Events by country"),
                use_container_width=True)
    with right:
        ips = top_risky_ips(f)
        if not ips.empty:
            st.dataframe(ips.rename(columns=str.title), use_container_width=True,
                         hide_index=True)
            st.caption("Highest average risk source IPs in the current window.")


def tab_identity(f, caps):
    st.subheader("Identity & access risk")
    auth = failed_auth_summary(f)
    if auth.empty:
        st.info("No user column / auth-like events in this dataset.")
        return
    left, right = st.columns([3, 2])
    with left:
        st.altair_chart(
            alt.Chart(auth.head(12)).mark_bar().encode(
                x=alt.X("events:Q", title="Suspicious events"),
                y=alt.Y("user:N", sort="-x", title=None),
                color=alt.Color("avg_risk:Q", scale=alt.Scale(scheme="orangered")),
                tooltip=list(auth.columns))
            .properties(height=320, title="Users with the most auth / identity alerts"),
            use_container_width=True)
    with right:
        st.dataframe(auth, use_container_width=True, hide_index=True)
    st.caption("Includes failed logins, brute-force, MFA bypass, and denied actions.")


def tab_assets(f, caps):
    st.subheader("Asset risk ranking")
    ar = asset_risk(f)
    if ar.empty:
        st.info("No host/asset column — upload data with a hostname field to unlock.")
        return
    st.altair_chart(
        alt.Chart(ar.head(15)).mark_bar().encode(
            x=alt.X("risk_index:Q", title="Composite risk index"),
            y=alt.Y("host:N", sort="-x", title=None),
            color=alt.Color("critical:Q", scale=alt.Scale(scheme="reds"),
                            title="Critical"),
            tooltip=["host", "events", "critical", "avg_risk", "max_risk", "risk_index"])
        .properties(height=360, title="Hosts ranked by risk index"),
        use_container_width=True)
    st.dataframe(ar.round(1), use_container_width=True, hide_index=True)
    st.caption("Risk index blends average risk, peak risk, severity weight, and volume.")


def tab_anomalies(f, caps):
    st.subheader("Volume anomaly detection")
    anom = volume_anomalies(f, z_threshold=2.0)
    if anom.empty:
        st.info("Need ≥14 days of timestamps to run spike detection.")
        return
    flagged = anom[anom["is_anomaly"]]
    st.metric("Spike days (z ≥ 2)", f"{len(flagged)}")
    chart = alt.Chart(anom).mark_line(point=True).encode(
        x=alt.X("day:T", title=None),
        y=alt.Y("events:Q", title="Daily events"),
        tooltip=["day", "events", "zscore", "is_anomaly"])
    spikes = alt.Chart(flagged).mark_circle(size=120, color="#E45756").encode(
        x="day:T", y="events:Q")
    rule = alt.Chart(pd.DataFrame({
        "y": [anom["events"].mean() + 2 * anom["events"].std(ddof=0)]
    })).mark_rule(strokeDash=[4, 4], color="#E45756").encode(y="y:Q")
    st.altair_chart((chart + spikes + rule).properties(height=300),
                    use_container_width=True)
    st.caption("Red dots = days where volume is ≥ 2 standard deviations above the mean "
               "(classic SOC spike detector). Dashed line = threshold.")
    if not flagged.empty:
        st.dataframe(flagged, use_container_width=True, hide_index=True)


def render(fact, caps):
    st.title("Cybersecurity Analytics")
    st.caption("SOC KPIs · threat landscape · identity risk · asset ranking · "
               "anomaly detection — adapts to whatever your telemetry supports.")

    f = apply_filters(fact, caps)
    if f.empty:
        st.warning("No events match the current filters.")
        return

    specs = [("Overview", tab_overview)]
    if caps.has_time or "country" in caps.dimensions or caps.has_ip:
        specs.append(("Threat Landscape", tab_threats))
    if caps.has_user:
        specs.append(("Identity & Access", tab_identity))
    if caps.has_host:
        specs.append(("Assets & Risk", tab_assets))
    if caps.has_time:
        specs.append(("Anomalies", tab_anomalies))

    for tab, (label, fn) in zip(st.tabs([s[0] for s in specs]), specs):
        with tab:
            fn(f, caps)
