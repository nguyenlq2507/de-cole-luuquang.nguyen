import ast
import csv
import json
import os
import re
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
RAW_DIR = BASE_DIR / "raw_data"

EXPECTED_PAID_ORDERS = 26820
EXPECTED_PAID_REVENUE = 71950021450
EXPECTED_BAD_JSON = 18
MAX_SECONDS = 1.20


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


def compute_reference_metrics() -> dict:
    with (RAW_DIR / "blacklist_customers.txt").open(encoding="utf-8") as f:
        blacklist_set = {line.strip() for line in f if line.strip()}

    customers: dict[str, str] = {}
    with (RAW_DIR / "customers.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            customers[(row.get("customer_id") or "").strip()] = (row.get("city") or "").strip()

    products: dict[str, bool] = {}
    with (RAW_DIR / "products.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            products[(row.get("product_id") or "").strip()] = parse_bool_strict(row.get("is_active", ""))

    bad_json = 0
    events_by_order: dict[str, list[dict]] = defaultdict(list)
    with (RAW_DIR / "payment_events.jsonl").open(encoding="utf-8") as f:
        for line in f:
            s = line.strip()
            if not s:
                continue
            try:
                ev = json.loads(s)
                oid = str(ev.get("order_id") or "").strip()
                if oid:
                    events_by_order[oid].append(ev)
            except json.JSONDecodeError:
                bad_json += 1

    dedup_valid_ts: dict[str, tuple[str, int, dict]] = {}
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
            if oid not in dedup_valid_ts or key > dedup_valid_ts[oid][:2]:
                dedup_valid_ts[oid] = (ts, idx, row)

    paid_orders = 0
    paid_revenue = 0
    for _, (_, _, row) in dedup_valid_ts.items():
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
        paid_orders += 1
        paid_revenue += calc_net_vnd(qty, price, disc_str)

    return {
        "paid_orders": paid_orders,
        "paid_revenue": paid_revenue,
        "bad_json": bad_json,
    }


def static_audit(source_text: str) -> dict[str, bool]:
    no_bool_row = not bool(re.search(r"\bbool\s*\(\s*row\s*\[", source_text))
    has_discount_guard = bool(
        re.search(r"discount", source_text, re.IGNORECASE)
        and re.search(r"(<\s*0|>\s*1|0\s*<=|1\s*>=|out_of_range)", source_text)
    )
    no_silent_except = True
    try:
        tree = ast.parse(source_text)
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler):
                meaningful = [stmt for stmt in node.body if not isinstance(stmt, ast.Pass)]
                if not meaningful:
                    no_silent_except = False
                    break
    except SyntaxError:
        no_silent_except = False

    uses_set_blacklist = bool(
        re.search(r"blacklist.*=\s*set\s*\(|set\s*\(.*blacklist", source_text, re.IGNORECASE)
        or bool(re.search(r"blacklist_set", source_text))
    )

    return {
        "no_bool_row": no_bool_row,
        "has_discount_guard": has_discount_guard,
        "no_silent_except": no_silent_except,
        "uses_set_blacklist": uses_set_blacklist,
    }


def main() -> None:
    if len(sys.argv) < 2:
        print("Cách dùng: python 03_nghiem_thu_bai_hoc_vien.py <ten_file_can_kiem_thu.py>")
        sys.exit(1)

    target_path = Path(sys.argv[1])
    if not target_path.is_absolute():
        candidate = BASE_DIR / target_path
        target_path = candidate if candidate.exists() else target_path

    if not target_path.exists():
        print(f"Không tìm thấy tệp cần nghiệm thu: {target_path}")
        sys.exit(1)

    source_text = target_path.read_text(encoding="utf-8")
    audit = static_audit(source_text)
    ref = compute_reference_metrics()

    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    t0 = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, str(target_path)],
        cwd=str(BASE_DIR),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    elapsed = time.perf_counter() - t0
    if proc.returncode != 0 and proc.stderr:
        print(f"[DEBUG STDERR]\n{proc.stderr.strip()}")

    out = proc.stdout or ""
    out_lower = out.lower()

    c1_paid_orders = (proc.returncode == 0) and (
        f"{EXPECTED_PAID_ORDERS:,}" in out or str(EXPECTED_PAID_ORDERS) in out
    )
    c2_paid_rev = (proc.returncode == 0) and (
        f"{EXPECTED_PAID_REVENUE:,}" in out or str(EXPECTED_PAID_REVENUE) in out
    )
    c3_missing = (proc.returncode == 0) and ("missing" in out_lower)
    c4_double = (proc.returncode == 0) and ("double" in out_lower or "duplicate" in out_lower)
    c5_mismatch = (proc.returncode == 0) and ("mismatch" in out_lower)
    c6_bad_json = (proc.returncode == 0) and ("18" in out) and (ref["bad_json"] == EXPECTED_BAD_JSON)
    c11_perf = (proc.returncode == 0) and (elapsed < MAX_SECONDS)

    checks = [
        (c1_paid_orders, f"Tổng đơn PAID hợp lệ ({EXPECTED_PAID_ORDERS:,})"),
        (c2_paid_rev, f"Tổng doanh thu chuẩn ({EXPECTED_PAID_REVENUE:,} VND)"),
        (c3_missing, "Kiểm soát thiếu thanh toán (Missing)"),
        (c4_double, "Kiểm soát thu trùng thanh toán (Double Charge)"),
        (c5_mismatch, "Kiểm soát lệch tiền thanh toán (Amount Mismatch)"),
        (c6_bad_json, f"Phát hiện/cách ly dòng JSON hỏng ({EXPECTED_BAD_JSON})"),
        (audit["no_bool_row"], "Static Audit: Không dùng bool(row[...])"),
        (audit["has_discount_guard"], "Static Audit: Có kiểm tra biên discount"),
        (audit["no_silent_except"], "Static Audit: Không nuốt except im lặng"),
        (audit["uses_set_blacklist"], "Static Audit: Dùng set cho blacklist"),
        (c11_perf, f"Hiệu năng pipeline < {MAX_SECONDS:.2f}s (thực tế: {elapsed:.4f}s)"),
    ]

    passed = sum(1 for ok, _ in checks if ok)
    total = len(checks)
    pct = int(round((passed / total) * 100))

    print(f"Mã thoát: {proc.returncode} | Thời gian đo thực tế: {elapsed:.4f} giây")
    for ok, label in checks:
        tag = "[ĐẠT]" if ok else "[CHƯA ĐẠT]"
        print(f"  {tag} {label}")

    status_text = "ĐẠT CHUẨN PRODUCTION" if passed == total else "CHƯA ĐẠT"
    print(f"TỔNG ĐIỂM NGHIỆM THU: {passed}/{total} ({pct}%) – {status_text}")


if __name__ == "__main__":
    main()