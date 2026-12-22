gateways = [
    'MOMO', 'VNPAY', 'MOMO',
    'ZALOPAY', 'VNPAY', 'MOMO',
]
'''
counts = {}

for k in gateways:
    counts[k] = counts.get(k, 0) + 1

print(counts)
'''

from collections import Counter
counts = Counter(gateways)
print(dict(counts))