import csv
from pathlib import Path

RAW_DIR = Path(__file__).resolve().parent / "raw_data"


def parse_dirty_number(raw_val: str) -> float:
    """Cố ép số kiểu ngây thơ: lỗi thì trả về 0.0 (lỗi im lặng)."""
    if raw_val is None:
        return 0.0
    cleaned = raw_val.replace(",", "").replace("VND", "").replace("vnd", "").strip()
    try:
        return float(cleaned)
    except ValueError:
        return 0.0


def main() -> None:
    # 1. Đọc customers nhưng không chuẩn hóa tên thành phố
    customer_city: dict[str, str] = {}
    with (RAW_DIR / "customers.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            cid = (row.get("customer_id") or "").strip()
            city = row.get("city") if row.get("city") is not None else "UNKNOWN"
            customer_city[cid] = city

    # 2. Đọc products nhưng dùng bool() sai cho chuỗi 'false'
    active_products_buggy: set[str] = set()
    with (RAW_DIR / "products.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            pid = (row.get("product_id") or "").strip()
            # Lỗi kinh điển: bool("false") == True!
            if bool((row.get("is_active") or "").strip()):
                active_products_buggy.add(pid)

    # 3. Tính tổng doanh thu & Top 5 city kiểu "chưa tối ưu"
    # (không khử trùng order_id, không lọc blacklist, không chặn discount/quantity biên)
    total_revenue = 0.0
    revenue_by_city: dict[str, float] = {}
    row_count = 0

    with (RAW_DIR / "orders_raw.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            row_count += 1
            cid = (row.get("customer_id") or "").strip()
            city = customer_city.get(cid, "UNKNOWN_CUSTOMER")

            qty = parse_dirty_number(row.get("quantity", "0"))
            unit_price = parse_dirty_number(row.get("unit_price", "0"))
            discount = parse_dirty_number(row.get("discount_pct", "0"))
            if discount > 1.0:
                discount = discount / 100.0

            amount = qty * unit_price * (1.0 - discount)
            total_revenue += amount
            revenue_by_city[city] = revenue_by_city.get(city, 0.0) + amount

    top5 = sorted(revenue_by_city.items(), key=lambda x: x[1], reverse=True)[:5]

    print("=== [1.2] KẾT QUẢ BẢN AI CHƯA TỐI ƯU ===")
    print(f"Tổng số dòng orders_raw đọc qua: {row_count:,}")
    print(f"Tổng doanh thu (chưa làm sạch/khử trùng): {total_revenue:,.2f}")
    print("Top 5 thành phố (chưa chuẩn hóa):")
    for idx, (city, rev) in enumerate(top5, start=1):
        print(f"  {idx}. {city!r}: {rev:,.2f}")


if __name__ == "__main__":
    main()