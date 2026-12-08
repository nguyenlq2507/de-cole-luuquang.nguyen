"""Unit and idempotency tests for etl_with_skill.py."""

from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from etl_with_skill import DataQualityError, run_pipeline


def _write_sample_dataset(raw_dir: Path) -> None:
    raw_dir.mkdir(parents=True, exist_ok=True)
    (raw_dir / "blacklist_customers.txt").write_text(
        "# Blacklisted accounts\nCUS-BLK\n\n", encoding="utf-8-sig"
    )
    (raw_dir / "customers.csv").write_text(
        "\n".join(
            [
                "customer_id,full_name,phone,email,city,tier,registered_at",
                "CUS-001, nguyen van a ,84901234567,A@EXAMPLE.COM,ho chi minh,gold,2026-01-01",
                "CUS-002,tran thi b,0912345678,b@example.com,ha noi,silver,2026-01-02",
                "CUS-BLK,blacklisted user,0988888888,blk@example.com,da nang,bronze,2026-01-03",
            ]
        )
        + "\n",
        encoding="utf-8-sig",
    )
    (raw_dir / "products.csv").write_text(
        "\n".join(
            [
                "product_id,sku,product_name,category,unit_price_vnd,is_active",
                'PRD-001,SKU-1,Laptop,"electronics",1000000,true',
                'PRD-002,SKU-2,Mouse,"accessories","200,000",true',
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (raw_dir / "orders_raw.csv").write_text(
        "\n".join(
            [
                "order_id,customer_id,product_id,quantity,unit_price,discount_pct,order_timestamp,status,channel,coupon_code",
                # ORD-1: exact match (2 * 1,000,000 * 0.9 = 1,800,000)
                'ORD-1,CUS-001,PRD-001,2,"1,000,000",0.1,2026-02-01 10:00:00,PAID,WEB,VIP10',
                # ORD-2: dedup PENDING -> PAID via UTC Z (16:00+07:00 > 12:00+07:00), MISSING_PAYMENT
                "ORD-2,CUS-001,PRD-002,1,200000,0,2026-02-01 12:00:00,PENDING,WEB,",
                "ORD-2,CUS-001,PRD-002,1,200000,0,2026-02-01T09:00:00Z,PAID,WEB,",
                # ORD-3: dedup PAID -> CANCELLED (same timestamp tiebreaker: later row wins!), has payment -> PAYMENT_FOR_NON_PAID_ORDER
                "ORD-3,CUS-002,PRD-002,1,200000,0,2026-02-02 10:00:00,PAID,SHOPEE,",
                "ORD-3,CUS-002,PRD-002,1,200000,0,2026-02-02 10:00:00,CANCELLED,SHOPEE,",
                # ORD-4: DOUBLE_CHARGE (2 distinct event_ids)
                "ORD-4,CUS-002,PRD-002,1,200000,0,2026-02-03 10:00:00,PAID,WEB,",
                # ORD-5: AMOUNT_MISMATCH + duplicate webhook retry (same event_id PAY-5A twice)
                "ORD-5,CUS-001,PRD-002,2,200000,0,2026-02-04 10:00:00,PAID,WEB,",
                # ORD-BLK: blacklisted customer with payment -> PAYMENT_FOR_QUARANTINED_ORDER
                "ORD-BLK,CUS-BLK,PRD-001,1,1000000,0,2026-02-05 10:00:00,PAID,WEB,",
                # ORD-BAD-TS: invalid date (pre-dedup quarantine) with payment -> PAYMENT_FOR_QUARANTINED_ORDER
                "ORD-BAD-TS,CUS-001,PRD-001,1,1000000,0,2026-02-30 10:00:00,PAID,WEB,",
                # ORD-NAN: NaN discount_pct must be quarantined cleanly, never crash
                "ORD-NAN,CUS-001,PRD-001,1,1000000,NaN,2026-02-06 10:00:00,PAID,WEB,",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    payment_lines = [
        json.dumps(
            {
                "event_id": "PAY-1",
                "order_id": "ORD-1",
                "paid_amount": 1800000,
                "payment_status": "SUCCESS",
                "paid_at": "2026-02-01T03:05:00Z",
                "gateway": "vnpay",
            }
        ),
        json.dumps(
            {
                "event_id": "PAY-3",
                "order_id": "ORD-3",
                "paid_amount": 200000,
                "payment_status": "SUCCESS",
                "paid_at": "2026-02-02T10:01:00+07:00",
                "gateway": "momo",
            }
        ),
        json.dumps(
            {
                "event_id": "PAY-4A",
                "order_id": "ORD-4",
                "paid_amount": 200000,
                "payment_status": "SUCCESS",
                "paid_at": "2026-02-03T10:01:00+07:00",
                "gateway": "stripe_card",
            }
        ),
        json.dumps(
            {
                "event_id": "PAY-4B",
                "order_id": "ORD-4",
                "paid_amount": 200000,
                "payment_status": "SUCCESS",
                "paid_at": "2026-02-03T10:01:05+07:00",
                "gateway": "stripe_card",
            }
        ),
        # Duplicate webhook retry (identical event_id PAY-5A) -> must NOT count as DOUBLE_CHARGE
        json.dumps(
            {
                "event_id": "PAY-5A",
                "order_id": "ORD-5",
                "paid_amount": 350000,
                "payment_status": "SUCCESS",
                "paid_at": "2026-02-04T10:01:00+07:00",
                "gateway": "zalopay",
            }
        ),
        json.dumps(
            {
                "event_id": "PAY-5A",
                "order_id": "ORD-5",
                "paid_amount": 350000,
                "payment_status": "SUCCESS",
                "paid_at": "2026-02-04T10:01:00+07:00",
                "gateway": "zalopay",
            }
        ),
        json.dumps(
            {
                "event_id": "PAY-BLK",
                "order_id": "ORD-BLK",
                "paid_amount": 1000000,
                "payment_status": "SUCCESS",
                "paid_at": "2026-02-05T10:01:00+07:00",
                "gateway": "vnpay",
            }
        ),
        json.dumps(
            {
                "event_id": "PAY-BADTS",
                "order_id": "ORD-BAD-TS",
                "paid_amount": 1000000,
                "payment_status": "SUCCESS",
                "paid_at": "2026-02-05T10:02:00+07:00",
                "gateway": "vnpay",
            }
        ),
        json.dumps(
            {
                "event_id": "PAY-ORPHAN",
                "order_id": "ORD-999",
                "paid_amount": 50000,
                "payment_status": "SUCCESS",
                "paid_at": "2026-02-06T10:00:00+07:00",
                "gateway": "momo",
            }
        ),
        '{"event_id": "PAY-CORRUPT", "paid_amount": CORRUPTED_BYTES',
        json.dumps(
            {
                "event_id": "PAY-NEG",
                "order_id": "ORD-1",
                "paid_amount": -100,
                "payment_status": "SUCCESS",
                "paid_at": "2026-02-01T10:00:00+07:00",
                "gateway": "momo",
            }
        ),
    ]
    (raw_dir / "payment_events.jsonl").write_text(
        "\n".join(payment_lines) + "\n", encoding="utf-8"
    )


class TestEtlWithSkill(unittest.TestCase):
    def test_end_to_end_reconciliation_and_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw_dir = root / "raw_data"
            out1 = root / "out1"
            out2 = root / "out2"
            _write_sample_dataset(raw_dir)

            summary1 = run_pipeline(raw_dir, out1)
            summary2 = run_pipeline(raw_dir, out2)

            # Valid PAID orders: ORD-1 (1,800,000) + ORD-2 (200,000) + ORD-4 (200,000) + ORD-5 (400,000)
            self.assertEqual(summary1["total_net_revenue_vnd"], 2600000)
            self.assertEqual(summary1["total_net_revenue_vnd"], summary2["total_net_revenue_vnd"])
            self.assertEqual(
                summary1["deterministic_checksum_sha256"],
                summary2["deterministic_checksum_sha256"],
            )
            self.assertTrue(summary1["data_quality"]["row_conservation_ok"])
            self.assertTrue(summary1["data_quality"]["paid_reconciliation_conservation_ok"])

            # Verify duplicate event_id PAY-5A did not trigger DOUBLE_CHARGE
            self.assertEqual(summary1["payment_events"]["duplicate_event_ids_skipped"], 1)
            self.assertEqual(summary1["reconciliation"]["anomaly_AMOUNT_MISMATCH"], 1)
            self.assertEqual(summary1["reconciliation"]["anomaly_DOUBLE_CHARGE"], 1)
            self.assertEqual(summary1["reconciliation"]["anomaly_MISSING_PAYMENT"], 1)
            self.assertEqual(summary1["reconciliation"]["anomaly_PAYMENT_FOR_NON_PAID_ORDER"], 1)
            self.assertEqual(
                summary1["reconciliation"]["anomaly_PAYMENT_FOR_QUARANTINED_ORDER"], 2
            )
            self.assertEqual(
                summary1["reconciliation"]["anomaly_ORPHAN_PAYMENT_UNKNOWN_ORDER"], 1
            )

            # Byte-for-byte identical CSV outputs across re-runs
            for fname in (
                "anomalies_report.csv",
                "quarantine_orders.csv",
                "quarantine_payment_events.csv",
            ):
                self.assertEqual(
                    (out1 / fname).read_bytes(),
                    (out2 / fname).read_bytes(),
                    f"{fname} was not byte-identical across runs",
                )

            with (out1 / "quarantine_orders.csv").open("r", encoding="utf-8") as fh:
                reasons = {row["order_id"]: row["reason"] for row in csv.DictReader(fh)}
            self.assertEqual(reasons["ORD-BLK"], "BLACKLISTED_CUSTOMER")
            self.assertEqual(reasons["ORD-BAD-TS"], "INVALID_OR_FUTURE_TIMESTAMP")
            self.assertEqual(reasons["ORD-NAN"], "INVALID_DISCOUNT_PCT")

            with (out1 / "quarantine_payment_events.csv").open("r", encoding="utf-8") as fh:
                bad_reasons = {row["reason"] for row in csv.DictReader(fh)}
            self.assertEqual(bad_reasons, {"MALFORMED_JSON", "INVALID_PAID_AMOUNT"})

    def test_schema_drift_blocks_early(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw_dir = root / "raw_data"
            _write_sample_dataset(raw_dir)
            # Break orders_raw.csv schema by removing required column discount_pct
            (raw_dir / "orders_raw.csv").write_text(
                "order_id,customer_id,product_id,quantity,unit_price\nORD-1,CUS-001,PRD-001,1,100\n",
                encoding="utf-8",
            )
            with self.assertRaises(DataQualityError):
                run_pipeline(raw_dir, root / "out")


if __name__ == "__main__":
    unittest.main()
