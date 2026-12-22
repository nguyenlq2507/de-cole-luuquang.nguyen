import time
from pathlib import Path
import pandas as pd

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "content"

orders = pd.read_csv(DATA_DIR / "orders_raw.csv")
products = pd.read_csv(DATA_DIR / "products.csv")

print(len(orders), len(products))  

start = time.perf_counter()

products_clean = products[["product_id", "category"]].copy()
products_clean["category"] = (products_clean["category"].str.strip().str.title())

merged = orders[["product_id"]].merge(products_clean, on="product_id", how="left")

top3 = merged["category"].value_counts().head(3)

elapsed = time.perf_counter() - start

formatted_top3 = ", ".join(f"{cat}: {cnt}" for cat, cnt in top3.items())
print(f"Top 3 danh mục: {formatted_top3}; thời gian chạy: {elapsed:.4f}s")