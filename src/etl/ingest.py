"""
Flexible ingestion for *arbitrary* company data.

The core ETL (``pipeline.transform``) is tuned to the sample retail schema. This
module generalises ingestion so the dashboard can analyse **any** sales/transaction
export: it auto-detects which uploaded columns map to the canonical analytics
fields, lets the user override the mapping, then normalises the frame into the same
shape the analytics layer expects (revenue / profit / margin / date parts / ...).

Design goals:
  * Zero-config for common exports (Shopify, Stripe, POS, ERP, spreadsheets).
  * Graceful degradation - if there's no customer_id we simply skip RFM/cohorts,
    if there's no cost we skip profitability, etc. (see ``Capabilities``).
  * Never crash on messy input; coerce and report instead.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import pandas as pd

# Canonical field -> list of column-name synonyms (matched case/space-insensitively)
SYNONYMS: dict[str, list[str]] = {
    "order_date": ["order_date", "date", "order date", "invoice_date", "invoicedate",
                   "transaction_date", "timestamp", "created_at", "purchase_date",
                   "order_datetime", "datetime", "day", "posting_date", "sale_date"],
    "order_id": ["order_id", "order id", "orderid", "invoice_no", "invoiceno",
                 "invoice", "invoice_number", "transaction_id", "order_number",
                 "order_no", "receipt", "bill_no", "reference"],
    "customer_id": ["customer_id", "customer id", "customerid", "customer",
                    "client_id", "user_id", "account_id", "customer_name",
                    "buyer", "client", "member_id", "email"],
    "quantity": ["quantity", "qty", "units", "unit", "count", "qty_ordered",
                 "quantity_ordered", "no_of_items"],
    "unit_price": ["unit_price", "price", "unitprice", "selling_price", "sale_price",
                   "rate", "item_price", "list_price", "price_per_unit"],
    "unit_cost": ["unit_cost", "unitcost", "cost", "cogs", "purchase_price",
                  "cost_price", "buy_price", "cost_per_unit"],
    "cost_total": ["total_cost", "cogs_total", "cost_amount", "line_cost",
                   "extended_cost"],
    "revenue": ["revenue", "sales", "amount", "total", "total_price", "line_total",
                "net_sales", "grand_total", "total_amount", "totalamount", "value",
                "gmv", "turnover", "sales_amount", "net_amount", "subtotal",
                "extended_price"],
    "profit": ["profit", "gross_profit", "net_profit", "margin_amount",
               "gross_margin"],
    "product": ["product", "product_name", "item", "item_name", "sku",
                "description", "stockcode", "product_id", "item_description",
                "productname"],
    "category": ["category", "product_category", "dept", "department", "segment",
                 "type", "product_line", "product_type", "group", "family"],
    "region": ["region", "country", "state", "location", "market", "territory",
               "area", "city", "geo", "province", "zone"],
    "channel": ["channel", "sales_channel", "source", "medium", "platform",
                "order_channel", "store_type", "store"],
}

# fields the user picks from in the UI (order matters for display)
MAPPABLE = list(SYNONYMS.keys())
DIMENSIONS = ["product", "category", "region", "channel"]


@dataclass
class Capabilities:
    """What analyses the normalised frame can support."""
    rows_in: int = 0
    rows_out: int = 0
    has_date: bool = False
    has_time_series: bool = False   # >= 3 distinct months
    has_customer: bool = False
    has_profit: bool = False
    dimensions: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).lower())


def auto_map(columns: list[str]) -> dict[str, str]:
    """Best-effort guess of {canonical_field: source_column} from column names."""
    norm_cols = {c: _norm(c) for c in columns}
    mapping: dict[str, str] = {}
    used: set[str] = set()

    # pass 1: exact normalised matches (highest confidence)
    for field_name, syns in SYNONYMS.items():
        norm_syns = {_norm(s) for s in syns}
        for col, nc in norm_cols.items():
            if col not in used and nc in norm_syns:
                mapping[field_name] = col
                used.add(col)
                break

    # pass 2: substring / fuzzy matches for anything still unmapped
    for field_name, syns in SYNONYMS.items():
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


def normalize(df: pd.DataFrame, mapping: dict[str, str]) -> tuple[pd.DataFrame, Capabilities]:
    """Apply a column mapping and produce a canonical analytics frame.

    Raises ValueError only when there is no way to compute revenue.
    """
    caps = Capabilities(rows_in=len(df))
    out = pd.DataFrame(index=df.index)

    # ids + dimensions (kept as trimmed strings)
    for fld in ["order_id", "customer_id", *DIMENSIONS]:
        if mapping.get(fld) in df.columns:
            out[fld] = df[mapping[fld]].astype("string").str.strip()

    # date
    if mapping.get("order_date") in df.columns:
        out["order_date"] = pd.to_datetime(df[mapping["order_date"]], errors="coerce")
        caps.has_date = out["order_date"].notna().any()

    # quantity (default 1 when absent)
    if mapping.get("quantity") in df.columns:
        out["quantity"] = pd.to_numeric(df[mapping["quantity"]], errors="coerce")
    else:
        out["quantity"] = 1
        caps.notes.append("No quantity column — defaulted to 1 per line.")

    # revenue: explicit column, else quantity x unit_price
    price = (pd.to_numeric(df[mapping["unit_price"]], errors="coerce")
             if mapping.get("unit_price") in df.columns else None)
    if mapping.get("revenue") in df.columns:
        out["revenue"] = pd.to_numeric(df[mapping["revenue"]], errors="coerce")
    elif price is not None:
        out["revenue"] = (out["quantity"].fillna(1) * price).round(2)
        caps.notes.append("Revenue derived as quantity × unit_price.")
    else:
        raise ValueError(
            "Couldn't find a revenue/sales column. Map a revenue/amount/total column, "
            "or map BOTH a quantity and a unit price column.")

    # cost -> profit -> margin (optional)
    cost = None
    if mapping.get("cost_total") in df.columns:
        cost = pd.to_numeric(df[mapping["cost_total"]], errors="coerce")
    elif mapping.get("unit_cost") in df.columns:
        cost = (out["quantity"].fillna(1)
                * pd.to_numeric(df[mapping["unit_cost"]], errors="coerce")).round(2)
    if cost is not None:
        out["cost"] = cost.clip(lower=0)
    if mapping.get("profit") in df.columns:
        out["profit"] = pd.to_numeric(df[mapping["profit"]], errors="coerce")
    elif "cost" in out.columns:
        out["profit"] = (out["revenue"] - out["cost"]).round(2)
    if "profit" in out.columns:
        out["margin_pct"] = (out["profit"] / out["revenue"].replace(0, pd.NA)
                             * 100).round(2)
        caps.has_profit = out["profit"].notna().any()

    # keep only rows with usable revenue
    out = out[out["revenue"].notna() & (out["quantity"].fillna(1) != 0)].copy()

    # date-derived columns
    if caps.has_date:
        out = out.dropna(subset=["order_date"]).copy()
        out["order_year"] = out["order_date"].dt.year
        out["order_month"] = out["order_date"].dt.month
        out["order_ym"] = out["order_date"].dt.strftime("%Y-%m")
        out["order_dow"] = out["order_date"].dt.day_name()
        caps.has_time_series = out["order_date"].dt.to_period("M").nunique() >= 3

    # synthesise an order id if none provided (each row = one order)
    if "order_id" not in out.columns:
        out["order_id"] = [f"ROW-{i}" for i in range(len(out))]
        caps.notes.append("No order id — each row is treated as its own order.")

    # light standardisation of geography/channel casing
    if "region" in out.columns:
        out["region"] = out["region"].fillna("Unknown").str.title().replace(
            {"": "Unknown", "Nan": "Unknown"})
    if "channel" in out.columns:
        out["channel"] = out["channel"].fillna("Unknown").str.strip()

    caps.has_customer = "customer_id" in out.columns and out["customer_id"].notna().any()
    caps.dimensions = [d for d in DIMENSIONS if d in out.columns
                       and out[d].notna().any()]
    caps.rows_out = len(out)
    return out.reset_index(drop=True), caps
