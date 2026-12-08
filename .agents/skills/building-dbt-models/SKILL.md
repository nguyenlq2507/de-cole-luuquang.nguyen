---
name: building-dbt-models
description: >-
  Xây dựng và tái cấu trúc mô hình SQL/dbt chuẩn kiến trúc phân tầng (staging, intermediate, marts),
  sử dụng ref()/source(), chọn materialization phù hợp và thiết kế incremental model tối ưu.
  Use when: tạo hoặc sửa model dbt/SQL tổng hợp doanh thu, phân tầng stg_ -> fct_, cấu hình incremental, partition_by, báo cáo quản trị.
  Do NOT use when: chỉ viết unit test dbt chuyên sâu (dùng testing-dbt-projects) hoặc sửa lỗi job dbt đang hỏng (dùng debugging-dbt-runs).
---

# Building dbt Models

## Workflow

- [ ] Place the model in the right layer (staging/intermediate/marts)
- [ ] Reference upstream only via ref()/source() — never hard-coded names
- [ ] Choose materialization by size and refresh needs
- [ ] For incremental, set unique_key + is_incremental() filter
- [ ] Add a schema.yml entry with tests

1. **Phân tầng kiến trúc:** `staging/` (`stg_`) làm sạch nhẹ, đổi tên cột, ép kiểu từ nguồn (materialized dạng `view`); `intermediate/` (`int_`) xử lý logic trung gian tái sử dụng; `marts/` (`fct_`, `dim_`) phục vụ báo cáo/BI (materialized dạng `table` hoặc `incremental`).
2. **Tham chiếu chuẩn:** Luôn dùng `{{ ref(...) }}` và `{{ source(...) }}` để dbt dựng DAG và quản lý môi trường; không ghi cứng tên bảng vật lý hay lạm dụng `SELECT *`.
3. **Chọn materialization:** Dùng `view` cho model nhỏ/nhẹ, `table` cho bảng mart cần đọc nhanh, `incremental` cho bảng lớn tăng trưởng liên tục, `ephemeral` cho CTE nội tuyến.
4. **Thiết kế incremental:** Khai báo `unique_key`, `partition_by` theo ngày và điều kiện `is_incremental()` có khoảng lookback cho dữ liệu đến muộn.

## Patterns

- **Staging model:** Tách một model mỏng, nhất quán cho từng bảng nguồn (`stg_orders.sql`), chuẩn hóa kiểu dữ liệu và đơn vị tiền tệ trước khi đưa xuống tầng dưới.
- **Incremental model:** Khai báo `materialized='incremental'`, `unique_key='order_id'`, chiến lược `merge` (hoặc `insert_overwrite` trên warehouse có partition) và lọc bản ghi mới kèm lookback window.

## Common pitfalls

- Ghi cứng tên bảng thay vì dùng `ref()` / `source()` làm đứt lineage và lệch môi trường.
- Cấu hình `incremental` nhưng thiếu `unique_key` hoặc thiếu lookback gây trùng hoặc thiếu dữ liệu muộn.
- Đưa join/tổng hợp phức tạp vào tầng `staging/` hoặc dồn toàn bộ vào một model quá lớn.

## References

- [dbt project structure conventions](references/STRUCTURE.md)