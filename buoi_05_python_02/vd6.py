sales = [
    {'city': 'Ha Noi',  'status': 'PAID',      'amount': 500000},
    {'city': 'TP HCM',  'status': 'PAID',      'amount': 800000},
    {'city': 'Ha Noi',  'status': 'CANCELLED', 'amount': 300000},
    {'city': 'Ha Noi',  'status': 'PAID',      'amount': 400000},
    {'city': 'Da Nang', 'status': 'PAID',      'amount': 800000},
]


city_rev = {}

for d in sales:
    if d["status"] == "PAID":
        city = d["city"]
        city_rev[city] = city_rev.get(city, 0) + d["amount"]

print("Doanh thu theo thành phố:", city_rev)


best_city, best_rev = '', -1

for city, rev in city_rev.items():
    if rev > best_rev:
        best_city, best_rev = city, rev
    elif rev == best_rev and city < best_city:
        best_city, best_rev = city, rev    
        
print(f"Cao nhất: {best_city} ({best_rev:,} VND)")