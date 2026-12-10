import csv
import json
import time
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

RAW_DIR = Path(__file__).resolve().parent / "raw_data"


def parse_bool_strict(val: str) -> bool:
    return (val or "").strip().lower() == "true"


def parse_price_vnd(val: str) -> int:
    c = (val or "").replace(",", "").replace("VND", "").replace("vnd", "").strip()
    if not c.isdigit():
        raise ValueError(f"Giá lỗi: {val!r}")
    return int(c)


def calc_net_vnd(qty: int, price: int, disc: str) -> int:
    net = Decimal(qty) * Decimal(price) * (Decimal("1") - Decimal(disc))
    return int(net.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def main() -> None:
    t0 = time.perf_counter()

    # 1. Đọc blacklist vào set O(1)
    with (RAW_DIR / "blacklist_customers.txt").open(encoding="utf-8") as f:
        blacklist_set = {line.strip() for line in f if line.strip()}

    # 2. Đọc customers & products
    customers: dict[str, str] = {}
    with (RAW_DIR / "customers.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            customers[(row.get("customer_id") or "").strip()] = (row.get("city") or "").strip()

    products: dict[str, bool] = {}
    with (RAW_DIR / "products.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            products[(row.get("product_id") or "").strip()] = parse_bool_strict(row.get("is_active", ""))

    # 3. Đọc & gom payment_events.jsonl bằng defaultdict(list)
    bad_json_count = 0
    payments_by_order: dict[str, list[dict]] = defaultdict(list)
    with (RAW_DIR / "payment_events.jsonl").open(encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if not s:
                continue
            try:
                ev = json.loads(s)
                oid = str(ev.get("order_id") or "").strip()
                if oid:
                    payments_by_order[oid].append(ev)
            except json.JSONDecodeError:
                bad_json_count += 1

    # 4. Khử trùng orders_raw theo Last-Write-Wins & lọc timestamp hợp lệ
    dedup_orders: dict[str, tuple[str, int, dict]] = {}
    with (RAW_DIR / "orders_raw.csv").open(encoding="utf-8", newline="") as f:
        for idx, row in enumerate(csv.DictReader(f)):
            oid = (row.get("order_id") or "").strip()
            ts = (row.get("order_timestamp") or "").strip()
            try:
                dt = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
                if dt.year > 2026:
                    continue
            except ValueError:
                continue
            key = (ts, idx)
            if oid not in dedup_orders or key > dedup_orders[oid][:2]:
                dedup_orders[oid] = (ts, idx, row)

    # 5. Tính đơn PAID hợp lệ, doanh thu chuẩn & đối soát thanh toán
    paid_orders = 0
    total_revenue = 0
    missing_payment = 0
    double_charge = 0
    amount_mismatch = 0

    for oid, (_, _, row) in dedup_orders.items():
        if (row.get("status") or "").strip().upper() != "PAID":
            continue
        cid = (row.get("customer_id") or "").strip()
        pid = (row.get("product_id") or "").strip()
        if cid in blacklist_set or cid not in customers or pid not in products:
            continue

        try:
            qty = int((row.get("quantity") or "").strip())
            price = parse_price_vnd(row.get("unit_price", ""))
            disc_str = (row.get("discount_pct") or "0").strip()
            disc_dec = Decimal(disc_str)
        except (ValueError, InvalidOperation):
            continue

        if qty <= 0 or disc_dec < Decimal("0") or disc_dec > Decimal("1"):
            continue

        net_vnd = calc_net_vnd(qty, price, disc_str)
        paid_orders += 1
        total_revenue += net_vnd

        evs = payments_by_order.get(oid, [])
        if not evs:
            missing_payment += 1
        else:
            if len(evs) >= 2:
                double_charge += 1
            paid_sum = 0
            for e in evs:
                amt = e.get("amount")
                if amt is not None and str(amt).strip() != "":
                    try:
                        paid_sum += int(
                            Decimal(str(amt).replace(",", "").strip()).quantize(
                                Decimal("1"), rounding=ROUND_HALF_UP
                            )
                        )
                    except (ValueError, InvalidOperation):
                        pass
            if paid_sum != net_vnd:
                amount_mismatch += 1

    elapsed = time.perf_counter() - t0
    print("=== KẾT QUẢ KIỂM ĐỊNH & SỬA LỖI TỪNG BƯỚC ===")
    print(f"- Tổng đơn PAID hợp lệ : {paid_orders:,}")
    print(f"- Tổng doanh thu chuẩn : {total_revenue:,} VND")
    print(
        f"- Đối soát thanh toán  : Missing ({missing_payment}) | "
        f"Double Charge ({double_charge}) | Amount Mismatch ({amount_mismatch}) | JSON hỏng ({bad_json_count})"
    )
    print(f"- Thời gian thực thi   : {elapsed:.4f}s")


if __name__ == "__main__":
    main()