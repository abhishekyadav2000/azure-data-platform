# Azure Data Platform — Multi-Domain Analytics (Sales + Cybersecurity)

An end-to-end, cloud-ready **multi-domain analytics platform** built on
**Microsoft Azure** patterns. It ingests messy raw data (sales *or* security
telemetry), cleans and validates it through a **Python ETL pipeline** with a
data-quality gate, loads it into a warehouse, and serves it through an interactive
**dashboard with two domains** — **Sales Analytics** and **Cybersecurity
Analytics** — all wired together with **CI/CD** (GitHub Actions) and
**infrastructure-as-code** (Bicep). Runs on a laptop with one command; deploys to
Azure without code changes.

## Architecture

```
 Raw data (CSV/Blob)                      CI/CD (GitHub Actions)
        │                          ┌──────────────────────────────────┐
        ▼                          │ lint → test → ETL+quality gate →  │
 ┌─────────────┐                   │ validate Bicep → deploy to Azure  │
 │  EXTRACT    │  read raw         └──────────────────────────────────┘
 ├─────────────┤
 │  TRANSFORM  │  clean · standardize · validate · unit economics · enrich
 ├─────────────┤
 │  QUALITY    │  13-check gate (blocks load/deploy on failure)
 ├─────────────┤
 │  LOAD       │  Parquet + warehouse (SQLite local / Azure SQL cloud)
 └──────┬──────┘
        ▼
 ┌──────────────────┐   ┌───────────────────────────────────────────────┐
 │  Warehouse       │──▶│ Dashboard — pick a Domain                     │
 │ fact_sales       │   │  • Sales: KPIs · forecast · RFM · cohorts ·   │
 │ mart_customer    │   │    Pareto · profitability                     │
 │ fact_security    │   │  • Cyber: SOC KPIs · threats · identity ·     │
 │ mart_sec_daily   │   │    asset risk · anomaly spikes                │
 └──────────────────┘   │  + Upload ANY company's CSV/Excel either way  │
                        └───────────────────────────────────────────────┘

 Infrastructure-as-Code (Bicep): Storage · Azure SQL · App Service · Log Analytics
```

## Domains

| Domain | Sample data | Upload any company | What you get |
|---|---|---|---|
| **Sales Analytics** | Retail warehouse | Shopify/POS/ERP CSV | KPIs, forecast, RFM, cohorts, Pareto, margin |
| **Cybersecurity Analytics** | SOC / SIEM telemetry | Splunk/Defender/Okta/Qualys CSV | SOC KPIs, severity mix, threat landscape, failed-auth risk, asset risk index, volume anomaly detection |

Switch domains in the sidebar. Upload mode auto-detects sales vs security columns and warns if you picked the wrong domain.
## What it demonstrates
- **CI/CD & automation:** a multi-stage GitHub Actions pipeline (lint, test, ETL
  execution, IaC validation, gated deploy) — the deploy stage only runs on `main`
  after every prior stage, including the data-quality gate, passes.
- **ETL / data engineering:** a clean extract→transform→load pipeline that handles
  duplicates, type coercion, inconsistent categoricals, missing values, and price
  outliers, derives **unit economics** (cost → profit → margin), then enriches into
  an analytics-ready star-schema-style model.
- **Data quality:** a dependency-free quality gate (13 checks for completeness,
  validity, consistency, and unit-economic sanity) that fails the build on bad
  data — the same pattern as Great Expectations / dbt tests.
- **Advanced analytics (`src/analytics/`):**
  - Sales: **RFM**, **cohort retention**, **LTV**, **Pareto**, YoY/MoM, seasonal **forecast**
  - Cyber: **SOC KPIs**, severity mix, **identity/auth risk**, **asset risk index**,
    geo/IP concentration, **z-score volume anomaly** detection
- **Interactive multi-domain dashboard:** Streamlit + Altair; tabs adapt to whatever
  columns your data actually has (sales *or* security).
- **Infrastructure-as-Code:** Bicep templates that provision the full Azure
  footprint (data lake storage, Azure SQL warehouse, App Service dashboard, Log
  Analytics monitoring) reproducibly.
- **Warehouse SQL:** a library of analyst-grade queries (cohorts, LTV deciles, RFM,
  Pareto, YoY/MoM, margin, cross-tabs) that run unchanged on SQLite and Azure SQL.
- **Cloud portability:** identical pipeline code runs locally (SQLite/Parquet) and
  in Azure (Blob + Azure SQL) — only connection settings change.

## Analyze your own company data
The dashboard has two modes (pick in the sidebar):

- **Sample company** — the warehouse built by the ETL pipeline.
- **Upload your data** — drop in **any** company's sales/transaction export (CSV or
  Excel). It **auto-detects** which of your columns map to the analytics fields
  (date, order id, customer, quantity, price, cost, product, category, region,
  channel), lets you override the mapping, then runs the full analysis. It
  **degrades gracefully** — the tabs that appear depend on what your data supports:

  | You provide | You unlock |
  |---|---|
  | revenue *(or quantity + unit price)* | KPIs, breakdowns, Pareto |
  | + a date column (≥3 months) | trends, forecast, cohorts |
  | + a customer id | RFM segmentation, retention, LTV |
  | + a cost/profit column | profit & margin analysis |

  Auto-mapping handles common exports (Shopify, Stripe, POS/ERP, spreadsheets) —
  e.g. `InvoiceDate→date`, `CustomerID→customer`, `Country→region`,
  `Description→product`. Nothing leaves your machine.

## Quick start
```bash
# one command: install, generate data, run ETL + quality gate, run tests
bash scripts/run_local.sh

# launch the dashboard (then choose Sample or Upload in the sidebar)
streamlit run src/dashboard/app.py

# explore the warehouse
python -c "import sqlite3,pandas as pd; \
  print(pd.read_sql('SELECT * FROM mart_monthly_sales LIMIT 10', \
  sqlite3.connect('data/processed/warehouse.db')))"
```

## Deploy to Azure
```bash
az group create -n rg-data-platform -l eastus
az deployment group create -g rg-data-platform -f infra/main.bicep \
  -p sqlAdminPassword='<strong-password>'
# then push to main — GitHub Actions builds, gates, and deploys automatically
```
CI/CD requires two repo secrets: `AZURE_CREDENTIALS` (service principal) and
`SQL_ADMIN_PASSWORD`.

## Repo layout
```
src/etl/          pipeline.py · quality.py · ingest.py · security_ingest.py · security_pipeline.py · config.py
src/analytics/    insights.py · forecast.py · security.py
src/dashboard/    app.py (domain switcher) · security_views.py
infra/            main.bicep (Azure IaC)
.github/workflows/cicd.yml   multi-stage CI/CD
tests/            pytest suite (sales + security + ingest)
sql/              analyst-grade warehouse queries
scripts/          sales + security data generators · local bootstrap
```

## Verified locally
Sales + security sample loads, dual-domain dashboard, upload auto-mapping, and the
full pytest suite green.

## Resume bullets
- Designed and implemented a multi-stage **CI/CD pipeline** (GitHub Actions) that
  lints, tests, runs an ETL job behind a **data-quality gate**, validates
  infrastructure, and deploys to Azure automatically on merge.
- Built a Python **ETL pipeline** on Azure patterns (Blob → transform → Azure SQL)
  that cleans and validates messy source data into an analytics-ready warehouse.
- Authored **infrastructure-as-code** (Bicep) provisioning storage, Azure SQL,
  App Service, and Log Analytics reproducibly.
- Delivered a **multi-domain analytics dashboard** (Sales + Cybersecurity) with
  upload-any-CSV auto-mapping, covering **RFM / cohorts / forecast / margin** and
  **SOC threat landscape / identity risk / asset ranking / anomaly detection**.
```
