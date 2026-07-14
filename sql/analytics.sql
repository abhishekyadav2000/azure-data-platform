-- =====================================================================
-- Analytics queries against the sales warehouse
-- (fact_sales / mart_monthly_sales / mart_customer).
-- Runs on the local SQLite warehouse and, unchanged, on Azure SQL.
-- Uses window functions & CTEs (SQLite 3.25+ / Azure SQL).
-- =====================================================================

-- ---------------------------------------------------------------------
-- 1. Monthly revenue & profit trend with margin
-- ---------------------------------------------------------------------
SELECT order_year, order_month,
       ROUND(SUM(revenue), 2)                     AS revenue,
       ROUND(SUM(profit), 2)                      AS profit,
       ROUND(100.0 * SUM(profit) / SUM(revenue), 1) AS margin_pct,
       COUNT(DISTINCT order_id)                   AS orders
FROM fact_sales
GROUP BY order_year, order_month
ORDER BY order_year, order_month;

-- ---------------------------------------------------------------------
-- 2. Month-over-month AND year-over-year growth
-- ---------------------------------------------------------------------
WITH m AS (
  SELECT order_year, order_month, SUM(revenue) AS revenue
  FROM fact_sales GROUP BY order_year, order_month
)
SELECT order_year, order_month, ROUND(revenue, 2) AS revenue,
       ROUND(100.0 * (revenue - LAG(revenue) OVER (ORDER BY order_year, order_month))
             / LAG(revenue) OVER (ORDER BY order_year, order_month), 1) AS mom_pct,
       ROUND(100.0 * (revenue - LAG(revenue, 12) OVER (ORDER BY order_year, order_month))
             / LAG(revenue, 12) OVER (ORDER BY order_year, order_month), 1) AS yoy_pct
FROM m
ORDER BY order_year, order_month;

-- ---------------------------------------------------------------------
-- 3. Pareto (80/20): products ranked with cumulative revenue share
-- ---------------------------------------------------------------------
WITH p AS (
  SELECT product, SUM(revenue) AS revenue
  FROM fact_sales GROUP BY product
)
SELECT product, ROUND(revenue, 2) AS revenue,
       ROUND(100.0 * revenue / SUM(revenue) OVER (), 2) AS share_pct,
       ROUND(100.0 * SUM(revenue) OVER (ORDER BY revenue DESC)
             / SUM(revenue) OVER (), 2) AS cumulative_pct
FROM p
ORDER BY revenue DESC;

-- ---------------------------------------------------------------------
-- 4. Profitability by category (revenue vs profit vs margin)
-- ---------------------------------------------------------------------
SELECT category,
       ROUND(SUM(revenue), 2) AS revenue,
       ROUND(SUM(profit), 2)  AS profit,
       ROUND(100.0 * SUM(profit) / SUM(revenue), 1) AS margin_pct,
       ROUND(SUM(revenue) * 1.0 / COUNT(DISTINCT order_id), 2) AS avg_order_value
FROM fact_sales
GROUP BY category
ORDER BY profit DESC;

-- ---------------------------------------------------------------------
-- 5. Customer lifetime value distribution (deciles)
-- ---------------------------------------------------------------------
WITH ranked AS (
  SELECT customer_id, monetary AS ltv,
         NTILE(10) OVER (ORDER BY monetary) AS decile
  FROM mart_customer
)
SELECT decile,
       COUNT(*)                 AS customers,
       ROUND(MIN(ltv), 2)       AS min_ltv,
       ROUND(AVG(ltv), 2)       AS avg_ltv,
       ROUND(SUM(ltv), 2)       AS total_ltv,
       ROUND(100.0 * SUM(ltv) / SUM(SUM(ltv)) OVER (), 1) AS revenue_share_pct
FROM ranked
GROUP BY decile
ORDER BY decile DESC;

-- ---------------------------------------------------------------------
-- 6. RFM segmentation (recency / frequency / monetary quintiles)
-- ---------------------------------------------------------------------
WITH scored AS (
  SELECT customer_id, recency_days, frequency, monetary,
         6 - NTILE(5) OVER (ORDER BY recency_days)          AS r,  -- recent = high
         NTILE(5) OVER (ORDER BY frequency)                 AS f,
         NTILE(5) OVER (ORDER BY monetary)                  AS m
  FROM mart_customer
),
labelled AS (
  SELECT *,
         CASE
           WHEN r >= 4 AND f >= 4 THEN 'Champions'
           WHEN f >= 4 AND r >= 2 THEN 'Loyal'
           WHEN m >= 4 AND f <= 3 THEN 'Big Spenders'
           WHEN r >= 4 AND f <= 2 THEN 'Promising'
           WHEN r <= 2 AND f >= 3 THEN 'At Risk'
           WHEN r <= 2 AND f <= 2 THEN 'Hibernating'
           ELSE 'Needs Attention'
         END AS segment
  FROM scored
)
SELECT segment,
       COUNT(*)                        AS customers,
       ROUND(AVG(recency_days), 1)     AS avg_recency,
       ROUND(AVG(frequency), 1)        AS avg_frequency,
       ROUND(SUM(monetary), 2)         AS total_revenue,
       ROUND(AVG(monetary), 2)         AS avg_ltv
FROM labelled
GROUP BY segment
ORDER BY total_revenue DESC;

-- ---------------------------------------------------------------------
-- 7. Cohort retention: % of each acquisition cohort active N months later
-- ---------------------------------------------------------------------
WITH orders AS (
  SELECT DISTINCT customer_id,
         (order_year * 12 + order_month) AS order_idx
  FROM fact_sales
),
cohorts AS (
  SELECT customer_id, MIN(order_idx) AS cohort_idx FROM orders GROUP BY customer_id
),
activity AS (
  SELECT c.cohort_idx,
         o.order_idx - c.cohort_idx AS period,
         o.customer_id
  FROM orders o JOIN cohorts c USING (customer_id)
),
sizes AS (
  SELECT cohort_idx, COUNT(DISTINCT customer_id) AS cohort_size
  FROM activity WHERE period = 0 GROUP BY cohort_idx
)
SELECT printf('%d-%02d', a.cohort_idx / 12, a.cohort_idx % 12) AS cohort,
       a.period AS months_since,
       COUNT(DISTINCT a.customer_id) AS active,
       ROUND(100.0 * COUNT(DISTINCT a.customer_id) / s.cohort_size, 1) AS retention_pct
FROM activity a JOIN sizes s USING (cohort_idx)
WHERE a.period <= 12
GROUP BY a.cohort_idx, a.period
ORDER BY a.cohort_idx, a.period;

-- ---------------------------------------------------------------------
-- 8. Region x channel revenue cross-tab
-- ---------------------------------------------------------------------
SELECT region, channel, ROUND(SUM(revenue), 2) AS revenue
FROM fact_sales
GROUP BY region, channel
ORDER BY region, revenue DESC;

-- ---------------------------------------------------------------------
-- 9. Day-of-week performance
-- ---------------------------------------------------------------------
SELECT order_dow, ROUND(SUM(revenue), 2) AS revenue, COUNT(*) AS line_items
FROM fact_sales
GROUP BY order_dow
ORDER BY revenue DESC;
