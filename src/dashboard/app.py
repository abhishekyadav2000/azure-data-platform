"""
Multi-domain analytics dashboard (Streamlit + Altair).

Domains:
  * **Sales Analytics** — retail / commercial KPIs, RFM, cohorts, Pareto, forecast
  * **Cybersecurity Analytics** — SOC KPIs, threat landscape, identity risk,
    asset ranking, volume anomaly detection

Each domain supports:
  * Sample data from the warehouse produced by the ETL pipelines
  * Upload ANY company's CSV/Excel — auto column-mapping + graceful degradation

Run:  streamlit run src/dashboard/app.py
"""
import sqlite3
import sys
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

sys.path.append(str(Path(__file__).resolve().parents[2]))
from src.analytics import (  # noqa: E402
    kpis, rfm_table, rfm_segment_summary, cohort_retention, pareto,
    monthly_series, yoy_growth, seasonal_trend_forecast,
)
from src.etl.ingest import (  # noqa: E402
    auto_map, normalize, MAPPABLE, Capabilities,
)
from src.etl.security_ingest import detect_domain  # noqa: E402
from src.dashboard import security_views  # noqa: E402

WAREHOUSE = Path(__file__).resolve().parents[2] / "data" / "processed" / "warehouse.db"

st.set_page_config(page_title="Azure Data Platform Analytics", layout="wide",
                   initial_sidebar_state="expanded")


def _money(x):
    return "—" if pd.isna(x) else f"${x:,.0f}"


def _pct(x):
    return "—" if pd.isna(x) else f"{x:.1f}%"


@st.cache_data
def load_sample():
    con = sqlite3.connect(WAREHOUSE)
    fact = pd.read_sql("SELECT * FROM fact_sales", con)
    con.close()
    fact["order_date"] = pd.to_datetime(fact["order_date"])
    caps = Capabilities(
        rows_in=len(fact), rows_out=len(fact), has_date=True, has_time_series=True,
        has_customer=True, has_profit=True,
        dimensions=["product", "category", "region", "channel"])
    return fact, caps


@st.cache_data
def read_upload(name: str, data: bytes) -> pd.DataFrame:
    from io import BytesIO
    if name.lower().endswith((".xlsx", ".xls")):
        return pd.read_excel(BytesIO(data))
    return pd.read_csv(BytesIO(data))


TEMPLATE = ("order_date,order_id,customer_id,product,category,region,channel,"
            "quantity,unit_price,unit_cost\n"
            "2024-01-05,ORD-1001,CUST-01,Widget A,Hardware,North,online,2,49.99,28.00\n"
            "2024-01-06,ORD-1002,CUST-02,Widget B,Hardware,South,in_store,1,89.00,55.00\n")


def source_ui():
    st.sidebar.header("Data source")
    mode = st.sidebar.radio("Choose data", ["Sample company", "Upload your data"],
                            key="sales_mode", label_visibility="collapsed")

    if mode == "Sample company":
        return load_sample()

    st.sidebar.download_button("Download CSV template", TEMPLATE,
                               file_name="sales_template.csv", mime="text/csv",
                               key="sales_tpl")
    up = st.sidebar.file_uploader("Upload CSV or Excel", type=["csv", "xlsx", "xls"],
                                  key="sales_up")
    if up is None:
        _upload_instructions()
        return None, None

    try:
        raw = read_upload(up.name, up.getvalue())
    except Exception as e:  # noqa: BLE001
        st.error(f"Couldn't read the file: {e}")
        return None, None
    if raw.empty:
        st.error("The uploaded file has no rows.")
        return None, None

    if detect_domain(list(raw.columns)) == "security":
        st.warning("These columns look like **security** telemetry. Switch Domain to "
                   "**Cybersecurity**, or continue if this is intentional.")

    st.success(f"Loaded **{len(raw):,} rows** and **{len(raw.columns)} columns** "
               f"from `{up.name}`.")
    guess = auto_map(list(raw.columns))

    with st.expander("Column mapping — auto-detected, adjust if needed", expanded=True):
        st.caption("We matched your columns to the analytics fields below. "
                   "Change any that look wrong. You need **revenue** (or **quantity "
                   "+ unit price**) and ideally a **date**. Everything else unlocks "
                   "extra analysis.")
        cols = ["— not available —"] + list(raw.columns)
        mapping = {}
        grid = st.columns(3)
        for i, fldname in enumerate(MAPPABLE):
            default = guess.get(fldname)
            idx = cols.index(default) if default in cols else 0
            sel = grid[i % 3].selectbox(fldname, cols, index=idx, key=f"map_{fldname}")
            if sel != "— not available —":
                mapping[fldname] = sel

    try:
        fact, caps = normalize(raw, mapping)
    except ValueError as e:
        st.error(str(e))
        return None, None
    if fact.empty:
        st.error("After cleaning there were no usable rows (check the revenue/date "
                 "columns).")
        return None, None

    st.info(f"Prepared **{caps.rows_out:,}** analyzable rows. "
            + (" · ".join(caps.notes) if caps.notes else ""))
    return fact, caps


def _upload_instructions():
    st.title("Sales Analytics")
    st.markdown(
        "Upload **any company's sales or transaction export** (CSV or Excel) and "
        "this tool will clean it, map its columns automatically, and generate a full "
        "analytics workspace — KPIs, trends & forecast, customer segmentation, cohort "
        "retention, product Pareto, and profitability.")
    c1, c2 = st.columns(2)
    with c1:
        st.subheader("Minimum you need")
        st.markdown("- A **revenue / sales / amount** column *(or* **quantity** *and* "
                    "**unit price** *so it can be computed)*")
        st.subheader("Unlocks more analysis")
        st.markdown("- **Date** → trends, forecast, cohorts\n"
                    "- **Customer id** → RFM segmentation, retention, LTV\n"
                    "- **Cost** → profit & margin\n"
                    "- **Product / category / region / channel** → breakdowns & Pareto")
    with c2:
        st.subheader("How to start")
        st.markdown("1. Domain → **Sales Analytics**\n"
                    "2. Pick **Upload your data**\n"
                    "3. Confirm the auto-detected column mapping\n"
                    "4. Explore the tabs")
        st.caption("Or switch Domain to **Cybersecurity** for SOC / SIEM / auth logs. "
                   "Nothing leaves your machine.")
    st.divider()
    st.caption("Tip: download the CSV template from the sidebar to see the ideal shape.")


def apply_filters(fact: pd.DataFrame, caps: Capabilities):
    with st.sidebar:
        st.header("Filters")
        start = end = None
        if caps.has_date:
            dmin, dmax = fact["order_date"].min().date(), fact["order_date"].max().date()
            dr = st.date_input("Date range", (dmin, dmax), min_value=dmin, max_value=dmax,
                               key="sales_dates")
            if isinstance(dr, (list, tuple)) and len(dr) == 2:
                start = pd.Timestamp(dr[0])
                end = pd.Timestamp(dr[1]) + pd.Timedelta(days=1)

        selections = {}
        for dim in ["region", "category", "channel"]:
            if dim in caps.dimensions:
                opts = sorted(fact[dim].dropna().unique())
                if 1 < len(opts) <= 50:
                    selections[dim] = st.multiselect(dim.title(), opts, default=opts,
                                                     key=f"sales_{dim}")

    mask = pd.Series(True, index=fact.index)
    if start is not None:
        mask &= (fact["order_date"] >= start) & (fact["order_date"] < end)
    for dim, vals in selections.items():
        mask &= fact[dim].isin(vals)
    return fact[mask].copy(), (start, end, selections)


def _prev_window(fact, caps, ctx):
    start, end, selections = ctx
    if start is None:
        return None
    span = end - start
    m = (fact["order_date"] >= start - span) & (fact["order_date"] < start)
    for dim, vals in selections.items():
        m &= fact[dim].isin(vals)
    prev = fact[m]
    return prev if not prev.empty else None


def tab_overview(f, caps, prev):
    k = kpis(f)
    kp = kpis(prev) if prev is not None else None

    def d(cur, prv):
        if not kp or prv in (0, None) or pd.isna(prv) or pd.isna(cur):
            return None
        return f"{(cur - prv) / prv * 100:+.1f}%"

    metrics = [("Revenue", _money(k["revenue"]), d(k["revenue"], kp and kp["revenue"]))]
    if caps.has_profit:
        metrics += [("Profit", _money(k["profit"]), d(k["profit"], kp and kp["profit"])),
                    ("Margin", _pct(k["margin_pct"]),
                     (f"{k['margin_pct'] - kp['margin_pct']:+.1f} pts"
                      if kp and not pd.isna(kp["margin_pct"]) else None))]
    metrics.append(("Orders", f"{k['orders']:,}", d(k["orders"], kp and kp["orders"])))
    if caps.has_customer:
        metrics.append(("Customers", f"{k['customers']:,}",
                        d(k["customers"], kp and kp["customers"])))
    metrics.append(("Avg order value", f"${k['aov']:,.2f}",
                    d(k["aov"], kp and kp["aov"])))

    for col, (label, val, delta) in zip(st.columns(len(metrics)), metrics):
        col.metric(label, val, delta)
    if kp:
        st.caption("Deltas compare the selected window to the preceding equal-length "
                   "period.")
    st.divider()

    if caps.has_date:
        value_cols = ["revenue"] + (["profit"] if caps.has_profit else [])
        m = (f.assign(month=f["order_date"].dt.to_period("M").dt.to_timestamp())
               .groupby("month")[value_cols].sum().reset_index()
               .melt("month", var_name="metric", value_name="amount"))
        st.altair_chart(
            alt.Chart(m).mark_line(point=True).encode(
                x=alt.X("month:T", title=None),
                y=alt.Y("amount:Q", title="Amount ($)"),
                color=alt.Color("metric:N", title=None,
                                scale=alt.Scale(scheme="tableau10")))
            .properties(height=280, title="Revenue"
                        + (" vs profit" if caps.has_profit else "") + " by month"),
            use_container_width=True)

    dims = [d for d in ["category", "region", "channel", "product"]
            if d in caps.dimensions][:2]
    if dims:
        for dim, col in zip(dims, st.columns(len(dims))):
            g = f.groupby(dim)["revenue"].sum().sort_values(ascending=False).head(15) \
                 .reset_index()
            col.altair_chart(
                alt.Chart(g).mark_bar().encode(
                    x=alt.X("revenue:Q", title="Revenue ($)"),
                    y=alt.Y(f"{dim}:N", sort="-x", title=None),
                    color=alt.Color(f"{dim}:N", legend=None))
                .properties(height=280, title=f"Revenue by {dim}"),
                use_container_width=True)


def tab_trend(f, caps, prev):
    st.subheader("Revenue trend, moving average & forecast")
    rev = monthly_series(f, "revenue")
    if len(rev) >= 3:
        horizon = st.slider("Forecast horizon (months)", 3, 12, 6)
        fc = seasonal_trend_forecast(rev, periods=horizon)
        ma = rev.rolling(3, min_periods=1).mean()
        base = alt.Chart(fc).encode(x=alt.X("month:T", title=None))
        actual = base.mark_line(point=True, color="#4C78A8").encode(
            y=alt.Y("actual:Q", title="Revenue ($)"))
        forecast = base.mark_line(strokeDash=[5, 5], color="#F58518").encode(y="forecast:Q")
        band = base.mark_area(opacity=0.15, color="#F58518").encode(
            y="lower:Q", y2="upper:Q")
        ma_df = ma.reset_index(); ma_df.columns = ["month", "ma3"]
        ma_line = (alt.Chart(ma_df).mark_line(color="#54A24B", strokeDash=[2, 2])
                   .encode(x="month:T", y="ma3:Q"))
        st.altair_chart((band + actual + ma_line + forecast).properties(height=320),
                        use_container_width=True)
        st.caption("Blue = actual · green dashed = 3-month moving average · "
                   "orange dashed = forecast with 95% interval "
                   "(linear trend + seasonal decomposition).")

    st.divider()
    st.subheader("Growth: month-over-month & year-over-year")
    g = yoy_growth(f, "revenue")
    g["mom_pct"] = (g["revenue"].pct_change() * 100).round(1)
    show = g[["month", "revenue", "mom_pct", "yoy_pct"]].copy()
    show["month"] = show["month"].dt.strftime("%Y-%m")
    show["revenue"] = show["revenue"].round(0)
    st.dataframe(show.rename(columns={"revenue": "Revenue", "mom_pct": "MoM %",
                                      "yoy_pct": "YoY %"}),
                 use_container_width=True, hide_index=True)


def tab_customers(f, caps, prev):
    st.subheader("RFM customer segmentation")
    rfm = rfm_table(f)
    summ = rfm_segment_summary(rfm)
    left, right = st.columns([3, 2])
    with left:
        st.altair_chart(
            alt.Chart(summ).mark_bar().encode(
                x=alt.X("total_revenue:Q", title="Revenue ($)"),
                y=alt.Y("segment:N", sort="-x", title=None),
                color=alt.Color("segment:N", legend=None),
                tooltip=["segment", "customers", "total_revenue", "avg_ltv"])
            .properties(height=280, title="Revenue by customer segment"),
            use_container_width=True)
    with right:
        st.dataframe(summ.rename(columns={
            "segment": "Segment", "customers": "Customers", "avg_ltv": "Avg LTV",
            "revenue_share_pct": "Rev %"})[["Segment", "Customers", "Avg LTV", "Rev %"]],
            use_container_width=True, hide_index=True)

    if caps.has_date:
        st.divider()
        st.subheader("Cohort retention (%)")
        coh = cohort_retention(f)
        if not coh.empty and coh.shape[1] > 1:
            long = coh.reset_index().melt("cohort", var_name="period",
                                          value_name="retention").dropna()
            long["period"] = long["period"].astype(int)
            heat = alt.Chart(long).mark_rect().encode(
                x=alt.X("period:O", title="Months since first purchase"),
                y=alt.Y("cohort:O", title="Acquisition cohort"),
                color=alt.Color("retention:Q", scale=alt.Scale(scheme="blues"),
                                title="Retention %"),
                tooltip=["cohort", "period", "retention"]) \
                .properties(height=28 * long["cohort"].nunique() + 40)
            text = heat.mark_text(baseline="middle", fontSize=10).encode(
                text=alt.Text("retention:Q", format=".0f"),
                color=alt.condition("datum.retention > 50", alt.value("white"),
                                    alt.value("black")))
            st.altair_chart(heat + text, use_container_width=True)


def tab_products(f, caps, prev):
    dim = "product" if "product" in caps.dimensions else caps.dimensions[0]
    st.subheader(f"Pareto analysis — revenue concentration by {dim}")
    par = pareto(f, dim, "revenue").head(20)
    order = par[dim].tolist()
    bars = alt.Chart(par).mark_bar(color="#4C78A8").encode(
        x=alt.X(f"{dim}:N", sort=order, title=None, axis=alt.Axis(labelAngle=-40)),
        y=alt.Y("revenue:Q", title="Revenue ($)"))
    line = alt.Chart(par).mark_line(color="#E45756", point=True).encode(
        x=alt.X(f"{dim}:N", sort=order),
        y=alt.Y("cumulative_pct:Q", title="Cumulative %",
                axis=alt.Axis(orient="right")))
    st.altair_chart((alt.layer(bars, line).resolve_scale(y="independent")
                     .properties(height=340, width="container")),
                    use_container_width=True)
    n80 = int((par["cumulative_pct"] <= 80).sum()) + 1
    st.caption(f"Top **{n80}** {dim}s drive ~80% of revenue in the current selection.")

    st.divider()
    agg = {"revenue": ("revenue", "sum")}
    if caps.has_profit:
        agg["profit"] = ("profit", "sum")
    if "quantity" in f.columns:
        agg["units"] = ("quantity", "sum")
    top = (f.groupby(dim).agg(**agg).sort_values("revenue", ascending=False)
             .round(2).head(15).reset_index())
    st.dataframe(top.rename(columns=str.title), use_container_width=True, hide_index=True)


def tab_profit(f, caps, prev):
    dim = "category" if "category" in caps.dimensions else caps.dimensions[0]
    st.subheader(f"Profitability by {dim}")
    prof = (f.groupby(dim).agg(revenue=("revenue", "sum"), profit=("profit", "sum"))
              .reset_index())
    prof["margin_pct"] = (prof["profit"] / prof["revenue"] * 100).round(1)
    left, right = st.columns(2)
    with left:
        st.altair_chart(
            alt.Chart(prof).mark_bar().encode(
                x=alt.X("margin_pct:Q", title="Margin %"),
                y=alt.Y(f"{dim}:N", sort="-x", title=None),
                color=alt.Color("margin_pct:Q",
                                scale=alt.Scale(scheme="redyellowgreen"), legend=None),
                tooltip=[dim, "revenue", "profit", "margin_pct"])
            .properties(height=300, title=f"Gross margin by {dim}"),
            use_container_width=True)
    with right:
        st.dataframe(prof.rename(columns={
            dim: dim.title(), "revenue": "Revenue", "profit": "Profit",
            "margin_pct": "Margin %"}).round(0),
            use_container_width=True, hide_index=True)

    pdim = "product" if "product" in caps.dimensions else dim
    st.divider()
    st.subheader(f"{pdim.title()} revenue vs profit"
                 + (" (bubble = units)" if "quantity" in f.columns else ""))
    agg = {"revenue": ("revenue", "sum"), "profit": ("profit", "sum")}
    if "quantity" in f.columns:
        agg["units"] = ("quantity", "sum")
    group = [pdim] + (["category"] if "category" in caps.dimensions and pdim != "category"
                      else [])
    pp = f.groupby(group).agg(**agg).reset_index()
    enc = dict(x=alt.X("revenue:Q", title="Revenue ($)"),
               y=alt.Y("profit:Q", title="Profit ($)"),
               tooltip=group + list(agg.keys()))
    if "units" in pp.columns:
        enc["size"] = alt.Size("units:Q", title="Units", scale=alt.Scale(range=[30, 600]))
    if "category" in pp.columns:
        enc["color"] = alt.Color("category:N", title="Category")
    st.altair_chart(alt.Chart(pp).mark_circle(opacity=0.7).encode(**enc)
                    .properties(height=360).interactive(), use_container_width=True)


def render_sales():
    fact, caps = source_ui()
    if fact is None:
        return

    st.title("Sales Analytics")
    st.caption("Executive KPIs · trend & forecast · customer segmentation · "
               "profitability — adapts to whatever your data supports.")

    f, ctx = apply_filters(fact, caps)
    if f.empty:
        st.warning("No data matches the current filters.")
        return
    prev = _prev_window(fact, caps, ctx) if caps.has_date else None

    specs = [("Overview", tab_overview)]
    if caps.has_time_series:
        specs.append(("Trends & Forecast", tab_trend))
    if caps.has_customer:
        specs.append(("Customers", tab_customers))
    if caps.dimensions:
        specs.append(("Products", tab_products))
    if caps.has_profit and caps.dimensions:
        specs.append(("Profitability", tab_profit))

    skipped = []
    if not caps.has_time_series:
        skipped.append("Trends/Forecast (needs a date column with ≥3 months)")
    if not caps.has_customer:
        skipped.append("Customer segmentation & retention (needs a customer id)")
    if not caps.has_profit:
        skipped.append("Profitability (needs a cost or profit column)")
    if skipped:
        st.caption("Add these columns to unlock: " + " · ".join(skipped))

    for tab, (label, fn) in zip(st.tabs([s[0] for s in specs]), specs):
        with tab:
            fn(f, caps, prev)


def main():
    st.sidebar.title("Azure Data Platform")
    domain = st.sidebar.radio(
        "Domain",
        ["Sales Analytics", "Cybersecurity Analytics"],
        help="Same platform — pick the analysis mode that matches your data / audience.")

    if domain == "Cybersecurity Analytics":
        fact, caps = security_views.source_ui(read_upload)
        if fact is not None:
            security_views.render(fact, caps)
    else:
        render_sales()


main()
