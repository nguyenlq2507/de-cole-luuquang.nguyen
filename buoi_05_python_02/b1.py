order = [
  ['O1', 'true',  'PAID',      ' 1,000,000 VND ', 2, 0.10],
  ['O2', 'false', 'PAID',      '500,000',         1, 0.00],
  ['O3', 'true',  'CANCELLED', '400000 VND',      3, 0.05],
]

valid_orders = []
total_revenue = 0

for order_id, active, status, paid, amt, disc in order:
  is_active = active.strip().lower() == 'true'
  is_status = status.strip().upper() == 'PAID'
  is_paid   = paid.replace(',', '').replace('VND', '').strip()

  if not (is_active and is_status):
    continue
  if amt <= 0 or not (0 <= disc <= 1):
    continue
  if is_paid.isdigit():
    price = int(is_paid)
    revenue = round(amt * price * (1 - disc))
    valid_orders.append([order_id, price, amt, disc, revenue])
    total_revenue += revenue
  else:
    print('giá tiền không hợp lệ')

print('valid_orders =', valid_orders)
print(f'Tổng doanh thu: {total_revenue:,} VND ({len(valid_orders)}/{len(order)} đơn)')
