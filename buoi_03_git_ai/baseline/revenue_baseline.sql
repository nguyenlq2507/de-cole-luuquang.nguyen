{{
    config(
        materialized='table'
    )
}}

WITH raw_orders AS (
    SELECT
        TRIM(CAST(order_id AS VARCHAR)) AS order_id,
        TRIM(CAST(customer_id AS VARCHAR)) AS customer_id,
        TRIM(CAST(product_id AS VARCHAR)) AS product_id,
        TRY_CAST(TRIM(CAST(quantity AS VARCHAR)) AS INTEGER) AS quantity,
        -- Làm sạch chuỗi giá tiền (vd: "199,000" -> 199000) trước khi ép DECIMAL để tránh sai số float
        TRY_CAST(
            NULLIF(REGEXP_REPLACE(TRIM(CAST(unit_price AS VARCHAR)), '[^0-9.-]', '', 'g'), '')
            AS DECIMAL(18, 2)
        ) AS unit_price,
        TRY_CAST(TRIM(CAST(discount_pct AS VARCHAR)) AS DECIMAL(6, 4)) AS discount_pct,
        -- Loại bỏ timestamp không hợp lệ (vd: 2026-02-30) và chuẩn hóa về múi giờ UTC+7
        CASE
            WHEN CAST(order_timestamp AS VARCHAR) LIKE '%Z'
              OR REGEXP_MATCHES(CAST(order_timestamp AS VARCHAR), '[+-]\d{2}:\d{2}$')
            THEN TRY_CAST(order_timestamp AS TIMESTAMPTZ) AT TIME ZONE 'Asia/Ho_Chi_Minh'
            ELSE TRY_CAST(TRIM(CAST(order_timestamp AS VARCHAR)) AS TIMESTAMP)
        END AS order_timestamp_utc7,
        UPPER(TRIM(CAST(status AS VARCHAR))) AS status
    FROM {{ source('raw_data', 'orders_raw') }}
),

deduplicated_orders AS (
    -- Khử trùng lặp webhook theo Last-Write-Wins trước khi lọc status = 'PAID'
    SELECT
        *,
        ROW_NUMBER() OVER (
            PARTITION BY order_id
            ORDER BY order_timestamp_utc7 DESC
        ) AS rn
    FROM raw_orders
    WHERE order_id IS NOT NULL
      AND order_id <> ''
      AND order_timestamp_utc7 IS NOT NULL
      AND order_timestamp_utc7 <= TIMESTAMP '2026-12-31 23:59:59'
),

valid_paid_orders AS (
    SELECT
        order_id,
        customer_id,
        product_id,
        CAST(order_timestamp_utc7 AS DATE) AS order_date,
        quantity,
        unit_price,
        discount_pct,
        CAST(ROUND(quantity * unit_price, 0) AS BIGINT) AS gross_amount_vnd,
        CAST(ROUND(quantity * unit_price * (1 - discount_pct), 0) AS BIGINT) AS net_amount_vnd
    FROM deduplicated_orders
    WHERE rn = 1
      AND status = 'PAID'
      AND customer_id IS NOT NULL AND customer_id <> ''
      AND quantity > 0
      AND unit_price >= 0
      AND discount_pct BETWEEN 0.0 AND 1.0
      -- Nếu pipeline nạp thêm customers & blacklist_customers, bổ sung lọc tại đây:
      -- AND EXISTS (SELECT 1 FROM {{ source('raw_data', 'customers') }} c WHERE c.customer_id = deduplicated_orders.customer_id)
      -- AND NOT EXISTS (SELECT 1 FROM {{ source('raw_data', 'blacklist_customers') }} b WHERE b.customer_id = deduplicated_orders.customer_id)
),

cleaned_products AS (
    -- Chuẩn hóa khoảng trắng và chữ hoa/thường cho category (vd: "sports" -> "Sports")
    SELECT
        TRIM(CAST(product_id AS VARCHAR)) AS product_id,
        -- Với PostgreSQL có thể dùng INITCAP(REGEXP_REPLACE(TRIM(category), '\s+', ' ', 'g'))
        CONCAT(
            UPPER(SUBSTRING(REGEXP_REPLACE(TRIM(category), '\s+', ' ', 'g'), 1, 1)),
            LOWER(SUBSTRING(REGEXP_REPLACE(TRIM(category), '\s+', ' ', 'g'), 2))
        ) AS category_normalized,
        TRY_CAST(cost_price_vnd AS BIGINT) AS cost_price_vnd
    FROM {{ source('raw_data', 'products') }}
    WHERE product_id IS NOT NULL
      AND product_id <> ''
)

SELECT
    o.order_date,
    p.category_normalized AS category,
    COUNT(DISTINCT o.order_id) AS total_paid_orders,
    SUM(o.quantity) AS total_units_sold,
    SUM(o.gross_amount_vnd) AS gross_revenue_vnd,
    SUM(o.gross_amount_vnd - o.net_amount_vnd) AS total_discount_vnd,
    SUM(o.net_amount_vnd) AS net_revenue_vnd,
    SUM(o.quantity * COALESCE(p.cost_price_vnd, 0)) AS estimated_cogs_vnd,
    SUM(o.net_amount_vnd) - SUM(o.quantity * COALESCE(p.cost_price_vnd, 0)) AS gross_profit_vnd
FROM valid_paid_orders AS o
INNER JOIN cleaned_products AS p
    ON o.product_id = p.product_id
GROUP BY
    o.order_date,
    p.category_normalized
ORDER BY
    o.order_date ASC,
    net_revenue_vnd DESC