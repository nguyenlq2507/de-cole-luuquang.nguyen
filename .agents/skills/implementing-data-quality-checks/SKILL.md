---
name: implementing-data-quality-checks
description: >-
  Thiết lập kiểm định chất lượng dữ liệu (Data Quality) cho pipeline: kiểm tra độ tươi mới (freshness), bất thường số lượng dòng (volume),
  trôi schema (schema drift), tính đầy đủ (not null), duy nhất (unique), miền giá trị hợp lệ và đối soát nguồn – đích.
  Use when: kiểm tra dữ liệu bẩn/bất thường, đối soát thanh toán, kiểm định miền giá trị (số lượng âm, chiết khấu vượt ngưỡng, ngày sai), thêm test not_null/unique.
  Do NOT use when: chỉ tra cứu cú pháp chuyên sâu của riêng dbt test.
---

# Implementing Data Quality Checks

## The six dimensions to cover

1. **Freshness:** Dữ liệu có về đúng hạn SLA hay không.
2. **Volume:** Số lượng bản ghi có nằm trong ngưỡng kỳ vọng không (phát hiện thiếu dòng hoặc nhân bản).
3. **Schema:** Cấu trúc cột và kiểu dữ liệu có bị biến đổi ngoài ý muốn không.
4. **Completeness:** Các trường bắt buộc có bị `NULL` hoặc rỗng không.
5. **Uniqueness / integrity:** Khóa chính không trùng, khóa ngoại hợp lệ.
6. **Validity / distribution:** Giá trị có nằm trong khoảng/tập hợp cho phép và phân phối ổn định không (ví dụ `quantity > 0`, `0 <= discount_pct <= 1.0`, định dạng JSON và múi giờ hợp lệ).

## Workflow

- [ ] Put blocking checks at the entry point (raw/staging) so bad data stops early
- [ ] Cover the six dimensions on critical tables
- [ ] Decide warn vs block per check by business impact
- [ ] Route failures to alerts + a quarantine/failure store
- [ ] Add reconciliation between source and target for critical flows

1. **Kiểm tra sớm:** Đặt rule kiểm định ngay ở tầng đầu vào (`raw`/`staging`) để chặn hoặc cô lập dữ liệu bẩn sớm trước khi lan ra báo cáo.
2. **Bao phủ 6 khía cạnh** trên các bảng/luồng dữ liệu trọng yếu.
3. **Phân biệt warn và block:** Chặn luồng khi vi phạm toàn vẹn nghiêm trọng; cảnh báo và cô lập bản ghi bất thường với các trường hợp ngoại lệ cần giữ luồng chạy.
4. **Đối soát nguồn – đích:** So sánh số lượng dòng và tổng tiền giữa dữ liệu nguồn với dữ liệu đầu ra/sự kiện thanh toán để bắt các ca thiếu thanh toán, thu trùng tiền hoặc lệch tiền.

## Patterns

- **Great Expectations:** Khai báo kỳ vọng tường minh trên batch dữ liệu (`expect_column_values_to_not_be_null`, `expect_column_values_to_be_unique`, `expect_column_values_to_be_between`, `expect_table_row_count_to_be_between`).
- **Soda (SodaCL):** Định nghĩa kiểm tra freshness, row_count, missing_count, duplicate_count trực tiếp bằng YAML.
- **Volume anomaly & Reconciliation:** So sánh volume với mức trung bình gần nhất và đối chiếu tổng số lượng/giá trị giữa bảng nguồn và bảng đích.

## Common pitfalls

- Chỉ kiểm tra ở cuối pipeline khi dữ liệu lỗi đã vào báo cáo.
- Chặn cứng mọi cảnh báo nhẹ gây nhiễu và kẹt pipeline, hoặc không cô lập bản ghi lỗi làm sập toàn bộ job.
- Bỏ qua đối soát tổng số lượng/giá trị giữa nguồn và đích.