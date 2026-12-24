# %% Bước 0
import os
import time
import tracemalloc
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import pandas as pd

current_dir = os.path.dirname(__file__)
data_dir = os.path.join(current_dir, "raw_data")

path_customers = os.path.join(data_dir, "customers.csv")
path_products = os.path.join(data_dir, "products.csv")
path_orders = os.path.join(data_dir, "orders_raw.csv")

print(os.path.exists(path_customers))
print(os.path.exists(path_products))
print(os.path.exists(path_orders))

output_dir = os.path.join(current_dir, "output")
os.makedirs(output_dir, exist_ok=True)

# dtype=str: đọc mọi cột thành chuỗi, sau đó mình tự ép kiểu ??
df_customers = pd.read_csv(path_customers, dtype=str)
df_products = pd.read_csv(path_products, dtype=str)
df_orders = pd.read_csv(path_orders, dtype=str)

print(df_customers.shape)
print(df_products.shape)
print(df_orders.shape)

print(df_customers.head(3))
print(df_products.head(3))
print(df_orders.head(3))


# %% Phần 1
# Ngày lớn nhất được chấp nhận (utc=True để so sánh được với cột ngày)
MAX_VALID_DATE = pd.Timestamp("2026-12-31 23:59:59", tz="UTC")


# Đổi chuỗi sang Decimal, chuỗi lỗi thì trả về None
def to_decimal(text):
    try:
        value = Decimal(str(text).strip())
    except InvalidOperation:
        return None
    if not value.is_finite():  # loại "nan", "inf"
        return None
    return value


# Tính tiền 1 đơn
def calc_amount(quantity, unit_price, discount):
    amount = Decimal(quantity) * Decimal(unit_price) * (Decimal("1") - discount)
    amount = amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return int(amount)


ket_qua = {}
loi = {}  # đếm số đơn bị loại theo từng lý do

# [1] bấm giờ bắt đầu
start_1 = time.perf_counter()

# [2] tạo bản sao
customers = df_customers.copy()
products = df_products.copy()
orders = df_orders.copy()

# [3] chuẩn hóa chuỗi
for col in ["order_id", "customer_id", "product_id"]:
    orders[col] = orders[col].astype(str).str.strip()

customers["customer_id"] = customers["customer_id"].astype(str).str.strip()
products["product_id"] = products["product_id"].astype(str).str.strip()

orders["status"] = orders["status"].astype(str).str.strip().str.lower()
customers["city"] = customers["city"].astype(str).str.strip().str.title()
products["category"] = products["category"].astype(str).str.strip().str.title()

# [4] đổi về giá trị chuẩn
status_map = {"canceled": "cancelled"}
orders["status"] = orders["status"].replace(status_map).str.upper()

city_map = {
    "Hcm": "TP HCM",
    "Tp Hcm": "TP HCM",
    "Tp. Hcm": "TP HCM",
    "Ho Chi Minh": "TP HCM",
    "Hn": "Ha Noi",
}
customers["city"] = customers["city"].replace(city_map)

# [5] xóa đơn trùng
so_dong_truoc = len(orders)
orders = orders.drop_duplicates(subset=["order_id"], keep="first")
loi["trung_order_id"] = so_dong_truoc - len(orders)

# [6] bỏ dấu phẩy và chữ VND
for col in ["quantity", "unit_price"]:
    orders[col] = orders[col].astype(str).str.replace(",", "", regex=False)
    orders[col] = orders[col].str.replace("VND", "", regex=False).str.strip()

# [7] ép sang số
for col in ["quantity", "unit_price"]:
    orders[col] = pd.to_numeric(orders[col], errors="coerce")

orders["discount_pct"] = orders["discount_pct"].apply(to_decimal)

# [8] ép sang ngày giờ
orders["order_timestamp"] = pd.to_datetime(
    orders["order_timestamp"], errors="coerce", format="mixed", utc=True
)

# Loại đơn lỗi: ngày
date_ok = orders["order_timestamp"].notna() & (orders["order_timestamp"] <= MAX_VALID_DATE)
loi["ngay_loi"] = int((~date_ok).sum())
orders = orders[date_ok]

# Loại đơn lỗi: số lượng
quantity_ok = orders["quantity"] > 0
loi["so_luong_loi"] = int((~quantity_ok).sum())
orders = orders[quantity_ok]

# Loại đơn lỗi: đơn giá
price_ok = orders["unit_price"] > 0
loi["don_gia_loi"] = int((~price_ok).sum())
orders = orders[price_ok]

# Loại đơn lỗi: chiết khấu phải từ 0 đến 1
discount_ok = orders["discount_pct"].apply(
    lambda d: d is not None and not pd.isna(d) and 0 <= d <= 1
)
loi["chiet_khau_loi"] = int((~discount_ok).sum())
orders = orders[discount_ok].copy()

# Số lượng và tiền là số nguyên
orders["quantity"] = orders["quantity"].astype("int64")
orders["unit_price"] = orders["unit_price"].astype("int64")

# [9] ghép bảng
so_dong_truoc = len(orders)
df_merged = orders.merge(customers, on="customer_id", how="inner")
df_merged = df_merged.merge(products, on="product_id", how="inner")
loi["don_mo_coi"] = so_dong_truoc - len(df_merged)

# Tính tiền từng đơn
amounts = []
for quantity, unit_price, discount in zip(
    df_merged["quantity"], df_merged["unit_price"], df_merged["discount_pct"]
):
    amounts.append(calc_amount(quantity, unit_price, discount))
df_merged["total_amount"] = pd.Series(amounts, index=df_merged.index, dtype="int64")

# [10] đếm đơn và tính tổng doanh thu đơn PAID
so_don = df_merged["order_id"].nunique()
tong_tien_paid = df_merged[df_merged["status"] == "PAID"]["total_amount"].sum()

# [1] kết thúc bấm giờ
end_1 = time.perf_counter()

ket_qua["phan_1_ms"] = (end_1 - start_1) * 1000
ket_qua["so_don_sach"] = int(so_don)
ket_qua["tong_tien_paid_vnd"] = int(tong_tien_paid)

print("Trạng thái:", df_merged["status"].unique())
print("Thành phố:", df_merged["city"].unique())
print("Đơn bị loại:", loi)
print(f"Số đơn sạch: {so_don:,}")
print(f"Doanh thu PAID: {tong_tien_paid:,} VND")
print(f"Phần 1: {ket_qua['phan_1_ms']:.2f} ms")


# %% Phần 2
# [1] bắt đầu theo dõi RAM
tracemalloc.start()
start_2 = time.perf_counter()

df_paid = df_merged[df_merged["status"] == "PAID"]

# [4] Top-10 đơn lớn nhất
top_10_orders = df_paid.sort_values(
    by=["total_amount", "order_id"],
    ascending=[False, True]
).head(10)

# [5] cộng dồn theo sản phẩm
doanh_thu = {}
so_luong = {}

for product_id, qty, amount in zip(df_paid["product_id"], df_paid["quantity"], df_paid["total_amount"]):
    doanh_thu[product_id] = doanh_thu.get(product_id, 0) + amount
    so_luong[product_id] = so_luong.get(product_id, 0) + qty

rows = []
for product_id in doanh_thu:
    row = {
        "product_id": product_id,
        "doanh_thu": doanh_thu[product_id],
        "so_luong": so_luong[product_id]
    }
    rows.append(row)

df_products_rank = pd.DataFrame(rows)

# [4] xếp hạng sản phẩm theo nhiều tiêu chí
df_products_rank = df_products_rank.sort_values(
    by=["doanh_thu", "so_luong", "product_id"],
    ascending=[False, False, True]
)

# [2] lấy đỉnh RAM, đổi ra KB   [3] tắt theo dõi
end_2 = time.perf_counter()
peak_kb = tracemalloc.get_traced_memory()[1] / 1024
tracemalloc.stop()

# Định dạng tiền chỉ trên bản dùng để in, dữ liệu gốc vẫn là số nguyên
orders_show = top_10_orders[["order_id", "customer_id", "product_id", "total_amount"]].copy()
orders_show["total_amount"] = orders_show["total_amount"].map("{:,} VND".format)

products_show = df_products_rank.head(10).copy()
products_show["doanh_thu"] = products_show["doanh_thu"].map("{:,} VND".format)

# [6] in bảng, ẩn cột số thứ tự
print(orders_show.to_string(index=False))
print(products_show.to_string(index=False))

ket_qua["phan_2_ms"] = (end_2 - start_2) * 1000
ket_qua["phan_2_peak_kb"] = peak_kb

print(f"Phần 2: {ket_qua['phan_2_ms']:.2f} ms | Peak RAM: {peak_kb:,.1f} KB")

# %%
