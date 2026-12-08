"""ETL and payment reconciliation script for GlobalMart raw_data.

Reads orders_raw.csv, customers.csv, products.csv, blacklist_customers.txt, and
payment_events.jsonl from raw_data/, removes blacklisted customers, deduplicates
orders by latest order_timestamp (Last-Write-Wins), computes net revenue for
valid PAID orders, reconciles with payment_events.jsonl, and exports anomaly
and quarantine reports.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

VN_TZ = timezone(timedelta(hours=7))
MAX_ORDER_TIMESTAMP = datetime(2026, 12, 31, 23, 59, 59)
NON_DIGIT_RE = re.compile(r"\D+")
PRICE_CLEAN_RE = re.compile(r"[^\d.-]")
MULTISPACE_RE = re.compile(r"\s+")

LOGGER = logging.getLogger("globalmart_etl")


@dataclass(frozen=True)
class Customer:
    customer_id: str
    full_name: str
    phone: str
    email: str
    city: str
    tier: str
    registered_at: str


@dataclass(frozen=True)
class Product:
    product_id: str
    sku: str
    product_name: str
    category: str
    unit_price_vnd: Decimal
    is_active: bool


@dataclass
class DedupOrder:
    order_id: str
    customer_id: str
    product_id: str
    quantity_raw: str
    unit_price_raw: str
    discount_pct_raw: str
    order_timestamp_raw: str
    order_timestamp: datetime
    status: str
    channel: str
    coupon_code: str


@dataclass
class ValidOrder:
    order_id: str
    customer_id: str
    product_id: str
    quantity: int
    unit_price: Decimal
    discount_pct: Decimal
    order_timestamp: datetime
    status: str
    channel: str
    coupon_code: str
    net_amount: int


@dataclass
class PaymentEvent:
    event_id: str
    order_id: str
    paid_amount: Decimal
    payment_status: str
    paid_at_utc7: Optional[datetime]
    gateway: str
    raw_note: str


def normalize_text(value: str, title_case: bool = True) -> str:
    cleaned = MULTISPACE_RE.sub(" ", (value or "").strip())
    return cleaned.title() if title_case else cleaned


def normalize_vn_phone(phone: str) -> str:
    digits = NON_DIGIT_RE.sub("", (phone or "").strip())
    if digits.startswith("84") and len(digits) == 11:
        digits = "0" + digits[2:]
    if len(digits) == 10 and digits.startswith("0"):
        return digits
    return ""


def parse_price(raw_value: str) -> Optional[Decimal]:
    text = (raw_value or "").strip()
    if not text:
        return None
    cleaned = PRICE_CLEAN_RE.sub("", text)
    if not cleaned or cleaned in {"-", ".", "-."}:
        return None
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def parse_bool(raw_value: str) -> bool:
    return (raw_value or "").strip().lower() in {"true", "1", "yes", "y"}


def parse_order_timestamp(raw_value: str) -> Optional[datetime]:
    text = (raw_value or "").strip()
    if not text:
        return None
    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(text, fmt)
                break
            except ValueError:
                dt = None
        if dt is None:
            return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(VN_TZ).replace(tzinfo=None)
    if dt > MAX_ORDER_TIMESTAMP:
        return None
    return dt


def parse_paid_at_utc7(raw_value: str) -> Tuple[Optional[datetime], bool]:
    """Parse paid_at timestamp and convert to UTC+7.

    Returns (dt_utc7, converted_from_utc_z).
    """
    text = (raw_value or "").strip()
    if not text:
        return None, False
    from_utc_z = text.endswith("Z")
    normalized = text[:-1] + "+00:00" if from_utc_z else text
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None, False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=VN_TZ)
    else:
        dt = dt.astimezone(VN_TZ)
    return dt, from_utc_z


def load_blacklist(path: Path) -> Set[str]:
    blacklist: Set[str] = set()
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            cid = line.strip()
            if cid:
                blacklist.add(cid)
    return blacklist


def load_customers(path: Path) -> Dict[str, Customer]:
    customers: Dict[str, Customer] = {}
    with path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            cid = (row.get("customer_id") or "").strip()
            if not cid:
                continue
            customers[cid] = Customer(
                customer_id=cid,
                full_name=normalize_text(row.get("full_name", "")),
                phone=normalize_vn_phone(row.get("phone", "")),
                email=(row.get("email") or "").strip().lower(),
                city=normalize_text(row.get("city", "")),
                tier=normalize_text(row.get("tier", ""), title_case=False).upper(),
                registered_at=(row.get("registered_at") or "").strip(),
            )
    return customers


def load_products(path: Path) -> Dict[str, Product]:
    products: Dict[str, Product] = {}
    with path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            pid = (row.get("product_id") or "").strip()
            if not pid:
                continue
            price = parse_price(row.get("unit_price_vnd", "")) or Decimal("0")
            products[pid] = Product(
                product_id=pid,
                sku=(row.get("sku") or "").strip(),
                product_name=normalize_text(row.get("product_name", ""), title_case=False),
                category=normalize_text(row.get("category", "")),
                unit_price_vnd=price,
                is_active=parse_bool(row.get("is_active", "")),
            )
    return products


def load_and_deduplicate_orders(
    path: Path,
) -> Tuple[Dict[str, DedupOrder], List[Dict[str, str]], Counter]:
    deduped: Dict[str, DedupOrder] = {}
    quarantine_rows: List[Dict[str, str]] = []
    stats: Counter = Counter()

    with path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            stats["raw_orders"] += 1
            order_id = (row.get("order_id") or "").strip()
            if not order_id:
                stats["invalid_order_id"] += 1
                quarantine_rows.append({**row, "reason": "MISSING_ORDER_ID"})
                continue

            ts = parse_order_timestamp(row.get("order_timestamp", ""))
            if ts is None:
                stats["invalid_or_future_timestamp"] += 1
                quarantine_rows.append({**row, "reason": "INVALID_OR_FUTURE_TIMESTAMP"})
                continue

            candidate = DedupOrder(
                order_id=order_id,
                customer_id=(row.get("customer_id") or "").strip(),
                product_id=(row.get("product_id") or "").strip(),
                quantity_raw=(row.get("quantity") or "").strip(),
                unit_price_raw=(row.get("unit_price") or "").strip(),
                discount_pct_raw=(row.get("discount_pct") or "").strip(),
                order_timestamp_raw=(row.get("order_timestamp") or "").strip(),
                order_timestamp=ts,
                status=(row.get("status") or "").strip().upper(),
                channel=(row.get("channel") or "").strip().upper(),
                coupon_code=(row.get("coupon_code") or "").strip().upper(),
            )

            existing = deduped.get(order_id)
            if existing is None:
                deduped[order_id] = candidate
            else:
                stats["duplicate_rows_collapsed"] += 1
                if candidate.order_timestamp >= existing.order_timestamp:
                    if existing.status != candidate.status:
                        stats[f"transition_{existing.status}_TO_{candidate.status}"] += 1
                    deduped[order_id] = candidate

    stats["unique_orders_after_dedup"] = len(deduped)
    return deduped, quarantine_rows, stats


def validate_order(
    order: DedupOrder,
    customers: Dict[str, Customer],
    products: Dict[str, Product],
    blacklist: Set[str],
) -> Tuple[Optional[ValidOrder], Optional[str]]:
    if not order.customer_id:
        return None, "MISSING_CUSTOMER_ID"
    if order.customer_id in blacklist:
        return None, "BLACKLISTED_CUSTOMER"
    if order.customer_id not in customers:
        return None, "UNKNOWN_CUSTOMER_ID"
    if not order.product_id or order.product_id not in products:
        return None, "UNKNOWN_PRODUCT_ID"

    try:
        quantity = int(order.quantity_raw)
    except ValueError:
        return None, "INVALID_QUANTITY"
    if quantity <= 0:
        return None, "NON_POSITIVE_QUANTITY"

    unit_price = parse_price(order.unit_price_raw)
    if unit_price is None or unit_price < Decimal("0"):
        return None, "INVALID_UNIT_PRICE"

    try:
        discount_pct = Decimal(order.discount_pct_raw)
    except InvalidOperation:
        return None, "INVALID_DISCOUNT_PCT"
    if discount_pct < Decimal("0") or discount_pct > Decimal("1"):
        return None, "DISCOUNT_OUT_OF_RANGE"

    net_decimal = (Decimal(quantity) * unit_price * (Decimal("1") - discount_pct)).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP
    )
    net_amount = int(net_decimal)

    return (
        ValidOrder(
            order_id=order.order_id,
            customer_id=order.customer_id,
            product_id=order.product_id,
            quantity=quantity,
            unit_price=unit_price,
            discount_pct=discount_pct,
            order_timestamp=order.order_timestamp,
            status=order.status,
            channel=order.channel,
            coupon_code=order.coupon_code,
            net_amount=net_amount,
        ),
        None,
    )


def validate_and_filter_orders(
    deduped_orders: Dict[str, DedupOrder],
    customers: Dict[str, Customer],
    products: Dict[str, Product],
    blacklist: Set[str],
    quarantine_rows: List[Dict[str, str]],
) -> Tuple[Dict[str, ValidOrder], Counter]:
    valid_orders: Dict[str, ValidOrder] = {}
    stats: Counter = Counter()

    for order_id, order in deduped_orders.items():
        valid_order, reason = validate_order(order, customers, products, blacklist)
        if reason is not None:
            stats[f"quarantine_{reason}"] += 1
            quarantine_rows.append(
                {
                    "order_id": order.order_id,
                    "customer_id": order.customer_id,
                    "product_id": order.product_id,
                    "quantity": order.quantity_raw,
                    "unit_price": order.unit_price_raw,
                    "discount_pct": order.discount_pct_raw,
                    "order_timestamp": order.order_timestamp_raw,
                    "status": order.status,
                    "channel": order.channel,
                    "coupon_code": order.coupon_code,
                    "reason": reason,
                }
            )
            continue

        assert valid_order is not None
        valid_orders[order_id] = valid_order
        stats["valid_orders"] += 1
        stats[f"status_{valid_order.status}"] += 1

    return valid_orders, stats


def stream_payment_events(
    path: Path,
) -> Tuple[Dict[str, List[PaymentEvent]], List[Dict[str, str]], Counter]:
    success_by_order: Dict[str, List[PaymentEvent]] = defaultdict(list)
    bad_lines: List[Dict[str, str]] = []
    stats: Counter = Counter()

    with path.open("r", encoding="utf-8") as fh:
        for line_no, raw_line in enumerate(fh, start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            stats["total_payment_lines"] += 1
            try:
                payload = json.loads(stripped)
            except json.JSONDecodeError as exc:
                stats["malformed_json_lines"] += 1
                bad_lines.append(
                    {
                        "line_no": str(line_no),
                        "error": str(exc),
                        "raw_line": stripped[:300],
                    }
                )
                continue

            if not isinstance(payload, dict):
                stats["non_object_json_lines"] += 1
                bad_lines.append(
                    {
                        "line_no": str(line_no),
                        "error": "JSON payload is not an object",
                        "raw_line": stripped[:300],
                    }
                )
                continue

            payment_status = str(payload.get("payment_status") or "").strip().upper()
            stats[f"payment_status_{payment_status or 'EMPTY'}"] += 1

            paid_at_utc7, from_utc_z = parse_paid_at_utc7(str(payload.get("paid_at") or ""))
            if from_utc_z:
                stats["utc_z_converted_to_utc7"] += 1

            paid_amount = parse_price(str(payload.get("paid_amount", "")))
            if paid_amount is None:
                paid_amount = Decimal("0")

            event = PaymentEvent(
                event_id=str(payload.get("event_id") or "").strip(),
                order_id=str(payload.get("order_id") or "").strip(),
                paid_amount=paid_amount,
                payment_status=payment_status,
                paid_at_utc7=paid_at_utc7,
                gateway=str(payload.get("gateway") or "").strip().upper(),
                raw_note=str(payload.get("raw_note") or "").strip(),
            )

            if payment_status == "SUCCESS" and event.order_id:
                success_by_order[event.order_id].append(event)

    return success_by_order, bad_lines, stats


def reconcile_payments(
    valid_orders: Dict[str, ValidOrder],
    deduped_orders: Dict[str, DedupOrder],
    success_by_order: Dict[str, List[PaymentEvent]],
) -> Tuple[int, List[Dict[str, str]], Counter]:
    total_net_revenue = 0
    anomalies: List[Dict[str, str]] = []
    stats: Counter = Counter()

    for order_id, order in valid_orders.items():
        if order.status != "PAID":
            continue
        total_net_revenue += order.net_amount
        stats["valid_paid_orders"] += 1

        events = success_by_order.get(order_id, [])
        event_count = len(events)
        total_paid = sum((ev.paid_amount for ev in events), Decimal("0"))
        event_ids = "|".join(ev.event_id for ev in events)
        gateways = "|".join(ev.gateway for ev in events)
        paid_times = "|".join(
            ev.paid_at_utc7.isoformat() if ev.paid_at_utc7 else "" for ev in events
        )

        if event_count == 0:
            stats["anomaly_MISSING_PAYMENT"] += 1
            anomalies.append(
                {
                    "anomaly_type": "MISSING_PAYMENT",
                    "order_id": order_id,
                    "customer_id": order.customer_id,
                    "order_status": order.status,
                    "expected_net_amount": str(order.net_amount),
                    "actual_paid_amount": "0",
                    "difference": str(-order.net_amount),
                    "success_event_count": "0",
                    "event_ids": "",
                    "gateways": "",
                    "paid_at_utc7": "",
                    "detail": "Order is PAID but has no SUCCESS payment event",
                }
            )
        elif event_count >= 2:
            stats["anomaly_DOUBLE_CHARGE"] += 1
            diff = total_paid - Decimal(order.net_amount)
            anomalies.append(
                {
                    "anomaly_type": "DOUBLE_CHARGE",
                    "order_id": order_id,
                    "customer_id": order.customer_id,
                    "order_status": order.status,
                    "expected_net_amount": str(order.net_amount),
                    "actual_paid_amount": str(total_paid),
                    "difference": str(diff),
                    "success_event_count": str(event_count),
                    "event_ids": event_ids,
                    "gateways": gateways,
                    "paid_at_utc7": paid_times,
                    "detail": f"Order has {event_count} SUCCESS payment events",
                }
            )
        elif total_paid != Decimal(order.net_amount):
            stats["anomaly_AMOUNT_MISMATCH"] += 1
            diff = total_paid - Decimal(order.net_amount)
            anomalies.append(
                {
                    "anomaly_type": "AMOUNT_MISMATCH",
                    "order_id": order_id,
                    "customer_id": order.customer_id,
                    "order_status": order.status,
                    "expected_net_amount": str(order.net_amount),
                    "actual_paid_amount": str(total_paid),
                    "difference": str(diff),
                    "success_event_count": str(event_count),
                    "event_ids": event_ids,
                    "gateways": gateways,
                    "paid_at_utc7": paid_times,
                    "detail": f"Paid {total_paid} != expected net_amount {order.net_amount}",
                }
            )
        else:
            stats["matched_paid_orders"] += 1

    # Detect SUCCESS payments attached to non-PAID, quarantined, or missing orders
    for order_id, events in success_by_order.items():
        valid_order = valid_orders.get(order_id)
        if valid_order is not None and valid_order.status == "PAID":
            continue
        total_paid = sum((ev.paid_amount for ev in events), Decimal("0"))
        dedup_order = deduped_orders.get(order_id)
        order_status = (
            valid_order.status
            if valid_order is not None
            else (dedup_order.status if dedup_order is not None else "NOT_IN_ORDERS")
        )
        customer_id = (
            valid_order.customer_id
            if valid_order is not None
            else (dedup_order.customer_id if dedup_order is not None else "")
        )
        anomaly_type = (
            "PAYMENT_FOR_NON_PAID_ORDER"
            if valid_order is not None
            else (
                "PAYMENT_FOR_QUARANTINED_ORDER"
                if dedup_order is not None
                else "ORPHAN_PAYMENT_UNKNOWN_ORDER"
            )
        )
        stats[f"anomaly_{anomaly_type}"] += 1
        anomalies.append(
            {
                "anomaly_type": anomaly_type,
                "order_id": order_id,
                "customer_id": customer_id,
                "order_status": order_status,
                "expected_net_amount": "0",
                "actual_paid_amount": str(total_paid),
                "difference": str(total_paid),
                "success_event_count": str(len(events)),
                "event_ids": "|".join(ev.event_id for ev in events),
                "gateways": "|".join(ev.gateway for ev in events),
                "paid_at_utc7": "|".join(
                    ev.paid_at_utc7.isoformat() if ev.paid_at_utc7 else "" for ev in events
                ),
                "detail": f"SUCCESS payment exists while order status is {order_status}",
            }
        )

    return total_net_revenue, anomalies, stats


def write_csv(path: Path, fieldnames: List[str], rows: List[Dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def resolve_raw_dir(cli_raw_dir: Optional[str]) -> Path:
    if cli_raw_dir:
        return Path(cli_raw_dir).resolve()
    cwd_candidate = Path.cwd() / "raw_data"
    if cwd_candidate.is_dir():
        return cwd_candidate
    script_candidate = Path(__file__).resolve().parent / "raw_data"
    if script_candidate.is_dir():
        return script_candidate
    return cwd_candidate


def run_pipeline(raw_dir: Path, output_dir: Path) -> Dict[str, object]:
    start_time = time.perf_counter()

    required_files = [
        "blacklist_customers.txt",
        "customers.csv",
        "products.csv",
        "orders_raw.csv",
        "payment_events.jsonl",
    ]
    missing = [name for name in required_files if not (raw_dir / name).is_file()]
    if missing:
        raise FileNotFoundError(
            f"Missing required files in {raw_dir}: {', '.join(missing)}"
        )

    LOGGER.info("Loading reference datasets from %s", raw_dir)
    blacklist = load_blacklist(raw_dir / "blacklist_customers.txt")
    customers = load_customers(raw_dir / "customers.csv")
    products = load_products(raw_dir / "products.csv")
    LOGGER.info(
        "Loaded %d blacklisted customers, %d customers, %d products",
        len(blacklist),
        len(customers),
        len(products),
    )

    deduped_orders, quarantine_rows, dedup_stats = load_and_deduplicate_orders(
        raw_dir / "orders_raw.csv"
    )
    LOGGER.info(
        "Deduplicated %d raw rows into %d unique order_ids (collapsed %d duplicates)",
        dedup_stats["raw_orders"],
        dedup_stats["unique_orders_after_dedup"],
        dedup_stats["duplicate_rows_collapsed"],
    )

    valid_orders, validation_stats = validate_and_filter_orders(
        deduped_orders, customers, products, blacklist, quarantine_rows
    )
    LOGGER.info(
        "Validated orders: %d valid, %d quarantined/blacklisted",
        validation_stats["valid_orders"],
        len(quarantine_rows),
    )

    success_by_order, bad_json_lines, payment_stats = stream_payment_events(
        raw_dir / "payment_events.jsonl"
    )
    if payment_stats["malformed_json_lines"] > 0:
        LOGGER.warning(
            "Skipped %d malformed JSON lines in payment_events.jsonl",
            payment_stats["malformed_json_lines"],
        )

    total_net_revenue, anomalies, recon_stats = reconcile_payments(
        valid_orders, deduped_orders, success_by_order
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    anomalies_path = output_dir / "anomalies_report.csv"
    quarantine_path = output_dir / "quarantine_orders.csv"
    bad_json_path = output_dir / "quarantine_payment_events.csv"
    summary_path = output_dir / "summary_report.json"

    write_csv(
        anomalies_path,
        [
            "anomaly_type",
            "order_id",
            "customer_id",
            "order_status",
            "expected_net_amount",
            "actual_paid_amount",
            "difference",
            "success_event_count",
            "event_ids",
            "gateways",
            "paid_at_utc7",
            "detail",
        ],
        anomalies,
    )
    write_csv(
        quarantine_path,
        [
            "order_id",
            "customer_id",
            "product_id",
            "quantity",
            "unit_price",
            "discount_pct",
            "order_timestamp",
            "status",
            "channel",
            "coupon_code",
            "reason",
        ],
        quarantine_rows,
    )
    write_csv(bad_json_path, ["line_no", "error", "raw_line"], bad_json_lines)

    elapsed_seconds = round(time.perf_counter() - start_time, 4)
    summary: Dict[str, object] = {
        "execution_time_seconds": elapsed_seconds,
        "total_net_revenue_vnd": total_net_revenue,
        "deduplication": dict(dedup_stats),
        "validation": dict(validation_stats),
        "payment_events": dict(payment_stats),
        "reconciliation": dict(recon_stats),
        "output_files": {
            "anomalies_report": str(anomalies_path),
            "quarantine_orders": str(quarantine_path),
            "quarantine_payment_events": str(bad_json_path),
        },
    }
    with summary_path.open("w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=2)

    LOGGER.info(
        "Total net revenue (valid PAID orders): %s VND | Missing Payment: %d | "
        "Double Charge: %d | Amount Mismatch: %d | Elapsed: %.4fs",
        f"{total_net_revenue:,}",
        recon_stats["anomaly_MISSING_PAYMENT"],
        recon_stats["anomaly_DOUBLE_CHARGE"],
        recon_stats["anomaly_AMOUNT_MISMATCH"],
        elapsed_seconds,
    )
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(
        description="GlobalMart raw_data ETL and payment reconciliation."
    )
    parser.add_argument(
        "--raw-dir",
        default=None,
        help="Path to raw_data directory (defaults to ./raw_data).",
    )
    parser.add_argument(
        "--output-dir",
        default="output",
        help="Directory to write reconciliation and quarantine reports.",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    raw_dir = resolve_raw_dir(args.raw_dir)
    output_dir = Path(args.output_dir).resolve()
    run_pipeline(raw_dir, output_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
