"""Weather backfill: days the Pi was offline are filled from the service's daily means. No internet needed.
Run: py scada/_wx_backfill_test.py"""
import os, sys, json, tempfile, shutil, datetime
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import burner_features as F

fails = 0
def check(name, cond):
    global fails
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        fails += 1

def day_t(d):                                  # local midnight of a made-up place at UTC+1, sent in UTC
    return int((datetime.datetime.fromisoformat(d) - datetime.datetime(1970, 1, 1)).total_seconds()) - 3600

today = datetime.date.today()
ds = [(today - datetime.timedelta(days=n)).isoformat() for n in range(5, -3, -1)]   # 5 days back .. 2 ahead
ans = {"utc_offset_seconds": 3600,
       "daily": {"time": [day_t(d) for d in ds], "temperature_2m_mean": [1.0, 2.0, None, 4.0, 5.0, 6.0, 7.0, 8.0]}}

p = F.past_days(ans)
check("past days are the days before today", sorted(p) == sorted(d for d in ds if d < today.isoformat() and d != ds[2]))
check("a missing mean is skipped", ds[2] not in p)
check("forecast still starts today", F.parse_forecast(ans)[0][0] == today.isoformat())
check("daily_means names local days", F.daily_means(ans)[0] == [ds[0], 1.0])

d = tempfile.mkdtemp()
try:
    with open(os.path.join(d, "weather_days.json"), "w", encoding="utf-8") as fh:
        json.dump({ds[1]: -3.0}, fh)                 # a day already known from the hours stays as it was
    w = F.Weather({"weather": {"enabled": True, "lat": 1.0, "lon": 2.0}}.get, d, lambda *a: None)
    full = dict(ans, current={"temperature_2m": 3.3}, hourly={"time": [], "temperature_2m": []})
    w._get = lambda url, params, timeout=15: (check("asks for past days", params.get("past_days") == F.WX_PAST_DAYS), full)[1]
    w.fetch(1.0, 2.0)
    got = w.days()
    check("offline days filled", got.get(ds[0]) == 1.0 and got.get(ds[3]) == 4.0)
    check("known day not overwritten", got.get(ds[1]) == -3.0)
    check("no future days saved", all(k < today.isoformat() for k in got))
finally:
    shutil.rmtree(d, ignore_errors=True)

print("FAILED:", fails)
sys.exit(1 if fails else 0)
