import json
from collections import Counter
from datetime import datetime, timezone, timedelta

VN_TZ = timezone(timedelta(hours=7))
events = [
  '{"gateway":"MOMO","amount":200000,"paid_at":"2026-02-23T10:00:00+07:00"}',
  '{"gateway":"VNPAY","amount":300000,"paid_at":"2026-02-23T22:00:00Z"}',
  '{"gateway":"MOMO","amount":100000,"paid_at":"2026-02-24T08:00:00+07:00"}',
  '{"gateway":"MOMO","amount":400000,"paid_at":"2026-02-24T09:00:00+07:00"}',
]

gateway_counts = Counter()
daily_totals = Counter()

for raw in events:
    tx = json.loads(raw)

    gateway_counts[tx["gateway"]] += 1

    paid_at_vn = datetime.fromisoformat(tx["paid_at"]).astimezone(VN_TZ)
    day_key = paid_at_vn.strftime("%Y-%m-%d")

    daily_totals[day_key] += tx["amount"]

print("Theo cổng:", dict(gateway_counts))
print("Theo ngày:", dict(daily_totals))