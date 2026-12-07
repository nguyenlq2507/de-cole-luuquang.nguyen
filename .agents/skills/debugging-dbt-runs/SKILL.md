---
name: debugging-dbt-runs
description: >-
  Chẩn đoán và sửa lỗi khi chạy dbt (dbt run, dbt build, dbt test), lỗi biên dịch Jinja,
  lỗi ref/DAG phụ thuộc, lỗi model incremental trùng/thiếu dữ liệu hoặc lệch giữa local và CI.
  Use when: lỗi dbt run, lỗi dbt build, lỗi Jinja, lỗi ref, model incremental lỗi/trùng/thiếu dòng, full-refresh, lỗi dbt trên CI, debug dbt.
  Do NOT use when: tạo mới model/test chuẩn từ đầu hoặc sự cố sai lệch dữ liệu tổng quát ngoài phạm vi chạy job dbt.
---

# Debugging dbt Runs

## Quy trình xử lý lỗi (Workflow)

1. **Đọc SQL đã biên dịch:** Kiểm tra file SQL sinh ra trong `target/compiled/...` để thấy câu truy vấn thực tế sau khi render Jinja.
2. **Phân loại lỗi:** Xác định lỗi thuộc nhóm biên dịch/Jinja, phụ thuộc/DAG, incremental, hay môi trường/state.
3. **Cô lập & tái hiện:** Chạy lệnh nhỏ nhất có thể với `dbt run --select <model>` (hoặc `+model` / `model+` khi cần truy vết ngược/xuôi).
4. **Chạy lại xác nhận:** Sau khi sửa, chạy lại đúng node đó để xác minh đã hết lỗi.

## Các mẫu xử lý thường gặp (Patterns)

**Biên dịch / Jinja**
- Chạy `dbt compile --select <model>` và mở `target/compiled/...` để xem SQL đã render.
- Lỗi biến hoặc macro chưa định nghĩa: kiểm tra tên `{{ }}`, `vars:` và chạy `dbt deps` nếu thiếu package.
- Lỗi `Model depends on a node that was not found`: kiểm tra chính tả tên `ref()` hoặc phạm vi `--select`.

**Phụ thuộc / DAG**
- Phụ thuộc vòng tròn (circular dependency): hai model `ref()` lẫn nhau; tách ra model trung gian để phá vòng lặp.
- Dùng `dbt ls --select +<model>` để xem đồ thị upstream và tìm node bị thiếu.

**Incremental**
- Trùng dòng sau khi chạy lại: kiểm tra `unique_key` hoặc cấu hình `append` thay vì `merge`.
- Thiếu dữ liệu mới/gần đây: bộ lọc `is_incremental()` quá chặt (thiếu lookback) hoặc so sánh sai cột.
- Đổi schema làm lỗi run: cấu hình `on_schema_change` hoặc chạy `dbt run --select <model> --full-refresh` một lần để rebuild.
- Rebuild lại từ đầu: `dbt run --full-refresh --select <model>`.

**Môi trường / State**
- Chạy local được nhưng lỗi ở CI: khác `--target`, thiếu `dbt deps`, hoặc `manifest.json` cũ khi dùng `state:modified`.
- Với Slim CI: `dbt build --select state:modified+ --defer --state <prod-manifest>`.

## Lưu ý & Lỗi thường gặp (Pitfalls)

- Không sửa mò Jinja khi chưa mở SQL đã biên dịch trong `target/compiled/...`.
- Không chạy `--full-refresh` trên production theo phản xạ với bảng lớn khi chưa cần thiết.
- Luôn nhớ `dbt deps` trong môi trường CI để tránh lỗi thiếu macro/package.
- Không phụ thuộc vào thứ tự chạy ngẫu nhiên; luôn khai báo quan hệ qua `ref()`.
- Bổ sung kiểm thử đối soát định kỳ để phát hiện sớm sai lệch của incremental model.