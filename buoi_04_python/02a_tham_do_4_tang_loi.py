import csv
import json
import time
from collections import Counter, defaultdict
from pathlib import Path

RAW_DIR = Path(__file__).resolve().parent / "raw_data"


def looks_like_clean_number(val: str) -> bool:
    s = (val or "").strip()
    if not s:
        return False
    # Loại bỏ dấu phẩy ngăn cách hàng nghìn hoặc hậu tố VND để kiểm tra giá bẩn
    s_norm = s.replace("VND", "").replace("vnd", "").strip()
    if "," in s_norm and "." not in s_norm:
        # Ví dụ '199,000' là định dạng chuỗi có dấu phẩy cần làm sạch
        return False
    try:
        float(s_norm)
        return True
    except ValueError:
        return False


def main() -> None:
    print("=== [1.3] THĂM DÒ 4 TẦNG LỖI TRÊN RAW_DATA ===")

    # --- TẦNG 1: Kiểu dữ liệu & Biên ---
    bool_false_is_true = bool("false")
    inactive_products = 0
    with (RAW_DIR / "products.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            raw_active = (row.get("is_active") or "").strip().lower()
            if raw_active in ("false", "0", "no", "inactive"):
                inactive_products += 1

    dirty_price_rows = 0
    with (RAW_DIR / "orders_raw.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            if not looks_like_clean_number(row.get("unit_price", "")):
                dirty_price_rows += 1

    print(
        f"--- TẦNG 1: bool('false') => {bool_false_is_true} | "
        f"{inactive_products} SP inactive | {dirty_price_rows:,} dòng giá bẩn"
    )

    # --- TẦNG 2: Chuỗi & Phân mảnh khóa ---
    raw_cities: set[str] = set()
    with (RAW_DIR / "customers.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            raw_cities.add(row.get("city") if row.get("city") is not None else "")

    sample_raw_cities = sorted(raw_cities)[:6]
    print(
        f"--- TẦNG 2: {len(raw_cities)} khóa city thô "
        f"(ví dụ: {sample_raw_cities})"
    )

    # --- TẦNG 3: Luồng nghiệp vụ (trùng đơn, JSON lỗi, thanh toán trùng/nhiều event) ---
    order_counter: Counter[str] = Counter()
    order_customer_ids: list[str] = []
    with (RAW_DIR / "orders_raw.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            oid = (row.get("order_id") or "").strip()
            cid = (row.get("customer_id") or "").strip()
            order_counter[oid] += 1
            order_customer_ids.append(cid)

    duplicate_order_rows = sum(cnt - 1 for cnt in order_counter.values() if cnt > 1)

    bad_json_lines = 0
    events_per_order: dict[str, int] = defaultdict(int)
    with (RAW_DIR / "payment_events.jsonl").open(encoding="utf-8") as f:
        for line_no, line in enumerate(f, start=1):
            text = line.strip()
            if not text:
                continue
            try:
                payload = json.loads(text)
                oid = str(payload.get("order_id") or "").strip()
                if oid:
                    events_per_order[oid] += 1
            except json.JSONDecodeError:
                bad_json_lines += 1

    multi_event_orders = sum(1 for cnt in events_per_order.values() if cnt >= 2)
    print(
        f"--- TẦNG 3: {duplicate_order_rows:,} dòng trùng order_id | "
        f"{bad_json_lines} dòng JSON lỗi | {multi_event_orders} đơn có >= 2 payment events"
    )

    # --- TẦNG 4: Hiệu năng Big-O (list vs set) ---
    with (RAW_DIR / "blacklist_customers.txt").open(encoding="utf-8") as f:
        blacklist_list = [line.strip() for line in f if line.strip()]
    blacklist_set = set(blacklist_list)

    t0 = time.perf_counter()
    for cid in order_customer_ids:
        _ = cid in blacklist_list
    elapsed_list = time.perf_counter() - t0

    t0 = time.perf_counter()
    for cid in order_customer_ids:
        _ = cid in blacklist_set
    elapsed_set = time.perf_counter() - t0

    ratio = (elapsed_list / elapsed_set) if elapsed_set > 0 else float("inf")
    print(
        f"--- TẦNG 4: list {elapsed_list:.4f}s vs set {elapsed_set:.6f}s "
        f"(nhanh hơn ~{ratio:.1f}x)"
    )


if __name__ == "__main__":
    main()