---
name: building-ingestion-pipelines
description: >-
  Xây dựng pipeline nạp dữ liệu (Extract-Load) theo lô (batch) và tăng dần (incremental),
  Change Data Capture (CDC), high-water mark, phân trang API, giới hạn tốc độ (rate limit) và lựa chọn công cụ EL hay tự viết mã.
  Use when: nạp dữ liệu từ database, API, file (CSV, JSONL, TXT), SaaS vào warehouse/lake, thiết kế incremental extraction, watermark, CDC, đọc dữ liệu thô raw_data.
  Do NOT use when: biến đổi dữ liệu đã nằm sẵn trong warehouse (dùng các skill dbt/Spark chuyên biệt).
---

# Building Ingestion Pipelines

## Workflow

- [ ] Decide extraction mode: full snapshot vs incremental vs CDC
- [ ] Pick a reliable high-water mark (updated_at, LSN/binlog, sequence)
- [ ] Land raw immutably (append), then transform downstream
- [ ] Make the load idempotent (upsert/partition overwrite by key)
- [ ] Handle pagination, rate limits, retries, and late data

1. **Chọn chế độ trích xuất:** Nạp toàn bộ (full snapshot cho bảng chiều/bảng nhỏ), nạp tăng dần theo mốc đánh dấu (incremental cho bảng sự kiện lớn), hoặc CDC (hệ thống OLTP tần suất cao cần bắt cả bản ghi bị xóa `DELETE`).
2. **Chọn mốc đánh dấu (high-water mark) tin cậy:** Chỉ dùng `updated_at` nếu nguồn luôn cập nhật cột này; nếu không, dùng vị trí log của DB (LSN/binlog/SCN) hoặc chuỗi tăng đơn điệu. Lưu lại mốc cuối để chạy tiếp khi lỗi.
3. **Lưu trữ thô bất biến:** Đổ dữ liệu thô nguyên bản (tầng bronze) kèm metadata thời điểm nạp; tách riêng bước biến đổi về sau để có thể chạy lại mà không cần kéo lại từ nguồn.
4. **Đảm bảo nạp lũy đẳng:** Dùng `MERGE`/upsert theo khóa tự nhiên hoặc ghi đè phân vùng (partition overwrite) để việc chạy lại hay khoảng chồng lấn không tạo bản ghi trùng.
5. **Xử lý bền bỉ với biên lỗi:** Xử lý phân trang API, giới hạn tốc độ (rate limit), thử lại (retry) và dữ liệu đến muộn.

## Patterns

- **Incremental extract with overlap for late data:** Kéo lùi một khoảng nhỏ trước `last_watermark` để bắt dữ liệu cập nhật muộn, sau đó upsert theo khóa để không sinh trùng lặp (`WHERE updated_at >= :last_watermark - INTERVAL '3 days'`).
- **CDC:** Đọc log cơ sở dữ liệu (Debezium/native) để bắt đủ `INSERT`, `UPDATE`, `DELETE` và áp dụng qua `MERGE` theo thứ tự commit.
- **API pagination + rate limits:** Theo dõi cursor/next-page token; dùng exponential backoff + jitter khi gặp mã lỗi `429`/`5xx` và lưu checkpoint giữa chừng.
- **Managed vs custom:** Dùng Fivetran/Airbyte cho các nguồn phổ biến; chỉ tự viết mã khi nguồn đặc thù hoặc cần kiểm soát chặt chi phí/cách xử lý.

## Common pitfalls

- Dùng `updated_at` làm watermark khi nguồn không cập nhật nhất quán làm sót dữ liệu âm thầm.
- Không có khoảng chồng lấn (overlap window) khiến dữ liệu đến muộn bị bỏ sót giữa các lần chạy.
- Kỳ vọng watermark thông thường bắt được bản ghi đã bị xóa (`DELETE`) ở nguồn.
- Biến đổi dữ liệu ngay trong lúc trích xuất làm mất khả năng chạy lại từ dữ liệu gốc.
- Nạp không lũy đẳng khiến retry hoặc overlap làm nhân bản dòng.