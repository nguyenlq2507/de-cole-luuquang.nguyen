import csv
import json
import time
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

RAW_DIR = Path(__file__).resolve().parent / "raw_data"
TIMESTAMP_COLUMN = "order_timestamp"
EXPECTED_MAX_YEAR = 2026


# 1. Sửa bẫy bool('false') == True
def parse_bool_strict(val: str) -> bool:
    return (val or "").strip().lower() == "true"


# 2. Sửa hàm đọc giá bẩn ('1,250,000', '499000 VND')
def parse_price_vnd(val: str) -> int:
    c = (val or "").replace(",", "").replace("VND", "").replace("vnd", "").strip()
    if not c.isdigit():
        raise ValueError(f"Giá lỗi: {val!r}")
    return int(c)


# 3. Tính tiền chính xác bằng Decimal (ROUND_HALF_UP)
def calc_net_vnd(qty: int, price: int, disc: str) -> int:
    net = Decimal(qty) * Decimal(price) * (Decimal("1") - Decimal(disc))
    return int(net.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def classify_order_timestamp(ts: str) -> str:
    """Phân loại timestamp hợp lệ ('ok'), ngày không tồn tại ('invalid_date'), hoặc tương lai ('future_date')."""
    try:
        dt = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return "invalid_date"
    if dt.year > EXPECTED_MAX_YEAR:
        return "future_date"
    return "ok"


def validate_paid_order(
    row: dict,
    blacklist_set: set[str],
    customer_city: dict[str, str],
    all_products: set[str],
    active_products: set[str],
) -> tuple[str | None, int, set[str]]:
    """Kiểm định 1 đơn PAID: trả về (lý_do_loại_tuần_tự, net_vnd, tập_lỗi_độc_lập)."""
    cid = (row.get("customer_id") or "").strip()
    pid = (row.get("product_id") or "").strip()

    indep_flags: set[str] = set()
    if cid in blacklist_set:
        indep_flags.add("blacklisted_customer")
    if cid not in customer_city:
        indep_flags.add("missing_customer")
    if pid not in all_products:
        indep_flags.add("missing_product")
    elif pid not in active_products:
        indep_flags.add("inactive_product")

    unit_price: int | None = None
    try:
        unit_price = parse_price_vnd(row.get("unit_price", ""))
    except ValueError:
        indep_flags.add("price_parse_error")

    qty: int | None = None
    try:
        qty = int((row.get("quantity") or "").strip())
        if qty <= 0:
            indep_flags.add("non_positive_qty")
    except ValueError:
        indep_flags.add("other_parse_error")

    disc_str = (row.get("discount_pct") or "0").strip()
    disc_dec: Decimal | None = None
    try:
        disc_dec = Decimal(disc_str)
        if disc_dec < Decimal("0") or disc_dec > Decimal("1"):
            indep_flags.add("discount_out_of_range")
    except InvalidOperation:
        indep_flags.add("other_parse_error")

    # Thứ tự kiểm tra tuần tự (giữ nguyên thứ tự lọc của pipeline)
    seq_order = (
        "blacklisted_customer",
        "missing_customer",
        "missing_product",
        "inactive_product",
        "price_parse_error",
        "other_parse_error",
        "non_positive_qty",
        "discount_out_of_range",
    )
    seq_reason = next((reason for reason in seq_order if reason in indep_flags), None)

    net_vnd = 0
    if unit_price is not None and qty is not None and disc_dec is not None:
        net_vnd = calc_net_vnd(qty, unit_price, disc_str)

    return seq_reason, net_vnd, indep_flags


def normalize_city(raw_city: str) -> str:
    s = " ".join((raw_city or "").strip().lower().split())
    mapping = {
        "ha noi": "Ha Noi",
        "hanoi": "Ha Noi",
        "hn": "Ha Noi",
        "tp hcm": "Ho Chi Minh",
        "tp.hcm": "Ho Chi Minh",
        "hcm": "Ho Chi Minh",
        "ho chi minh": "Ho Chi Minh",
        "da nang": "Da Nang",
        "danang": "Da Nang",
        "can tho": "Can Tho",
        "hai phong": "Hai Phong",
        "binh duong": "Binh Duong",
        "dong nai": "Dong Nai",
    }
    return mapping.get(s, s.title() if s else "UNKNOWN")


def main() -> None:
    t_start = time.perf_counter()

    # Đọc blacklist vào set O(1)
    with (RAW_DIR / "blacklist_customers.txt").open(encoding="utf-8") as f:
        blacklist_set = {line.strip() for line in f if line.strip()}

    # Đọc products với parse_bool_strict, tách rõ tập tất cả SP và SP active
    all_products: set[str] = set()
    active_products: set[str] = set()
    with (RAW_DIR / "products.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            pid = (row.get("product_id") or "").strip()
            all_products.add(pid)
            if parse_bool_strict(row.get("is_active", "")):
                active_products.add(pid)

    # Đọc customers & chuẩn hóa city
    customer_city: dict[str, str] = {}
    with (RAW_DIR / "customers.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            cid = (row.get("customer_id") or "").strip()
            customer_city[cid] = normalize_city(row.get("city", ""))

    # Gom payment_events.jsonl bằng defaultdict(list), bỏ qua dòng JSON lỗi
    payments_by_order: dict[str, list[dict]] = defaultdict(list)
    bad_json_count = 0
    with (RAW_DIR / "payment_events.jsonl").open(encoding="utf-8") as f:
        for line in f:
            text = line.strip()
            if not text:
                continue
            try:
                ev = json.loads(text)
                oid = str(ev.get("order_id") or "").strip()
                if oid:
                    payments_by_order[oid].append(ev)
            except json.JSONDecodeError:
                bad_json_count += 1

    # Khử trùng orders_raw.csv theo Last-Write-Wins (timestamp mới nhất, hòa thì dòng sau thắng)
    # Lưu song song bản khử trùng toàn bộ (48,800) và bản đã lọc timestamp hợp lệ (48,666) để đối chiếu mốc 26,820
    dedup_orders: dict[str, tuple[str, int, dict]] = {}
    dedup_valid_ts_orders: dict[str, tuple[str, int, dict]] = {}
    raw_rows_count = 0
    raw_bad_ts_counts: Counter[str] = Counter()
    order_columns: list[str] = []

    with (RAW_DIR / "orders_raw.csv").open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        order_columns = list(reader.fieldnames or [])
        if TIMESTAMP_COLUMN not in order_columns:
            raise KeyError(f"Thiếu cột thời gian {TIMESTAMP_COLUMN!r} trong orders_raw.csv: {order_columns}")
        for idx, row in enumerate(reader):
            raw_rows_count += 1
            oid = (row.get("order_id") or "").strip()
            ts = (row.get(TIMESTAMP_COLUMN) or "").strip()
            key = (ts, idx)
            if oid not in dedup_orders or key > dedup_orders[oid][:2]:
                dedup_orders[oid] = (ts, idx, row)

            ts_kind = classify_order_timestamp(ts)
            if ts_kind == "ok":
                if oid not in dedup_valid_ts_orders or key > dedup_valid_ts_orders[oid][:2]:
                    dedup_valid_ts_orders[oid] = (ts, idx, row)
            else:
                raw_bad_ts_counts[ts_kind] += 1

    # Thống kê trên tập đơn sau khử trùng (48,800 đơn) & tập đơn PAID (30,314 đơn)
    status_counts: Counter[str] = Counter()
    discount_dist_all: Counter[str] = Counter()
    discount_dist_paid: Counter[str] = Counter()
    paid_seq_reject: Counter[str] = Counter()
    paid_indep_flags: Counter[str] = Counter()

    valid_paid_orders = 0
    total_paid_revenue = 0
    inactive_only_paid_orders = 0
    inactive_only_paid_revenue = 0
    revenue_by_city: dict[str, int] = defaultdict(int)

    for _, (_, _, row) in dedup_orders.items():
        status = (row.get("status") or "").strip().upper()
        disc_raw = (row.get("discount_pct") or "").strip()
        status_counts[status] += 1
        discount_dist_all[disc_raw] += 1

        if status != "PAID":
            continue

        discount_dist_paid[disc_raw] += 1
        seq_reason, net_vnd, indep_flags = validate_paid_order(
            row, blacklist_set, customer_city, all_products, active_products
        )
        for flag in indep_flags:
            paid_indep_flags[flag] += 1

        if seq_reason is None:
            valid_paid_orders += 1
            total_paid_revenue += net_vnd
            cid = (row.get("customer_id") or "").strip()
            revenue_by_city[customer_city[cid]] += net_vnd
        else:
            paid_seq_reject[seq_reason] += 1
            if seq_reason == "inactive_product" and indep_flags == {"inactive_product"}:
                inactive_only_paid_orders += 1
                inactive_only_paid_revenue += net_vnd

    # Đối chiếu theo chuẩn mốc 26,820: lọc timestamp lỗi/tương lai trước dedup & không loại inactive_product
    reconciled_paid_orders = 0
    reconciled_paid_revenue = 0
    for _, (_, _, row) in dedup_valid_ts_orders.items():
        if (row.get("status") or "").strip().upper() != "PAID":
            continue
        seq_reason, net_vnd, _ = validate_paid_order(
            row, blacklist_set, customer_city, all_products, all_products
        )
        if seq_reason is None:
            reconciled_paid_orders += 1
            reconciled_paid_revenue += net_vnd

    no_inactive_orders = valid_paid_orders + inactive_only_paid_orders
    no_inactive_revenue = total_paid_revenue + inactive_only_paid_revenue
    bad_ts_diff_orders = no_inactive_orders - reconciled_paid_orders
    bad_ts_diff_revenue = no_inactive_revenue - reconciled_paid_revenue

    elapsed = time.perf_counter() - t_start
    top5 = sorted(revenue_by_city.items(), key=lambda x: x[1], reverse=True)[:5]

    print("=== [BƯỚC 2 - KẾT QUẢ PIPELINE ĐÃ SỬA LỖI] ===")
    print(f"1. Số sản phẩm active chuẩn: {len(active_products):,} / {len(all_products):,} (kỳ vọng: 1,950)")
    print(
        f"2. Tổng đơn sau khử trùng: {len(dedup_orders):,} "
        f"(từ {raw_rows_count:,} dòng thô; cột thời gian thực tế: {TIMESTAMP_COLUMN!r}) | "
        f"JSON payment lỗi bỏ qua: {bad_json_count}"
    )
    print(f"3. Đơn PAID hợp lệ (lọc chặt cả inactive_product): {valid_paid_orders:,} (mốc đối chiếu: 26,820)")
    print(f"4. Tổng doanh thu PAID (lọc chặt): {total_paid_revenue:,} VND (mốc đối chiếu: 71,950,021,450 VND)")
    print(f"5. Thời gian thực thi: {elapsed:.4f}s")
    print("Top 5 thành phố sau chuẩn hóa:")
    for i, (city, rev) in enumerate(top5, start=1):
        print(f"  {i}. {city}: {rev:,} VND")

    print("\n--- THỐNG KÊ CHI TIẾT TRÊN TẬP SAU KHỬ TRÙNG (48,800 ĐƠN) ---")
    print("Phân bố status (48,800 đơn):")
    for st, cnt in status_counts.most_common():
        print(f"  - {st}: {cnt:,}")

    paid_total = status_counts.get("PAID", 0)
    print(f"\nPhân tích loại bỏ trên {paid_total:,} đơn PAID (tuần tự | độc lập):")
    reject_order = [
        ("blacklisted_customer", "KH trong blacklist"),
        ("missing_customer", "KH không tồn tại trong customers.csv"),
        ("inactive_product", "SP is_active != true"),
        ("missing_product", "SP không tồn tại trong products.csv"),
        ("non_positive_qty", "quantity <= 0"),
        ("discount_out_of_range", "discount_pct ngoài [0, 1]"),
        ("price_parse_error", "Lỗi parse unit_price"),
        ("other_parse_error", "Lỗi parse quantity/discount_pct"),
    ]
    total_paid_rejected = 0
    for key, label in reject_order:
        seq_cnt = paid_seq_reject.get(key, 0)
        indep_cnt = paid_indep_flags.get(key, 0)
        total_paid_rejected += seq_cnt
        print(f"  - {key} ({label}): tuần tự = {seq_cnt:,} | độc lập = {indep_cnt:,}")
    print(f"  => Tổng bị loại (tuần tự): {total_paid_rejected:,} | Còn lại hợp lệ: {valid_paid_orders:,}")

    print("\nPhân phối giá trị discount_pct (48,800 đơn | trong đó PAID):")
    for val, cnt in sorted(discount_dist_all.items(), key=lambda x: Decimal(x[0] or "0")):
        flag = " [NGOÀI [0, 1]]" if Decimal(val or "0") < 0 or Decimal(val or "0") > 1 else ""
        print(f"  - {val!r}: {cnt:,} đơn (PAID: {discount_dist_paid.get(val, 0):,}){flag}")

    print("\n--- ĐỐI SOÁT CHÊNH LỆCH VỚI MỐC 26,820 / 71,950,021,450 VND ---")
    print(
        f"  - Dòng timestamp bất thường trong raw: {sum(raw_bad_ts_counts.values()):,} "
        f"(invalid_date={raw_bad_ts_counts.get('invalid_date', 0)}, "
        f"future_date={raw_bad_ts_counts.get('future_date', 0)}) -> "
        f"còn {len(dedup_valid_ts_orders):,} đơn sau khử trùng"
    )
    print(f"  - Kết quả lọc chặt hiện tại:               {valid_paid_orders:,} đơn | {total_paid_revenue:,} VND")
    print(f"  + Không loại đơn PAID có SP inactive:     +{inactive_only_paid_orders:,} đơn | +{inactive_only_paid_revenue:,} VND")
    print(f"  - Loại đơn có timestamp lỗi/tương lai:    -{bad_ts_diff_orders:,} đơn | -{bad_ts_diff_revenue:,} VND")
    print(f"  = Kết quả đối chiếu chuẩn mốc:            {reconciled_paid_orders:,} đơn | {reconciled_paid_revenue:,} VND")


if __name__ == "__main__":
    main()