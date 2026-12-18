orders_dict = [
  {'oid':'O1','ts':'08:00','cid':'C1','active':'true', 'status':'PAID',     'price':'1,000,000 VND','qty':2,'disc':0.10},
  {'oid':'O1','ts':'08:05','cid':'C1','active':'true', 'status':'CANCELLED','price':'1,000,000 VND','qty':2,'disc':0.10},
  {'oid':'O2','ts':'08:01','cid':'C2','active':'false','status':'PAID',     'price':'500,000',      'qty':1,'disc':0.00},
  {'oid':'O3','ts':'08:02','cid':'C3','active':'true', 'status':'PAID',     'price':'400000 VND',   'qty':0,'disc':0.05},
  {'oid':'O4','ts':'08:03','cid':'C4','active':'true', 'status':'PAID',     'price':'500,000',      'qty':1,'disc':15.0},
  {'oid':'O5','ts':'08:04','cid':'C9','active':'true', 'status':'PAID',     'price':'300,000 VND',  'qty':1,'disc':0.00},
  {'oid':'O6','ts':'08:06','cid':'C5','active':'true', 'status':'PAID',     'price':' 500,000 VND ','qty':2,'disc':0.10},
]
blacklist = ['C9']   # Quy mô kiểm thử mở rộng: N = 50.000 đơn, B = 10.000 phần tử chặn


latest_orders = {}
set_blacklist = set(blacklist)

for row in orders_dict:
  oid = row['oid']
  if not oid in latest_orders:
    latest_orders[oid] = row
  elif oid in latest_orders:
    if row['ts'] >= latest_orders[oid]['ts']:
      latest_orders[oid] = row
    else:
      continue

valid_orders = []
total_revenue = 0
rejected = {
    'blacklist': 0,
    'inactive': 0,
    'invalid_boundary': 0
}

for row2 in latest_orders.values():
  is_active = row2['active'].strip().lower() == 'true'
  is_status = row2['status'].strip().upper() == 'PAID'
  cid = row2['cid']
  qty = row2['qty']
  disc = row2['disc']

  if cid in set_blacklist:
    rejected['blacklist'] += 1
    continue
  if not is_status:
    continue
  if not is_active:
    rejected['inactive'] += 1
    continue
  if qty <= 0 or not (0 <= disc <= 1):
    rejected['invalid_boundary'] += 1
    continue

  is_price = row2['price'].replace(',', '').replace('VND', '').strip()
  if is_price.isdigit():
      price = int(is_price)
      revenue = round(qty * price * (1 - disc))
      valid_orders.append([row2['oid'], price, qty, disc, revenue])
      total_revenue += revenue
  else:
      print('giá tiền không hợp lệ')


print(f'{len(valid_orders)} : đơn hợp lệ | Doanh thu: {total_revenue:,} VND')
print('Thống kê đơn bị loại:', rejected)

