raw_scores = [85, -10, 92, 105, 70, 92, -5, 88]

# ----------------------------------------------------------------

clean_scores = set(raw_scores)
result = [x for x in clean_scores if 0 <= x <= 100]
top3_desc_result = sorted(result, reverse=True)[:3]
print(f'top 3 = {top3_desc_result}')