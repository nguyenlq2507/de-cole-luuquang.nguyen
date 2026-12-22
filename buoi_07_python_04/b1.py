raw_cats = [
    ' books ',
    'Electronics',
    'BOOKS',
    '   fashion',
    '',
]

clean_cats = []
"""
for item in raw_cats:
    cleaned = item.strip()
    
    if cleaned:
        formatted = cleaned.title()
        clean_cats.append(formatted)

print(clean_cats)
"""
for item in raw_cats:
    if item: 
        cleaned = item.strip().title()
        clean_cats.append(cleaned)

print(clean_cats)