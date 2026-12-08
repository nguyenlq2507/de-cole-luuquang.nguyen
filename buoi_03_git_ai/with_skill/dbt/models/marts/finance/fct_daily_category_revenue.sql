{{
    config(
        materialized='incremental',
        unique_key='daily_category_key',
        incremental_strategy='merge',
        partition_by={
            'field': 'order_date',
            'data_type': 'date',
            'granularity': 'day'
        },
        cluster_by=['category']
    )
}}

-- Mart model phục vụ báo cáo quản trị:
-- Tổng hợp doanh thu thuần theo ngày (UTC+7) và danh mục sản phẩm.
-- Incremental sử dụng lookback window theo ngày để tính lại trọn vẹn từng ngày bị ảnh hưởng.
WITH paid_orders AS (
    SELECT
        order_id,
        customer_id,
        product_id,
        order_date,
        quantity,
        gross_amount_vnd,
        discount_amount_vnd,
        net_amount_vnd
    FROM {{ ref('int_orders__deduplicated_paid') }}
    {% if is_incremental() %}
    WHERE order_date >= COALESCE(
        (
            SELECT
                CAST(MAX(order_date) AS DATE)
                - INTERVAL '{{ var("revenue_lookback_days", 3) }} days'
            FROM {{ this }}
        ),
        DATE '1900-01-01'
    )
    {% endif %}
),

products AS (
    SELECT
        product_id,
        category
    FROM {{ ref('stg_raw_data__products') }}
)

SELECT
    CONCAT(CAST(o.order_date AS VARCHAR), '|', p.category) AS daily_category_key,
    o.order_date,
    p.category,
    COUNT(DISTINCT o.order_id) AS total_paid_orders,
    COUNT(DISTINCT o.customer_id) AS unique_customers,
    SUM(o.quantity) AS total_units_sold,
    SUM(o.gross_amount_vnd) AS gross_revenue_vnd,
    SUM(o.discount_amount_vnd) AS total_discount_vnd,
    SUM(o.net_amount_vnd) AS net_revenue_vnd,
    CAST(
        ROUND(
            SUM(o.net_amount_vnd) * 1.0 / NULLIF(COUNT(DISTINCT o.order_id), 0),
            0
        ) AS BIGINT
    ) AS avg_order_value_vnd,
    CAST(
        ROUND(
            SUM(o.discount_amount_vnd) * 100.0 / NULLIF(SUM(o.gross_amount_vnd), 0),
            2
        ) AS DECIMAL(6, 2)
    ) AS discount_rate_pct
FROM paid_orders AS o
INNER JOIN products AS p
    ON o.product_id = p.product_id
GROUP BY
    o.order_date,
    p.category
