import time
from pathlib import Path
import pandas as pd

start = time.perf_counter()

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "content"

orders = pd.read_csv(DATA_DIR / "orders_raw.csv")
print("Tổng dòng:", len(orders))

unique_orders = orders['order_id'].nunique()       # n unique = số giá trị khác nhau. vd: đơn = O1, O2, O1, O3 thì nunique() = 3
print("Số đơn hàng duy nhất:", unique_orders)

# chỉ đếm các bản sao trùng, 
# ko tính cái xuất hiện đầu tiên. 
# nếu muốn tính cả thì sửa thành: .duplicated(keep=False)
is_dup = orders['order_id'].duplicated()           # duplicated trả về true/false. True là đã xuất hiện ở trc r. vd: O1, O2, O1, O3, O1 thì trả ra F, F, T, F, T
dup_rows = is_dup.sum()
print("Số dòng bị trùng mã:", dup_rows)

end = time.perf_counter()
print(f'Thời gian: {end - start:.4f} giây')