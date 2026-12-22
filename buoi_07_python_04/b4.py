from datetime import datetime, timezone, timedelta

VN_TZ = timezone(timedelta(hours=7))

times = [
    '2026-02-23T10:15:00+07:00',
    '2026-02-23T22:30:00Z',
    '2026-02-24T01:00:00+07:00',
]

for s in times:
    clean_s = s.replace('Z', '+00:00')
    dt_vn = datetime.fromisoformat(clean_s).astimezone(VN_TZ)
    print(dt_vn.strftime('%Y-%m-%d'))
