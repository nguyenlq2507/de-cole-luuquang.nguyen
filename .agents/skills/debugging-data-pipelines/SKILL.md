---
name: debugging-data-pipelines
description: >-
  Chẩn đoán và xử lý sự cố data pipeline, sai lệch dữ liệu, trùng dữ liệu, thiếu dữ liệu,
  trễ dashboard hoặc đối soát dữ liệu với nguồn.
  Use when: pipeline lỗi, dữ liệu sai/thiếu/trùng, dashboard stale, lệch số liệu, đối soát dữ liệu, backfill, sự cố dữ liệu, debug pipeline.
  Do NOT use when: lỗi chạy riêng của công cụ dbt hoặc Airflow đã có skill chuyên biệt xử lý, hoặc viết truy vấn SQL/ETL mới từ đầu.
---

# Debugging Data Pipelines

## Quy trình xử lý sự cố (Workflow)

1. **Xác định triệu chứng (Pin the symptom):** Xác định rõ bảng, cột, tập bản ghi và khung thời gian bị ảnh hưởng (ví dụ: doanh thu ngày `2026-01-15` trên `fct_orders` giảm ~30%).
2. **Truy vết ngược dòng (Trace lineage upstream):** Đi ngược từ đầu ra sai qua các tầng/task để tìm bước đầu tiên phát sinh lỗi; ưu tiên tìm kiếm nhị phân (binary search) trên DAG thay vì đọc toàn bộ.
3. **Phân loại nguyên nhân:** Do thay đổi code, dữ liệu đầu vào xấu/đến muộn, job chạy lỗi/một phần, hoặc ghi đè/nhân bản không lũy đẳng (non-idempotent).
4. **Đối soát nguồn vs đích (Reconcile):** So sánh số dòng (`COUNT`), khóa (`key`) và tổng (`SUM`) giữa tầng nghi ngờ và tầng nguồn trong cùng khung thời gian.
5. **Sửa lỗi & Backfill lũy đẳng:** Sửa đúng tầng gốc gây lỗi và chạy lại (backfill) khung dữ liệu bị ảnh hưởng theo hướng idempotent.
6. **Chống tái diễn:** Bổ sung kiểm tra chất lượng dữ liệu (data quality check) cho đúng dạng lỗi này.

## Các mẫu thao tác nhanh (Patterns)

- **Lineage binary search:** Kiểm tra một bước ở giữa chuỗi xử lý; nếu dữ liệu đúng thì lỗi nằm ở phía sau (downstream), nếu sai thì đi ngược lên trên (upstream).
- **Reconcile source vs target:** Đối chiếu `COUNT(*)` và `SUM(amount)` giữa bảng nguồn và bảng đích theo đúng partition/ngày.
- **Timeline check:** Đối chiếu thời điểm sự cố với lịch deploy, thay đổi schema nguồn và lịch sử chạy job.

## Lưu ý & Lỗi thường gặp (Pitfalls)

- Không vá tạm ở bảng đích (mart) khi lỗi xuất phát từ tầng trước đó.
- Không sửa tay dữ liệu prod kiểu một lần không lưu vết; sửa code và chạy lại có kiểm soát.
- Luôn đối soát số liệu trước khi kết luận nguyên nhân và luôn thêm check ngăn lỗi lặp lại.