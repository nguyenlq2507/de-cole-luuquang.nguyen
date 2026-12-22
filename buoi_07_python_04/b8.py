from pathlib import Path
import pandas as pd

BASE_DIR = Path(__file__).resolve().parent
path = BASE_DIR / "content" / "orders_raw.csv"

orders = pd.read_csv(path)

paid_count = (orders["status"] == "PAID").sum()

mem_bytes = orders.memory_usage(deep=True).sum()
mem_kb = mem_bytes / 1024
mem_mb = mem_bytes / (1024 * 1024)

print(f"Số dòng PAID: {paid_count}")
print(f"RAM: {mem_bytes} bytes ({mem_kb:.2f} KB / {mem_mb:.2f} MB)")