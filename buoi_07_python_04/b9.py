import json
import pandas as pd
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
path = BASE_DIR / "content" / "payment_events.jsonl"

records = []
error_count = 0

with open(path, 'r', encoding='utf-8') as f:
    for line in f:
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            error_count += 1

print("Hợp lệ:", len(records))
print("Lỗi:", error_count)

df = pd.DataFrame(records)

print(df['gateway'].value_counts())

dt = pd.to_datetime(df['paid_at'], format='ISO8601', utc=True)
dt = dt.dt.tz_convert('Asia/Ho_Chi_Minh')
df['day'] = dt.dt.strftime('%Y-%m-%d')

daily = df.groupby('day')['paid_amount'].sum()
print("Số ngày:", len(daily))

print("Ngày cao nhất:", daily.idxmax(), "-", daily.max())


ram_bytes = df.memory_usage(deep=True).sum()
print(f"RAM: {ram_bytes / 1024 / 1024:.2f} MB ({ram_bytes / 1024:.2f} KB)")