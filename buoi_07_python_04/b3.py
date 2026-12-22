import json

raw_lines = [
    '{"order_id": "O1", "gateway": "MOMO", "amount": 200000}',
    '{"order_id": "O2", "gateway": "VNPAY", "amount": 350000}',
    '{"order_id": "O3", "gateway": "MOMO", "amount": 150000}',
]

total, total_momo = 0, 0

for line in raw_lines:
    data = json.loads(line)
    amount = data['amount']
    total = total + amount 
    if data['gateway'] == 'MOMO':
        total_momo = total_momo + amount

print(f'Tổng: {total:,} VND, momo: {total_momo:,} VND')