amounts = [150000, -50000, 300000, 0, 450000, 9999999, 200000]
limit   = 5000000   # Ngưỡng cảnh báo giao dịch bất thường

# ----------------------------------------------------------------

total = 0
i = 0 

while i < len(amounts):
    if amounts[i] <= 0:
        i += 1
        continue
    elif amounts[i] > limit:
        break
    total += amounts[i]
    i += 1
    
print(f'Total: {total:,} VND | {i} : quá giới hạn quá giới hạnnn')
