---
name: optimizing-sql-queries
description: >-
  Tối ưu truy vấn SQL phân tích chậm, tốn chi phí quét dữ liệu hoặc tràn bộ nhớ bằng cách đọc kế hoạch thực thi (EXPLAIN / Query Plan),
  cắt giảm dữ liệu đọc, tối ưu chiến lược join và partition/clustering trên Postgres, Snowflake, BigQuery, Spark SQL/Databricks và Redshift.
  Use when: truy vấn SQL chậm, timeout, tốn tiền/bytes/slots/credits, quét nhiều dữ liệu, tràn disk/spill, tối ưu SQL, partition, clustering, index, EXPLAIN plan.
  Do NOT use when: lỗi sai logic nghiệp vụ/kết quả truy vấn (khi kết quả vốn đã đúng nhưng chạy chậm/tốn tài nguyên thì dùng skill này).
---

# Optimizing SQL Queries

## Quy trình tối ưu (Workflow)

1. **Đọc kế hoạch thực thi (Plan):** Không tối ưu mù; luôn xem plan thực tế:
   - Postgres: `EXPLAIN (ANALYZE, BUFFERS) <query>`
   - Snowflake: Query Profile UI hoặc `SYSTEM$EXPLAIN_PLAN_JSON`
   - BigQuery: execution details hoặc `--dry_run` để xem bytes billed
   - Spark / Databricks: `df.explain("formatted")` hoặc tab SQL plan
2. **Tìm nút tốn tài nguyên nhất:** Xác định operator chiếm nhiều thời gian/số dòng/bytes nhất (scan, join, aggregation, sort/spill) để xử lý trước.
3. **Giảm lượng dữ liệu đọc:** Lọc sớm, tận dụng partition/cluster pruning và chỉ chọn cột cần thiết trước khi làm các bước nặng hơn.
4. **Tối ưu chiến lược Join:** Sau khi giảm lượng dữ liệu đầu vào, tối ưu thứ tự join, kiểu dữ liệu khóa join, broadcast vs shuffle và xử lý skew.
5. **Đo lại & xác nhận:** Chạy lại plan để kiểm tra sự thay đổi về số dòng ước lượng, kiểu join và khả năng pruning.

## Các mẫu tối ưu thường gặp (Patterns)

- **Partition / Cluster pruning:** Lọc trực tiếp trên cột partition/cluster (dùng khoảng giá trị rõ ràng) để engine bỏ qua các phân vùng không liên quan.
- **Lọc trước khi Join:** Thu gọn dữ liệu và cột của từng bảng trước rồi mới join.
- **Tránh `SELECT *`:** Chỉ lấy đúng cột cần dùng trên kho dữ liệu cột để giảm lượng bytes đọc.
- **Chọn đúng kiểu Join:** Bảng dimension nhỏ join bảng fact lớn nên ưu tiên broadcast (hoặc hint `/*+ BROADCAST(dim) */` trên Spark) thay vì shuffle lớn.
- **Thu gọn sớm bằng CTE/aggregate:** Tổng hợp hoặc lọc bớt dữ liệu trong CTE trước khi chạy window function hoặc join nặng.

## Lỗi thường gặp cần tránh (Pitfalls)

- Bọc cột partition trong hàm (`WHERE DATE(ts) = ...`) làm mất pruning.
- Ép kiểu ngầm định trên khóa join (ví dụ string vs int) gây quét toàn bảng hoặc không dùng được index/pruning.
- Dùng `SELECT DISTINCT` để che giấu lỗi nhân dòng do join sai grain.
- Dùng `OR` trải dài nhiều cột làm cản trở index/pruning (cân nhắc `UNION ALL` hoặc `IN`).
- Tối ưu nhầm bước rẻ trong khi bỏ qua nút tốn tài nguyên nhất, hoặc tìm row-store index trên Snowflake/BigQuery.

## Tài liệu tham chiếu chi tiết theo từng Engine

- Xem ghi chú tối ưu riêng cho Postgres, Snowflake, BigQuery, Spark SQL/Databricks và Redshift tại: [ENGINES.md](references/ENGINES.md)