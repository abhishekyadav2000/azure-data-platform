#!/usr/bin/env bash
# Bootstrap the data platform locally: generate sales + security data, ETL, test.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "[*] Installing dependencies..."
pip install -r requirements.txt -q

echo "[*] Generating raw SALES sample data..."
python scripts/generate_sample_data.py --rows 5000

echo "[*] Running SALES ETL (extract -> transform -> quality gate -> load)..."
python -m src.etl.pipeline --input data/raw/sales_raw.csv

echo "[*] Generating raw SECURITY sample data..."
python scripts/generate_security_data.py --rows 4000

echo "[*] Running SECURITY ETL (map -> normalize -> load)..."
python -m src.etl.security_pipeline --input data/raw/security_events_raw.csv

echo "[*] Running tests..."
pytest tests/ -q

echo
echo "[*] Launch the dashboard (Sales OR Cybersecurity in the sidebar):"
echo "      streamlit run src/dashboard/app.py"
echo
echo "[*] Explore warehouses:"
echo "      sqlite3 data/processed/warehouse.db < sql/analytics.sql"
echo "      # tables: fact_sales, mart_monthly_sales, mart_customer,"
echo "      #         fact_security_events, mart_security_daily"
