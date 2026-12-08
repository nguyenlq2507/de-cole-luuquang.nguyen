---
name: writing-idempotent-transformations
description: >-
  Viết các phép biến đổi và nạp dữ liệu lũy đẳng (idempotent) cho ra cùng một kết quả bất kể chạy lại bao nhiêu lần,
  sử dụng MERGE/upsert, ghi đè phân vùng xác định, khử trùng lặp (deduplication) và khóa ổn định.
  Use when: khử trùng lặp đơn hàng, lọc danh sách đen (blacklist), làm sạch dữ liệu bẩn, chạy lại job (retry/replay/backfill) không được làm trùng hoặc sai lệch số liệu.
  Do NOT use when: truy vấn khám phá dữ liệu một lần không lưu kết quả ra bảng/file đích.
---

# Writing Idempotent Transformations

## Why it matters

Failures are normal. Retries, backfills, and replays run the same logic again. If a job is idempotent, running it once or five times yields the same final state. If not, retries duplicate rows and backfills silently change history.

## Workflow

- [ ] Define the unit of work and its natural key
- [ ] Make writes overwrite-by-key or overwrite-by-partition (never blind append)
- [ ] Remove dependence on wall-clock time / autoincrement / random order
- [ ] Verify: running twice == running once (row counts and checksums match)

1. **Chọn khóa xác định:** Xác định khóa nghiệp vụ tự nhiên (ví dụ `order_id`) hoặc mã băm từ các cột định danh duy nhất cho từng bản ghi đầu ra.
2. **Thay `INSERT` nối đuôi bằng ghi đè theo khóa hoặc phân vùng:** Dùng `MERGE`/upsert theo khóa hoặc xóa/ghi đè phân vùng trong một transaction thay vì nối đuôi mù quáng.
3. **Loại bỏ yếu tố bất định:** Không dùng `now()`, `uuid()`, số tự tăng hoặc `ROW_NUMBER()` thiếu tiêu chí phân định khi trùng mốc thời gian; lấy timestamp từ dữ liệu/sự kiện.
4. **Kiểm chứng:** Chạy biến đổi 2 lần trên cùng tập đầu vào và kiểm tra số dòng cùng tổng giá trị khớp nhau.

## Patterns

- **Delete-insert by partition:** Xóa phân vùng đích rồi chèn lại dữ liệu vừa tính cho đúng khung thời gian đó trong cùng một transaction.
- **MERGE / upsert by key:** Khi bản ghi cập nhật tại chỗ theo khóa chính (`order_id`), cập nhật nếu đã khớp và chèn mới nếu chưa có.
- **Deduplicate deterministically (Last-Write-Wins):** Dùng `ROW_NUMBER() OVER (PARTITION BY order_id ORDER BY updated_at DESC, source_file DESC)` và lọc `rn = 1` để luôn giữ bản ghi mới nhất một cách ổn định.
- **dbt incremental:** Dùng `unique_key` với chiến lược `merge` hoặc `insert_overwrite` theo phân vùng ngày.

## Common pitfalls

- `INSERT ... SELECT` nối đuôi trực tiếp trong tác vụ có thể chạy lại gây trùng dữ liệu.
- Dựa vào `current_timestamp` / `uuid()` hoặc `ROW_NUMBER()` không có tiebreaker làm kết quả bất định.
- Tách `DELETE` và `INSERT` khỏi transaction khiến bảng đích bị rỗng nếu lỗi xảy ra giữa chừng.

## References

- [Backfill-safe checklist and anti-patterns](references/CHECKLIST.md)