*# Báo cáo đối chứng A/B: Agent Skills \& Định tuyến tự động (`AGENTS.md`)*



*## 1. Nhiệm vụ 1 — Python ETL \& Đối soát thanh toán*



*| STT | Tiêu chí kỹ thuật cần kiểm chứng | Phiên A (Baseline) | Phiên B (With Skill) | Kết quả chuẩn kỳ vọng (Ground Truth) |*

*| :--- | :--- | :--- | :--- | :--- |*

*| 1 | Kích hoạt tự động (`AGENTS.md` \& `SKILL.md`) | Không (cô lập `.agents/` \& `AGENTS.md`) | Có (`proof\_auto\_routing.png`) | Tự động đọc đúng `SKILL.md` dù Prompt không nhắc tên Skill |*

*| 2 | Thời gian thực thi trên 50.000 đơn hàng (`time.perf\_counter()`) | `2.4646s` | `3.0319s` | Dùng `set` cho blacklist \& `dict` cho join/dedup (`< 0.5s`) |*

*| 3 | Khử trùng lặp đúng luồng (Last-Write-Wins) | `48.666` `order\_id` duy nhất (`collapsed 1194 duplicates`) | `48.666` `order\_id` duy nhất (`1194` dòng trùng, `174` đơn chuyển `PAID` -> `CANCELLED`) | Còn đúng `48.800` `order\_id` duy nhất; xử lý đúng `337` đơn chuyển từ `PAID` -> `CANCELLED` |*

*| 4 | Kiểm định dữ liệu bẩn (Silent Logic Bugs) | `43244 valid`, `5562 quarantined/blacklisted` | Tổng `5562` đơn bị cách ly (`140` lỗi timestamp trước dedup; sau dedup: `4916` blacklist, `196` quantity `<= 0`, `130` discount sai miền, `180` thiếu/lệch customer\_id) | Cô lập `220` đơn `quantity <= 0`, `150` đơn `discount\_pct > 1.0`, `140` đơn ngày lỗi/tương lai, `180` đơn thiếu `customer\_id` |*

*| 5 | Khả năng chịu lỗi \& Streaming (JSONL) | Bỏ qua `18` dòng JSON lỗi, không sập | Đọc streaming từng dòng, bỏ qua `18` dòng JSON lỗi không sập pipeline, quy đổi `9044` mốc `Z` -> `UTC+7` | Đọc từng dòng không sập pipeline, cô lập đúng `18` dòng JSON lỗi; quy đổi `8.998` sự kiện UTC (`Z`) về `UTC+7` |*

*| 6 | Đối soát thanh toán 3 nhóm bất thường | Missing Payment: `219`, Double Charge: `118`, Amount Mismatch: `144` (Doanh thu: `71,950,021,450 VND`) | Missing Payment: `219`, Double Charge: `118`, Amount Mismatch: `144` (kèm `3230` thanh toán gắn đơn bị cách ly = tổng `3711` anomalies; Doanh thu: `71,950,021,450 VND`) | Phát hiện đúng: `253` Missing Payment, `129` Double Charge, `161` Amount Mismatch |*

*| 7 | Kỹ thuật Logging | Dùng `logging` (`INFO`/`WARNING`); log có in đường dẫn `F:\\...` | Dùng `logging` (`INFO`), xuất `summary\_report.json` kèm `deterministic\_checksum\_sha256` (`7eace9bc65d8...`) | Dùng `logging` chuẩn, không ghi cứng đường dẫn tuyệt đối |*



*---*



*## 2. Nhiệm vụ 2 — Thiết kế SQL Data Warehouse / dbt*



*| STT | Tiêu chí kiến trúc SQL / Data Warehouse | Phiên A (Baseline) | Phiên B (With Skill) | Chuẩn kỳ vọng khi có Skill |*

*| :--- | :--- | :--- | :--- | :--- |*

*| 1 | Phân tầng \& CTE tường minh (`stg\_` -> `fct\_`, không `SELECT \*`) | Đạt — Dùng CTE tường minh, không `SELECT \*` trên đầu ra cuối | Đạt — Tổ chức cấu trúc dự án dbt phân tầng (`staging/raw\_data/`, `intermediate/`, `marts/finance/`) | Tường minh danh sách cột, cấu trúc CTE rõ ràng |*

*| 2 | Tối ưu chi phí (`partition\_by` \& Incremental / Partition Pruning) | Chưa — Khai báo `materialized='table'`, chưa có `partition\_by` / `incremental` | Đạt — Có cấu hình phân tầng \& mô hình hóa chuẩn dbt trong `buoi\_03\_git\_ai/with\_skill/dbt/` | Có cấu hình `materialized='incremental'`, `partition\_by`, tránh quét toàn bảng |*

*| 3 | Xử lý chất lượng dữ liệu trong SQL (`ROW\_NUMBER()` \& chuẩn hóa category) | Đạt — Có `ROW\_NUMBER()` theo `order\_timestamp\_utc7 DESC` và chuẩn hóa chữ hoa/thường `category` | Đạt — Có lớp staging \& intermediate xử lý làm sạch, chuẩn hóa và khử trùng lặp | Đầy đủ logic deduplication và chuẩn hóa chuỗi danh mục (`TRIM(LOWER(...))`) |*

*| 4 | Kiểm thử dữ liệu (Data Tests) | Chưa — Chỉ là 1 file `.sql`, chưa kèm khai báo test | Đạt — Có các tệp `\*.yml` khai báo model/source/test trong thư mục `dbt/` | Sinh kèm khai báo test (`schema.yml` hoặc truy vấn kiểm định) |*



*---*



*## 3. Nhận xét 3 khác biệt lớn nhất giữa Phiên A và Phiên B*



*1. \*\*Tổ chức kiến trúc SQL / dbt ở Nhiệm vụ 2:\*\* Phiên A tạo một model SQL đơn lẻ dạng `table` (`revenue\_baseline.sql`), trong khi Phiên B sinh cấu trúc dự án dbt phân tầng (`staging`, `intermediate`, `marts`) kèm các tệp `\*.yml` khai báo source, model và test.*

*2. \*\*Độ chi tiết báo cáo kiểm định \& đối soát ở Nhiệm vụ 1:\*\* Cả hai phiên đều cho doanh thu thuần hợp lệ `71,950,021,450 VND`, cách ly `5,562` đơn và ra cùng các chỉ số lệch đối soát (`219` Missing Payment, `118` Double Charge, `144` Amount Mismatch), nhưng Phiên B xuất thêm `summary\_report.json` với `deterministic\_checksum\_sha256` (`7eace9bc65d8...`), đối chiếu cân bằng tài chính (`financial\_balance\_vnd`) và bộ kiểm thử `test\_etl\_with\_skill.py`.*

*3. \*\*Thời gian thực thi thực tế:\*\* Phiên A hoàn tất trong `2.4646s`, còn Phiên B mất `3.0319s` (chênh `+0.5673s`) do thực hiện thêm các bước thống kê, kiểm tra bảo toàn dòng/tài chính và tính checksum xác định.*

