#!/usr/bin/env python3
"""Load security sample CSV into the local warehouse (fact_security_events)."""
from __future__ import annotations

import argparse
import logging
import sqlite3
from pathlib import Path

import pandas as pd

from src.etl.security_ingest import auto_map_security, normalize_security

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s")
log = logging.getLogger("sec-etl")


def run(source: str, warehouse: str = "data/processed/warehouse.db") -> pd.DataFrame:
    raw = pd.read_csv(source, dtype=str)
    log.info("Extract: %d raw security rows from %s", len(raw), source)
    mapping = auto_map_security(list(raw.columns))
    log.info("Auto-map: %s", mapping)
    clean, caps = normalize_security(raw, mapping)
    log.info("Transform: %d clean events (avg risk %.1f)",
             caps.rows_out, clean["risk_score"].mean())

    Path(warehouse).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(warehouse)
    clean.to_sql("fact_security_events", con, if_exists="replace", index=False)

    # daily severity mart for fast charts
    if caps.has_time:
        daily = (clean.assign(day=clean["event_time"].dt.strftime("%Y-%m-%d"))
                       .groupby(["day", "severity"], as_index=False)
                       .agg(events=("event_id", "count"),
                            avg_risk=("risk_score", "mean")))
        daily["avg_risk"] = daily["avg_risk"].round(1)
        daily.to_sql("mart_security_daily", con, if_exists="replace", index=False)

    con.commit()
    con.close()
    log.info("Load: fact_security_events (+ mart_security_daily) → %s", warehouse)
    return clean


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="data/raw/security_events_raw.csv")
    ap.add_argument("--warehouse", default="data/processed/warehouse.db")
    args = ap.parse_args()
    run(args.input, args.warehouse)


if __name__ == "__main__":
    main()
