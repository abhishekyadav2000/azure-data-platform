#!/usr/bin/env python3
"""
Generate raw retail sales data for the ETL pipeline to process.

This simulates a *realistic* messy source system so the downstream analytics tell a
true business story instead of random noise:

  * Growth trend       - revenue trends upward month over month across ~2 years.
  * Seasonality        - Q4 (Nov/Dec) holiday uplift, summer dip.
  * Customer cohorts   - customers are "acquired" in a month, then repeat-purchase
                         with a decaying probability -> real retention curves + LTV.
  * Unit economics     - every line item carries a unit_cost, enabling margin /
                         profitability analysis (not just revenue).
  * Real-world mess    - inconsistent casing, missing values, duplicates, bad types,
                         and price outliers for the ETL/quality gate to clean.

Usage:
  python generate_sample_data.py --rows 5000
"""
import argparse
import csv
import random
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

REGIONS = ["North", "South", "East", "West", "north", "SOUTH", ""]  # messy casing
CATEGORIES = ["Electronics", "Home & Garden", "Apparel", "Grocery", "Toys", "Sports"]
PRODUCTS = {
    "Electronics": ["Headphones", "Smart Watch", "USB-C Cable", "Bluetooth Speaker"],
    "Home & Garden": ["Desk Lamp", "Plant Pot", "Throw Blanket", "Cutlery Set"],
    "Apparel": ["T-Shirt", "Running Shoes", "Winter Jacket", "Baseball Cap"],
    "Grocery": ["Coffee Beans", "Olive Oil", "Granola", "Pasta"],
    "Toys": ["Building Blocks", "Puzzle", "RC Car", "Board Game"],
    "Sports": ["Yoga Mat", "Dumbbells", "Water Bottle", "Tennis Racket"],
}
CHANNELS = ["online", "in-store", "Online", "In-Store", "mobile"]

# Typical gross margin per category (drives unit_cost). Grocery is thin-margin,
# electronics/toys richer -- gives the profitability view something to say.
CATEGORY_MARGIN = {
    "Electronics": 0.42, "Home & Garden": 0.38, "Apparel": 0.55,
    "Grocery": 0.22, "Toys": 0.48, "Sports": 0.45,
}

# 24 months of history (two years) so YoY comparisons are possible.
START = datetime(2023, 1, 1)
N_MONTHS = 24


def _month_start(offset: int) -> datetime:
    year = START.year + (START.month - 1 + offset) // 12
    month = (START.month - 1 + offset) % 12 + 1
    return datetime(year, month, 1)


def _seasonal_multiplier(month_offset: int) -> float:
    """Growth trend * seasonal shape for a given month offset."""
    calendar_month = _month_start(month_offset).month
    trend = 1.0 + 0.03 * month_offset                       # ~3% MoM growth
    season = {11: 1.6, 12: 1.9, 1: 0.8, 2: 0.85,            # holiday spike, Jan slump
              6: 0.9, 7: 1.15, 8: 1.1}.get(calendar_month, 1.0)
    return trend * season


def _acquisition_weights() -> np.ndarray:
    """More customers acquired over time (a growing business)."""
    base = np.array([1.0 + 0.05 * m for m in range(N_MONTHS)])
    return base / base.sum()


def _random_day_in_month(month_offset: int) -> datetime:
    start = _month_start(month_offset)
    nxt = _month_start(month_offset + 1)
    span_days = (nxt - start).days
    return start + timedelta(days=random.randint(0, span_days - 1),
                             hours=random.randint(0, 23),
                             minutes=random.randint(0, 59))


def _dirty(unit_price: float):
    """Inject the same real-world mess the original generator did."""
    if random.random() < 0.05:
        return ""                                   # missing price
    if random.random() < 0.01:
        return round(unit_price * 10, 2)            # price outlier (fat-finger)
    return round(unit_price, 2)


def _line_item(order_id, customer_id, cohort_offset, month_offset, order_counter):
    category = random.choice(CATEGORIES)
    product = random.choice(PRODUCTS[category])
    seasonal = _seasonal_multiplier(month_offset)

    # quantity scales gently with seasonality (people buy more in Q4)
    qty = max(1, int(np.random.poisson(2.2 * min(seasonal, 1.8)) + 1))
    if random.random() < 0.03:
        qty = -qty                                  # bad quantity (mis-coded return)

    base_price = round(random.uniform(5, 400), 2)
    margin = CATEGORY_MARGIN[category] + random.uniform(-0.05, 0.05)
    unit_cost = round(base_price * (1 - margin), 2)  # clean cost, kept as-is
    order_date = _random_day_in_month(month_offset)

    return {
        "order_id": order_id,
        "order_date": order_date.strftime("%Y-%m-%d %H:%M:%S"),
        "region": random.choice(REGIONS),
        "channel": random.choice(CHANNELS),
        "category": category,
        "product": product,
        "quantity": qty,
        "unit_price": _dirty(base_price),
        "unit_cost": unit_cost,
        "customer_id": customer_id,
    }


def generate(n_rows: int):
    acq_w = _acquisition_weights()
    # ~4 line items per customer on average
    n_customers = max(200, n_rows // 4)
    rows = []
    order_seq = 0

    for c in range(1, n_customers + 1):
        customer_id = f"CUST-{c:05d}"
        cohort_offset = int(np.random.choice(N_MONTHS, p=acq_w))

        # repeat-purchase behaviour: geometric # of orders, months apart with decay
        n_orders = 1 + np.random.geometric(0.45)
        month_offset = cohort_offset
        for _ in range(n_orders):
            if month_offset >= N_MONTHS:
                break
            order_seq += 1
            order_id = f"ORD-{order_seq:07d}"
            # 1-3 line items per order
            for _ in range(random.randint(1, 3)):
                rows.append(_line_item(order_id, customer_id, cohort_offset,
                                       month_offset, order_seq))
                if len(rows) >= n_rows:
                    break
            # gap to next purchase (retention decays with larger gaps)
            month_offset += 1 + np.random.geometric(0.5)
            if len(rows) >= n_rows:
                break
        if len(rows) >= n_rows:
            break

    # inject ~1% exact duplicate rows for the dedupe step to catch
    rows += random.sample(rows, k=max(1, len(rows) // 100))
    random.shuffle(rows)
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, default=5000)
    ap.add_argument("--out", default="data/raw/sales_raw.csv")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    random.seed(args.seed)
    np.random.seed(args.seed)

    rows = generate(args.rows)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {len(rows)} raw rows to {args.out}")


if __name__ == "__main__":
    main()
