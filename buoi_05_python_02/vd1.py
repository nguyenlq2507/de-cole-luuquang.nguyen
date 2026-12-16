order_id      = 'ORD-01'
is_active_raw = ' false '
status_raw    = ' paid '
price_raw     = ' 1,250,000 VND '
qty           = 2
disc          = 0.15

# ----------------------------------------------------------

is_active = is_active_raw.strip().lower() == 'true'
is_paid = status_raw.strip().upper() == 'PAID'

if not is_active:
    print('LOAI: sản phẩm ngừng hoạt động')
elif not is_paid:
    print('LOAI: đơn chưa thanh toán')
elif qty <= 0 or not (0 <= disc <= 1):
    print('LOAI: sai số lượng hoặc chiết khấu')
else:
    clean_p = price_raw.replace(',', '').replace('VND', '').strip()
    if clean_p.isdigit():
        price = int(clean_p)
        revenue = round(qty * price * (1 - disc))
        print(f'HOP LE: {order_id} | {revenue:,} VND')
    else:
        print('LOAI: giá tiền không hợp lệ')