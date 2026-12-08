{{
    config(
        materialized='ephemeral'
    )
}}

-- Intermediate model:
-- 1. Lọc trước bản ghi thiếu khóa/timestamp hoặc vượt ngưỡng cutoff xác định.
-- 2. Khử trùng lặp webhook theo order_id (Last-Write-Wins) TRƯỚC KHI lọc status = 'PAID'
--    để xử lý đúng các ca chuyển trạng thái (vd: PAID -> CANCELLED, PENDING -> PAID).
-- 3. Áp dụng kiểm định hợp lệ và tính doanh thu gộp, chiết khấu, doanh thu thuần (VND).
WITH staged_orders AS (
    SELECT
        order_id,
        customer_id,
        product_id,
        quantity,
        unit_price_vnd,
        discount_pct,
        order_timestamp_utc7,
        order_date,
        order_status,
        sales_channel,
        coupon_code
    FROM {{ ref('stg_raw_data__orders') }}
    WHERE order_id IS NOT NULL
      AND order_timestamp_utc7 IS NOT NULL
      AND order_timestamp_utc7 <= CAST('{{ var("max_order_timestamp_utc7", "2026-12-31 23:59:59") }}' AS TIMESTAMP)
),

deduplicated_orders AS (
    SELECT
        order_id,
        customer_id,
        product_id,
        quantity,
        unit_price_vnd,
        discount_pct,
        order_timestamp_utc7,
        order_date,
        order_status,
        sales_channel,
        coupon_code,
        ROW_NUMBER() OVER (
            PARTITION BY order_id
            ORDER BY
                order_timestamp_utc7 DESC,
                -- Tiebreaker xác định theo tiến trình vòng đời đơn khi trùng mốc thời gian
                CASE order_status
                    WHEN 'REFUNDED' THEN 4
                    WHEN 'CANCELLED' THEN 3
                    WHEN 'PAID' THEN 2
                    WHEN 'PENDING' THEN 1
                    ELSE 0
                END DESC,
                product_id DESC,
                quantity DESC,
                unit_price_vnd DESC,
                discount_pct DESC
        ) AS rn
    FROM staged_orders
),

valid_paid_orders AS (
    SELECT
        order_id,
        customer_id,
        product_id,
        order_timestamp_utc7,
        order_date,
        order_status,
        sales_channel,
        coupon_code,
        quantity,
        unit_price_vnd,
        discount_pct,
        CAST(ROUND(quantity * unit_price_vnd, 0) AS BIGINT) AS gross_amount_vnd,
        CAST(ROUND(quantity * unit_price_vnd * (1 - discount_pct), 0) AS BIGINT) AS net_amount_vnd
    FROM deduplicated_orders
    WHERE rn = 1
      AND order_status = 'PAID'
      AND customer_id IS NOT NULL
      AND product_id IS NOT NULL
      AND quantity IS NOT NULL AND quantity > 0
      AND unit_price_vnd IS NOT NULL AND unit_price_vnd >= 0
      AND discount_pct IS NOT NULL AND discount_pct BETWEEN 0.0 AND 1.0
)

SELECT
    order_id,
    customer_id,
    product_id,
    order_timestamp_utc7,
    order_date,
    order_status,
    sales_channel,
    coupon_code,
    quantity,
    unit_price_vnd,
    discount_pct,
    gross_amount_vnd,
    (gross_amount_vnd - net_amount_vnd) AS discount_amount_vnd,
    net_amount_vnd
FROM valid_paid_orders
