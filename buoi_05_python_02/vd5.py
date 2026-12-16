unit_price = {
    'A01': 120000,
    'A02': 350000,
    'A03': 80000,
}
sold_skus = ['A01', 'A02', 'A01', 'A99', 'A03', 'A01', 'A99']

# ----------------------------------------------------------------

counts = {}
total_rev = 0
unknown = set()

for k in sold_skus:
  if k in unit_price:
    counts[k] = counts.get(k, 0) + 1        # d.get(k, 0)
    total_rev += unit_price[k]
  else:
    unknown.add(k)

print("counts    =", counts)
print(f"total_rev = {total_rev:,} VND")
print("unknown   =", unknown)

