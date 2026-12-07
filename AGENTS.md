# Quy chuẩn điều hướng Skill & An toàn dự án DE

## 1. Bảng định tuyến Skill bắt buộc (Routing Table)
Trước khi sinh mã hoặc phân tích cho các nhóm tác vụ sau, Agent PHẢI đọc tệp SKILL.md tương ứng và tuân thủ đầy đủ:

- Tối ưu truy vấn SQL chậm, giảm chi phí quét dữ liệu, đọc EXPLAIN / Query Plan, phân vùng (partition), clustering, index hoặc tối ưu join:
  -> Đọc: .agents/skills/optimizing-sql-queries/SKILL.md

- Lỗi chạy dbt (dbt run, dbt build, dbt test), lỗi biên dịch Jinja, lỗi ref/DAG, model incremental bị trùng/thiếu dữ liệu hoặc lệch giữa local và CI:
  -> Đọc: .agents/skills/debugging-dbt-runs/SKILL.md

- Chẩn đoán sự cố data pipeline tổng quát, sai lệch số liệu, thiếu/trùng dữ liệu, dashboard trễ (stale), đối soát nguồn – đích hoặc lập kế hoạch backfill:
  -> Đọc: .agents/skills/debugging-data-pipelines/SKILL.md

## 2. Ràng buộc bảo mật & Kiểm định:
- Tuyệt đối không ghi cứng khóa bí mật (.env, API key, token) vào mã nguồn.
- Không sử dụng `SELECT *` trong các truy vấn phân tích trên kho dữ liệu lớn.