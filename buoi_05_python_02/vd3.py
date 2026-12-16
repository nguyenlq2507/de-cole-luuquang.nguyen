# Mỗi dòng: [0] mã_sp | [1] tên_sp | [2] tồn_kho | [3] đơn_giá
inventory = [
    ['SP01', 'Chuot',    15, 250000],
    ['SP02', 'Ban phim',  0, 600000],
    ['SP03', 'Man hinh',  4, 3500000],
    ['SP04', 'Tai nghe', 20, 400000],
]

# ------------------------------------------------------------------

out_of_stock = []
total = 0
best_name = "" 
best_val = 0

for col in inventory:
    if col[2] <= 0: 
        out_of_stock.append(col[0])

    total_row = (col[2] * col[3])
    total += total_row

    if total_row > best_val:
        best_val = total_row
        best_name = col[1]

print('Hết hàng:', out_of_stock)
print(f'Tổng tồn: {total:,} VND')
print(f'Lớn nhất: {best_name} ({best_val:,} VND)')

