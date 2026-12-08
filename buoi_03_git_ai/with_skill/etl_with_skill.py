"""Idempotent ETL and payment reconciliation script for GlobalMart raw_data.

Reads orders_raw.csv, customers.csv, products.csv, blacklist_customers.txt, and
payment_events.jsonl from raw_data/, enforces entry-point schema & data quality
checks, filters blacklisted customers, deduplicates orders deterministically
(Last-Write-Wins), computes net revenue for valid PAID orders using Decimal,
reconciles against payment_events.jsonl, and atomically writes sorted reports.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
import os
import re
import tempfile
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

VN_TZ = timezone(timedelta(hours=7))
DEFAULT_MAX_ORDER_TIMESTAMP = "2026-12-31T23:59:59+07:00"
NON_DIGIT_RE = re.compile(r"\D+")
PRICE_CLEAN_RE = re.compile(r"[^\d.-]")
MULTISPACE_RE = re.compile(r"\s+")

REQUIRED_CSV_COLUMNS: Dict[str, Set[str]] = {
    "customers.csv": {
        "customer_id",
        "full_name",
        "phone",
        "email",
        "city",
        "tier",
        "registered_at",
    },
    "products.csv": {
        "product_id",
        "sku",
        "product_name",
        "category",
        "unit_price_vnd",
        "is_active",
    },
    "orders_raw.csv": {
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
    },
}

ANOMALY_FIELDNAMES = [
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
]

QUARANTINE_ORDER_FIELDNAMES = [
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
]

QUARANTINE_PAYMENT_FIELDNAMES = ["line_no", "reason", "error", "raw_line"]

LOGGER = logging.getLogger("globalmart_etl")


class DataQualityError(RuntimeError):
    """Raised when a blocking entry-point data quality check fails."""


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


@dataclass(frozen=True)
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
    source_row_no: int


@dataclass(frozen=True)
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


@dataclass(frozen=True)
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


def parse_decimal(raw_value: str, clean_currency: bool = False) -> Optional[Decimal]:
    """Parse a finite Decimal value, optionally stripping currency/separator chars."""
    text = (raw_value or "").strip()
    if not text:
        return None
    candidate = PRICE_CLEAN_RE.sub("", text) if clean_currency else text
    if not candidate or candidate in {"-", ".", "-."}:
        return None
    try:
        value = Decimal(candidate)
    except InvalidOperation:
        return None
    if not value.is_finite():
        return None
    return value


def parse_bool(raw_value: str) -> bool:
    return (raw_value or "").strip().lower() in {"true", "1", "yes", "y"}


def parse_cutoff_timestamp(raw_value: str) -> datetime:
    """Parse the reference cutoff timestamp into a naive UTC+7 datetime."""
    text = (raw_value or "").strip()
    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is not None:
        return dt.astimezone(VN_TZ).replace(tzinfo=None)
    return dt


def parse_order_timestamp(raw_value: str, max_ts: datetime) -> Optional[datetime]:
    """Parse order timestamp, normalize to UTC+7, and reject invalid/future dates."""
    text = (raw_value or "").strip()
    if not text:
        return None
    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    dt: Optional[datetime] = None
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
    if dt > max_ts:
        return None
    return dt


def parse_paid_at_utc7(raw_value: str) -> Tuple[Optional[datetime], bool]:
    """Parse paid_at timestamp and convert to timezone-aware UTC+7."""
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
        return dt.replace(tzinfo=VN_TZ), False
    return dt.astimezone(VN_TZ), from_utc_z


def validate_csv_schema(reader: csv.DictReader, filename: str) -> None:
    """Blocking check: ensure required CSV columns exist before processing."""
    if not reader.fieldnames:
        raise DataQualityError(f"Schema error: '{filename}' has no header row.")
    actual_cols = {col.strip() for col in reader.fieldnames if col}
    missing = sorted(REQUIRED_CSV_COLUMNS[filename] - actual_cols)
    if missing:
        raise DataQualityError(
            f"Schema drift in '{filename}': missing required columns {missing}"
        )


def load_blacklist(path: Path) -> Set[str]:
    blacklist: Set[str] = set()
    with path.open("r", encoding="utf-8-sig") as fh:
        for line in fh:
            cid = line.strip()
            if cid and not cid.startswith("#"):
                blacklist.add(cid)
    return blacklist


def load_customers(path: Path) -> Tuple[Dict[str, Customer], Counter]:
    customers: Dict[str, Customer] = {}
    dq_stats: Counter = Counter()
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        validate_csv_schema(reader, "customers.csv")
        for row in reader:
            dq_stats["customers_raw_rows"] += 1
            cid = (row.get("customer_id") or "").strip()
            if not cid:
                dq_stats["customers_missing_id"] += 1
                continue
            if cid in customers:
                dq_stats["customers_duplicate_id"] += 1
            customers[cid] = Customer(
                customer_id=cid,
                full_name=normalize_text(row.get("full_name", "")),
                phone=normalize_vn_phone(row.get("phone", "")),
                email=(row.get("email") or "").strip().lower(),
                city=normalize_text(row.get("city", "")),
                tier=normalize_text(row.get("tier", ""), title_case=False).upper(),
                registered_at=(row.get("registered_at") or "").strip(),
            )
    if not customers:
        raise DataQualityError("Blocking DQ check failed: customers.csv has 0 valid rows.")
    dq_stats["customers_unique"] = len(customers)
    return customers, dq_stats


def load_products(path: Path) -> Tuple[Dict[str, Product], Counter]:
    products: Dict[str, Product] = {}
    dq_stats: Counter = Counter()
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        validate_csv_schema(reader, "products.csv")
        for row in reader:
            dq_stats["products_raw_rows"] += 1
            pid = (row.get("product_id") or "").strip()
            if not pid:
                dq_stats["products_missing_id"] += 1
                continue
            if pid in products:
                dq_stats["products_duplicate_id"] += 1
            price = parse_decimal(row.get("unit_price_vnd", ""), clean_currency=True)
            if price is None or price < Decimal("0"):
                dq_stats["products_invalid_price"] += 1
                price = Decimal("0")
            products[pid] = Product(
                product_id=pid,
                sku=(row.get("sku") or "").strip(),
                product_name=normalize_text(row.get("product_name", ""), title_case=False),
                category=normalize_text(row.get("category", "")),
                unit_price_vnd=price,
                is_active=parse_bool(row.get("is_active", "")),
            )
    if not products:
        raise DataQualityError("Blocking DQ check failed: products.csv has 0 valid rows.")
    dq_stats["products_unique"] = len(products)
    return products, dq_stats


def _quarantine_dict(row: Dict[str, str], reason: str) -> Dict[str, str]:
    return {
        "order_id": (row.get("order_id") or "").strip(),
        "customer_id": (row.get("customer_id") or "").strip(),
        "product_id": (row.get("product_id") or "").strip(),
        "quantity": (row.get("quantity") or "").strip(),
        "unit_price": (row.get("unit_price") or "").strip(),
        "discount_pct": (row.get("discount_pct") or "").strip(),
        "order_timestamp": (row.get("order_timestamp") or "").strip(),
        "status": (row.get("status") or "").strip().upper(),
        "channel": (row.get("channel") or "").strip().upper(),
        "coupon_code": (row.get("coupon_code") or "").strip().upper(),
        "reason": reason,
    }


def load_and_deduplicate_orders(
    path: Path, max_order_ts: datetime
) -> Tuple[
    Dict[str, DedupOrder],
    List[Dict[str, str]],
    Dict[str, Tuple[str, str, str]],
    Counter,
]:
    """Stream orders_raw.csv and apply deterministic Last-Write-Wins deduplication.

    Tiebreaker uses (order_timestamp, source_row_no) so re-runs are 100% deterministic.
    Also retains metadata for pre-dedup quarantined order_ids so payment reconciliation
    never misclassifies quarantined orders as unknown orphans.
    """
    deduped: Dict[str, DedupOrder] = {}
    quarantine_rows: List[Dict[str, str]] = []
    pre_dedup_quarantined: Dict[str, Tuple[str, str, str]] = {}
    stats: Counter = Counter()

    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        validate_csv_schema(reader, "orders_raw.csv")
        for row_no, row in enumerate(reader, start=1):
            stats["raw_orders"] += 1
            order_id = (row.get("order_id") or "").strip()
            if not order_id:
                stats["pre_dedup_quarantined"] += 1
                stats["invalid_order_id"] += 1
                quarantine_rows.append(_quarantine_dict(row, "MISSING_ORDER_ID"))
                continue

            ts = parse_order_timestamp(row.get("order_timestamp", ""), max_order_ts)
            if ts is None:
                stats["pre_dedup_quarantined"] += 1
                stats["invalid_or_future_timestamp"] += 1
                q_row = _quarantine_dict(row, "INVALID_OR_FUTURE_TIMESTAMP")
                quarantine_rows.append(q_row)
                pre_dedup_quarantined[order_id] = (
                    q_row["customer_id"],
                    q_row["status"],
                    "INVALID_OR_FUTURE_TIMESTAMP",
                )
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
                source_row_no=row_no,
            )

            existing = deduped.get(order_id)
            if existing is None:
                deduped[order_id] = candidate
            else:
                stats["duplicate_rows_collapsed"] += 1
                if (candidate.order_timestamp, candidate.source_row_no) > (
                    existing.order_timestamp,
                    existing.source_row_no,
                ):
                    if existing.status != candidate.status:
                        stats[f"transition_{existing.status}_TO_{candidate.status}"] += 1
                    deduped[order_id] = candidate

    if stats["raw_orders"] == 0:
        raise DataQualityError("Blocking DQ check failed: orders_raw.csv has 0 rows.")

    stats["unique_orders_after_dedup"] = len(deduped)
    return deduped, quarantine_rows, pre_dedup_quarantined, stats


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

    unit_price = parse_decimal(order.unit_price_raw, clean_currency=True)
    if unit_price is None or unit_price < Decimal("0"):
        return None, "INVALID_UNIT_PRICE"

    discount_pct = parse_decimal(order.discount_pct_raw, clean_currency=False)
    if discount_pct is None:
        return None, "INVALID_DISCOUNT_PCT"
    if discount_pct < Decimal("0") or discount_pct > Decimal("1"):
        return None, "DISCOUNT_OUT_OF_RANGE"

    net_decimal = (Decimal(quantity) * unit_price * (Decimal("1") - discount_pct)).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP
    )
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
            net_amount=int(net_decimal),
        ),
        None,
    )


def validate_and_filter_orders(
    deduped_orders: Dict[str, DedupOrder],
    customers: Dict[str, Customer],
    products: Dict[str, Product],
    blacklist: Set[str],
    quarantine_rows: List[Dict[str, str]],
) -> Tuple[Dict[str, ValidOrder], Dict[str, str], Counter]:
    valid_orders: Dict[str, ValidOrder] = {}
    post_dedup_quarantined: Dict[str, str] = {}
    stats: Counter = Counter()

    for order_id, order in deduped_orders.items():
        valid_order, reason = validate_order(order, customers, products, blacklist)
        if reason is not None:
            stats["post_dedup_quarantined"] += 1
            stats[f"quarantine_{reason}"] += 1
            post_dedup_quarantined[order_id] = reason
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

    return valid_orders, post_dedup_quarantined, stats


def stream_payment_events(
    path: Path,
) -> Tuple[Dict[str, List[PaymentEvent]], List[Dict[str, str]], Counter]:
    """Stream payment_events.jsonl, quarantine corrupt lines, and deduplicate event_ids."""
    success_by_order: Dict[str, List[PaymentEvent]] = defaultdict(list)
    bad_lines: List[Dict[str, str]] = []
    seen_event_ids: Set[str] = set()
    stats: Counter = Counter()

    with path.open("r", encoding="utf-8-sig") as fh:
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
                        "reason": "MALFORMED_JSON",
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
                        "reason": "NON_OBJECT_JSON",
                        "error": "JSON payload is not an object",
                        "raw_line": stripped[:300],
                    }
                )
                continue

            event_id = str(payload.get("event_id") or "").strip()
            if event_id:
                if event_id in seen_event_ids:
                    stats["duplicate_event_ids_skipped"] += 1
                    continue
                seen_event_ids.add(event_id)

            payment_status = str(payload.get("payment_status") or "").strip().upper()
            stats[f"payment_status_{payment_status or 'EMPTY'}"] += 1

            paid_at_utc7, from_utc_z = parse_paid_at_utc7(str(payload.get("paid_at") or ""))
            if from_utc_z:
                stats["utc_z_converted_to_utc7"] += 1

            paid_amount = parse_decimal(
                str(payload.get("paid_amount", "")), clean_currency=True
            )
            if paid_amount is None or paid_amount < Decimal("0"):
                stats["invalid_paid_amount_lines"] += 1
                bad_lines.append(
                    {
                        "line_no": str(line_no),
                        "reason": "INVALID_PAID_AMOUNT",
                        "error": f"Invalid paid_amount: {payload.get('paid_amount')!r}",
                        "raw_line": stripped[:300],
                    }
                )
                continue

            event = PaymentEvent(
                event_id=event_id,
                order_id=str(payload.get("order_id") or "").strip(),
                paid_amount=paid_amount,
                payment_status=payment_status,
                paid_at_utc7=paid_at_utc7,
                gateway=str(payload.get("gateway") or "").strip().upper(),
                raw_note=str(payload.get("raw_note") or "").strip(),
            )

            if payment_status == "SUCCESS" and event.order_id:
                success_by_order[event.order_id].append(event)
            elif payment_status == "SUCCESS" and not event.order_id:
                stats["missing_order_id_payment_lines"] += 1
                bad_lines.append(
                    {
                        "line_no": str(line_no),
                        "reason": "MISSING_ORDER_ID",
                        "error": "SUCCESS payment event has empty order_id",
                        "raw_line": stripped[:300],
                    }
                )

    return success_by_order, bad_lines, stats


def _format_event_metadata(events: List[PaymentEvent]) -> Tuple[str, str, str]:
    sorted_events = sorted(
        events,
        key=lambda ev: (
            ev.paid_at_utc7.isoformat() if ev.paid_at_utc7 else "",
            ev.event_id,
        ),
    )
    return (
        "|".join(ev.event_id for ev in sorted_events),
        "|".join(ev.gateway for ev in sorted_events),
        "|".join(ev.paid_at_utc7.isoformat() if ev.paid_at_utc7 else "" for ev in sorted_events),
    )


def _format_decimal(value: Decimal) -> str:
    if value == value.to_integral_value():
        return str(int(value))
    return format(value.normalize(), "f")


def reconcile_payments(
    valid_orders: Dict[str, ValidOrder],
    deduped_orders: Dict[str, DedupOrder],
    post_dedup_quarantined: Dict[str, str],
    pre_dedup_quarantined: Dict[str, Tuple[str, str, str]],
    success_by_order: Dict[str, List[PaymentEvent]],
) -> Tuple[int, List[Dict[str, str]], Counter, Dict[str, int]]:
    """Reconcile valid PAID orders and all SUCCESS payments, returning revenue, anomalies, and balance."""
    total_net_revenue = 0
    actual_paid_valid_orders = Decimal("0")
    non_paid_or_quarantined_paid = Decimal("0")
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
        actual_paid_valid_orders += total_paid
        event_ids, gateways, paid_times = _format_event_metadata(events)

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
                    "actual_paid_amount": _format_decimal(total_paid),
                    "difference": _format_decimal(diff),
                    "success_event_count": str(event_count),
                    "event_ids": event_ids,
                    "gateways": gateways,
                    "paid_at_utc7": paid_times,
                    "detail": f"Order has {event_count} distinct SUCCESS payment events",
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
                    "actual_paid_amount": _format_decimal(total_paid),
                    "difference": _format_decimal(diff),
                    "success_event_count": str(event_count),
                    "event_ids": event_ids,
                    "gateways": gateways,
                    "paid_at_utc7": paid_times,
                    "detail": (
                        f"Paid {_format_decimal(total_paid)} != "
                        f"expected net_amount {order.net_amount}"
                    ),
                }
            )
        else:
            stats["matched_paid_orders"] += 1

    for order_id, events in success_by_order.items():
        valid_order = valid_orders.get(order_id)
        if valid_order is not None and valid_order.status == "PAID":
            continue

        total_paid = sum((ev.paid_amount for ev in events), Decimal("0"))
        non_paid_or_quarantined_paid += total_paid
        event_ids, gateways, paid_times = _format_event_metadata(events)

        if valid_order is not None:
            anomaly_type = "PAYMENT_FOR_NON_PAID_ORDER"
            customer_id = valid_order.customer_id
            order_status = valid_order.status
            detail = f"SUCCESS payment exists while valid order status is {order_status}"
        elif order_id in deduped_orders:
            dedup_order = deduped_orders[order_id]
            q_reason = post_dedup_quarantined.get(order_id, "QUARANTINED")
            anomaly_type = "PAYMENT_FOR_QUARANTINED_ORDER"
            customer_id = dedup_order.customer_id
            order_status = dedup_order.status
            detail = (
                f"SUCCESS payment exists for quarantined order "
                f"(status={order_status}, reason={q_reason})"
            )
        elif order_id in pre_dedup_quarantined:
            customer_id, order_status, q_reason = pre_dedup_quarantined[order_id]
            anomaly_type = "PAYMENT_FOR_QUARANTINED_ORDER"
            detail = (
                f"SUCCESS payment exists for pre-dedup quarantined order "
                f"(status={order_status}, reason={q_reason})"
            )
        else:
            anomaly_type = "ORPHAN_PAYMENT_UNKNOWN_ORDER"
            customer_id = ""
            order_status = "NOT_IN_ORDERS"
            detail = "SUCCESS payment exists for order_id absent from orders_raw.csv"

        stats[f"anomaly_{anomaly_type}"] += 1
        anomalies.append(
            {
                "anomaly_type": anomaly_type,
                "order_id": order_id,
                "customer_id": customer_id,
                "order_status": order_status,
                "expected_net_amount": "0",
                "actual_paid_amount": _format_decimal(total_paid),
                "difference": _format_decimal(total_paid),
                "success_event_count": str(len(events)),
                "event_ids": event_ids,
                "gateways": gateways,
                "paid_at_utc7": paid_times,
                "detail": detail,
            }
        )

    total_success_paid = actual_paid_valid_orders + non_paid_or_quarantined_paid
    financial_balance = {
        "expected_valid_paid_revenue_vnd": total_net_revenue,
        "actual_paid_valid_orders_vnd": int(actual_paid_valid_orders),
        "variance_valid_paid_orders_vnd": int(
            actual_paid_valid_orders - Decimal(total_net_revenue)
        ),
        "non_paid_or_quarantined_or_orphan_paid_vnd": int(non_paid_or_quarantined_paid),
        "total_success_payment_amount_vnd": int(total_success_paid),
    }
    return total_net_revenue, anomalies, stats, financial_balance


def atomic_write_csv(
    path: Path, fieldnames: List[str], rows: Iterable[Dict[str, str]]
) -> None:
    """Write CSV via temp file + os.replace so failed runs never leave partial files."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=f".{path.stem}_", suffix=".tmp"
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        os.replace(str(tmp_path), str(path))
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    """Write JSON atomically via temp file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=f".{path.stem}_", suffix=".tmp"
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(str(tmp_path), str(path))
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def compute_deterministic_checksum(
    summary_core: Dict[str, Any],
    anomalies: List[Dict[str, str]],
    quarantine_orders: List[Dict[str, str]],
    quarantine_payments: List[Dict[str, str]],
) -> str:
    """Compute SHA-256 across canonical outputs (excluding wall-clock timing) to verify idempotency."""
    hasher = hashlib.sha256()
    canonical = {
        "summary": summary_core,
        "anomalies": anomalies,
        "quarantine_orders": quarantine_orders,
        "quarantine_payments": quarantine_payments,
    }
    hasher.update(
        json.dumps(canonical, sort_keys=True, ensure_ascii=False).encode("utf-8")
    )
    return hasher.hexdigest()


def resolve_raw_dir(cli_raw_dir: Optional[str]) -> Path:
    if cli_raw_dir:
        return Path(cli_raw_dir).resolve()
    candidates = [
        Path.cwd() / "raw_data",
        Path(__file__).resolve().parent / "raw_data",
        Path(__file__).resolve().parents[2] / "raw_data",
    ]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return candidates[0]


def run_pipeline(
    raw_dir: Path,
    output_dir: Path,
    max_order_timestamp: str = DEFAULT_MAX_ORDER_TIMESTAMP,
) -> Dict[str, Any]:
    start_time = time.perf_counter()
    cutoff_ts = parse_cutoff_timestamp(max_order_timestamp)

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
    customers, customer_dq = load_customers(raw_dir / "customers.csv")
    products, product_dq = load_products(raw_dir / "products.csv")

    deduped_orders, quarantine_rows, pre_dedup_quarantined, dedup_stats = (
        load_and_deduplicate_orders(raw_dir / "orders_raw.csv", cutoff_ts)
    )
    valid_orders, post_dedup_quarantined, validation_stats = validate_and_filter_orders(
        deduped_orders, customers, products, blacklist, quarantine_rows
    )
    success_by_order, bad_json_lines, payment_stats = stream_payment_events(
        raw_dir / "payment_events.jsonl"
    )

    total_net_revenue, anomalies, recon_stats, financial_balance = reconcile_payments(
        valid_orders,
        deduped_orders,
        post_dedup_quarantined,
        pre_dedup_quarantined,
        success_by_order,
    )

    # Deterministic sorting ensures byte-for-byte identical outputs across runs.
    anomalies.sort(key=lambda row: (row["anomaly_type"], row["order_id"]))
    quarantine_rows.sort(
        key=lambda row: (row["reason"], row["order_id"], row["order_timestamp"])
    )
    bad_json_lines.sort(key=lambda row: int(row["line_no"]))

    row_conservation_ok = (
        dedup_stats["raw_orders"]
        == dedup_stats["pre_dedup_quarantined"]
        + dedup_stats["duplicate_rows_collapsed"]
        + dedup_stats["unique_orders_after_dedup"]
        and dedup_stats["unique_orders_after_dedup"]
        == validation_stats["valid_orders"] + validation_stats["post_dedup_quarantined"]
    )
    paid_conservation_ok = (
        recon_stats["valid_paid_orders"]
        == recon_stats["matched_paid_orders"]
        + recon_stats["anomaly_MISSING_PAYMENT"]
        + recon_stats["anomaly_DOUBLE_CHARGE"]
        + recon_stats["anomaly_AMOUNT_MISMATCH"]
    )

    summary_core: Dict[str, Any] = {
        "max_order_timestamp_utc7": cutoff_ts.isoformat(),
        "total_net_revenue_vnd": total_net_revenue,
        "blacklist_count": len(blacklist),
        "data_quality": {
            "customers": dict(sorted(customer_dq.items())),
            "products": dict(sorted(product_dq.items())),
            "row_conservation_ok": row_conservation_ok,
            "paid_reconciliation_conservation_ok": paid_conservation_ok,
        },
        "deduplication": dict(sorted(dedup_stats.items())),
        "validation": dict(sorted(validation_stats.items())),
        "payment_events": dict(sorted(payment_stats.items())),
        "reconciliation": dict(sorted(recon_stats.items())),
        "financial_balance_vnd": financial_balance,
    }
    checksum = compute_deterministic_checksum(
        summary_core, anomalies, quarantine_rows, bad_json_lines
    )

    anomalies_path = output_dir / "anomalies_report.csv"
    quarantine_path = output_dir / "quarantine_orders.csv"
    bad_json_path = output_dir / "quarantine_payment_events.csv"
    summary_path = output_dir / "summary_report.json"

    atomic_write_csv(anomalies_path, ANOMALY_FIELDNAMES, anomalies)
    atomic_write_csv(quarantine_path, QUARANTINE_ORDER_FIELDNAMES, quarantine_rows)
    atomic_write_csv(bad_json_path, QUARANTINE_PAYMENT_FIELDNAMES, bad_json_lines)

    elapsed_seconds = round(time.perf_counter() - start_time, 4)
    summary: Dict[str, Any] = {
        "execution_time_seconds": elapsed_seconds,
        "deterministic_checksum_sha256": checksum,
        **summary_core,
        "output_files": {
            "anomalies_report": str(anomalies_path),
            "quarantine_orders": str(quarantine_path),
            "quarantine_payment_events": str(bad_json_path),
        },
    }
    atomic_write_json(summary_path, summary)

    LOGGER.info(
        "Revenue: %s VND | Anomalies: %d | Quarantined orders: %d | Checksum: %s | Elapsed: %.4fs",
        f"{total_net_revenue:,}",
        len(anomalies),
        len(quarantine_rows),
        checksum[:12],
        elapsed_seconds,
    )
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Idempotent GlobalMart raw_data ETL and payment reconciliation."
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
    parser.add_argument(
        "--max-order-timestamp",
        default=DEFAULT_MAX_ORDER_TIMESTAMP,
        help="Cutoff timestamp (ISO-8601) above which order_timestamp is quarantined.",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    raw_dir = resolve_raw_dir(args.raw_dir)
    output_dir = Path(args.output_dir).resolve()
    run_pipeline(raw_dir, output_dir, max_order_timestamp=args.max_order_timestamp)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
