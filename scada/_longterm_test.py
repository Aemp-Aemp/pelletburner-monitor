"""Long term (1.1.0): the day rows kept for ever (data/longterm.jsonl), degree days, the normal winter from a made-up
archive answer, years before the monitor (estimate), the house's line (fit), the /api/longterm answer and the state
with too little data. Made-up data only: the year 2001, no place, no real readings. No internet.
Run: py scada/_longterm_test.py"""
import datetime, json, math, os, shutil, sys, tempfile, time, types
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import burner_common as C
import burner_ext as X
import burner_features as F
import burner_longterm as LT

FAILED = 0


def check(name, cond):
    global FAILED
    print(("PASS " if cond else "FAIL ") + name, flush=True)
    FAILED += 0 if cond else 1


log = lambda m: None
D0 = datetime.date(2001, 11, 1)                     # made-up days: 1 Nov .. 10 Dec 2001
NDAYS = 40
DAYS = [(D0 + datetime.timedelta(days=k)).isoformat() for k in range(NDAYS)]
TODAY = (D0 + datetime.timedelta(days=NDAYS)).isoformat()
TEMP = {d: round(5 - 6 * math.sin(k / 4.0), 1) for k, d in enumerate(DAYS)}      # 11 °C .. -1 °C
KG = {d: round(2.0 + 0.8 * LT.hdd(TEMP[d]), 2) for d in DAYS}                   # a made-up house: 2 kg + 0.8 kg/dd


def write_day(folder, day, kg, hours=24):
    """A made-up day file: a row a minute, running at 100 % with 2000 g/h until `kg` is fed, then waiting."""
    t0 = datetime.datetime.fromisoformat(day).timestamp()
    run = kg / 2.0 * 3600
    with open(os.path.join(folder, f"hist-{day}.jsonl"), "w") as fh:
        for i in range(int(hours * 60) + (0 if hours < 24 else -1) + 1):
            s = i * 60
            fh.write(json.dumps({"epoch": t0 + s, "state": 4 if s < run else 1, "power_pct": 100, "fuel_gph": 2000}) + "\n")


def rec(day, h, ok=True, flame=240):
    t = datetime.datetime.fromisoformat(day).timestamp() + h * 3600
    return {"epoch": t, "result": "ok" if ok else "failed", "flame_s": flame if ok else None, "relight": False,
            "ignition_min": 1.0, "minutes": 12}


def mod_for(d, recs, wdays):
    sets = F.Settings(d, log)
    store = X.Store(d, 3650, log)
    m = types.SimpleNamespace(ignitions=types.SimpleNamespace(records=recs), weather=types.SimpleNamespace(days_cache=wdays))
    m.optimiser = F.Optimiser(sets, store, m, log)
    return sets, m


# ---------------------------------------------------------------- degree days and seasons
check("degree days: 17 °C minus the mean, never below 0", LT.hdd(7.0) == 10.0 and LT.hdd(20.0) == 0.0 and LT.hdd(-3.4) == 20.4)
check("degree days: unknown temperature -> None", LT.hdd(None) is None)
check("season: 1 July to 30 June, named by its first year", LT.season_of("2001-07-01") == 2001 and LT.season_of("2002-06-30") == 2001
      and LT.season_name(2001) == "2001/02" and LT.season_name(2009) == "2009/10")
check("day of year on a leap calendar", LT.md_index("2001-01-01") == 0 and LT.md_index("2000-02-29") == 59
      and LT.md_index("2001-03-01") == 60 and LT.md_index("2001-12-31") == 365)

# ---------------------------------------------------------------- the rows: seed from the day files
d = tempfile.mkdtemp(prefix="lt_test_")
try:
    for day in DAYS:
        write_day(d, day, KG[day])
    recs = []
    for k, day in enumerate(DAYS):
        recs += [rec(day, 6, flame=210 + k), rec(day, 17, flame=230 + k)]
        if k % 10 == 3:
            recs.append(rec(day, 12, ok=False))
    recs.append(dict(rec(DAYS[5], 9), relight=True))        # a relight: not a real lighting
    sets, mod = mod_for(d, recs, {k: v for k, v in TEMP.items()})
    sets.mark_cleaned(["burner"], datetime.datetime.fromisoformat(DAYS[20]).timestamp() + 3600 * 10)
    lt = LT.LongTerm(sets, mod, d, log)
    n = lt.update(TODAY)
    rows, lines = LT.read_rows(lt.path)
    check(f"seed: one row per finished day ({n} written)", n == NDAYS and len(rows) == NDAYS and lines == NDAYS)
    r = rows[DAYS[3]]
    check("row: kg as the page counts them (day_fuel)", abs(r["kg"] - KG[DAYS[3]]) < 0.05)
    check("row: starts = real lightings (relights left out), failed ones counted", r["st"] == 3 and r["fail"] == 1
          and rows[DAYS[5]]["st"] == 2)
    check("row: median minutes to flame of the starts that lit", r["fl"] == round((213 + 233) / 2 / 60, 1))
    check("row: burning hours, hours recorded, outside temperature, version", abs(r["h"] - KG[DAYS[3]] / 2) < 0.05
          and r["rh"] >= 23.9 and r["t"] == TEMP[DAYS[3]] and r["v"] == LT.LT_V)
    check("row: the burner cleaning is marked on its day", rows[DAYS[20]].get("cl") == 1 and not rows[DAYS[19]].get("cl"))
    check("today (not over) gets no row", TODAY not in rows)
    check("a second look writes nothing new", lt.update(TODAY) == 0 and LT.read_rows(lt.path)[1] == NDAYS)

    # ---------------------------------------------------------------- the 30-day clean-up
    old = time.time() - 40 * 86400
    for f in os.listdir(d):
        if f.startswith(("hist-", "summary-")):
            os.utime(os.path.join(d, f), (old, old))
    X.Store(d, 30, log)                                   # the clean-up runs at start
    check("clean-up removed the day files", not [f for f in os.listdir(d) if f.startswith(("hist-", "summary-"))])
    sets2, mod2 = mod_for(d, [], {})
    lt2 = LT.LongTerm(sets2, mod2, d, log)
    check("the rows survive the clean-up and a restart", len(lt2.rows) == NDAYS and lt2.rows[DAYS[3]] == r)
    check("nothing to write without day files: the rows stay", lt2.update(TODAY) == 0 and len(LT.read_rows(lt2.path)[0]) == NDAYS)

    # ---------------------------------------------------------------- a power cut: broken last line, NUL bytes
    with open(lt.path, "ab") as fh:
        fh.write(b'\x00\x00\x00{"v":1,"d":"2001-12-1')
    rows3, _ = LT.read_rows(lt.path)
    check("a cut last line and NUL bytes are skipped", len(rows3) == NDAYS)
    nd = (D0 + datetime.timedelta(days=NDAYS)).isoformat()
    C._append_checked.discard(lt.path)                   # as after a restart: the file's end is looked at again
    write_day(d, nd, 9.0)
    lt3 = LT.LongTerm(sets2, mod2, d, log)
    lt3.update((D0 + datetime.timedelta(days=NDAYS + 1)).isoformat())
    rows4, _ = LT.read_rows(lt.path)
    check("the next row after a cut line is read again", nd in rows4 and len(rows4) == NDAYS + 1)

    # ---------------------------------------------------------------- clock steps
    # the clock stepped back to an old day: a few rows land in that day's file again -> the full row is kept
    write_day(d, DAYS[2], 1.0, hours=0.3)
    lt3.update((D0 + datetime.timedelta(days=NDAYS + 1)).isoformat())
    check("clock step back: a fuller row is never replaced by a few rows",
          abs(LT.read_rows(lt.path)[0][DAYS[2]]["kg"] - KG[DAYS[2]]) < 0.05)
    # the clock is behind (a Pi without a clock battery): days from "today" on are not written, nothing is lost
    write_day(d, "2001-12-20", 5.0)
    k = lt3.update("2001-11-15")
    check("clock behind: no row for days not over by that clock, none lost", k == 0 and len(LT.read_rows(lt.path)[0]) == NDAYS + 1)
    # a few minutes recorded on a day (a clock step) do not make a day row
    write_day(d, "2001-12-21", 0.0, hours=0.2)
    lt3.update("2001-12-30")
    rows5, _ = LT.read_rows(lt.path)
    check("a day with almost nothing recorded gets no row", "2001-12-21" not in rows5 and "2001-12-20" in rows5)

    # ---------------------------------------------------------------- a day recomputed: corrected, the last line counts
    write_day(d, nd, 12.0)
    lt3.update("2001-12-30")
    check("a recomputed day is corrected (the last line of a day counts)", abs(LT.read_rows(lt.path)[0][nd]["kg"] - 12.0) < 0.05)
    lt3.lines = 10 ** 4                                   # many old lines: the next write makes one clean file
    write_day(d, nd, 13.0)
    lt3.update("2001-12-30")
    rows6, lines6 = LT.read_rows(lt.path)
    check("many corrections: the file is written again, one line a day", lines6 == len(rows6) and abs(rows6[nd]["kg"] - 13.0) < 0.05)
    check("no temporary file left", not os.path.exists(lt.path + ".tmp"))

    # ---------------------------------------------------------------- the normal winter from a made-up archive answer
    asked = []

    def fake_get(url, params, timeout=15):
        asked.append((url, params))
        a, b = datetime.date.fromisoformat(params["start_date"]), datetime.date.fromisoformat(params["end_date"])
        ds, ts, x = [], [], a
        while x <= b:
            n = x.timetuple().tm_yday
            mean = 8.5 - 8.5 * math.cos(2 * math.pi * (n - 20) / 365)
            ds.append(x.isoformat())
            ts.append(round(mean + (4 if x.toordinal() % 2 else -4), 1))      # days spread ±4 °C around the mean
            x += datetime.timedelta(days=1)
        ts[100] = None                                    # a missing day in the answer
        return {"daily": {"time": ds, "temperature_2m_mean": ts}}
    sets2.update({"weather": {"enabled": True, "lat": 1.23, "lon": 4.56}})
    now = datetime.datetime(2001, 12, 11, 12).timestamp()
    lt3.fetch(1.23, 4.56, now=now, get=fake_get)
    url, p = asked[-1]
    check("archive: Open-Meteo's archive, daily mean, the rounded place, no key", url == LT.ARCHIVE_URL
          and p["daily"] == "temperature_2m_mean" and p["latitude"] == 1.23 and p["longitude"] == 4.56
          and not any("key" in k for k in p))
    check("archive: ~10 seasons back, up to two days ago", p["start_date"] == "1991-07-01" and p["end_date"] == "2001-12-09")
    nm = lt3.normal()
    check("normal: 366 values, kept in data/wx_normal.json", nm and len(nm) == 366 and os.path.exists(lt3.npath)
          and LT.LongTerm(sets2, mod2, d, log).normal() == nm)
    check("normal: winter needs far more than summer", nm[LT.md_index("2001-01-20")] > 15 > 3 > nm[LT.md_index("2001-07-20")])
    i = LT.md_index("2001-06-11")                         # a mild day: the mean is about 15 °C
    n_ = datetime.date(2001, 6, 11).timetuple().tm_yday
    mean = 8.5 - 8.5 * math.cos(2 * math.pi * (n_ - 20) / 365)
    check(f"normal: the average of the real degree days, not 17 minus the average ({nm[i]} > {max(0, 17 - mean):.2f})",
          nm[i] > max(0, 17 - mean) + 0.5)
    check("archive: a day before the monitor gets its temperature", lt3.archive_temp("1995-01-10") is not None
          and lt3.temp("1995-01-10", {}) == lt3.archive_temp("1995-01-10"))
    # when to ask: only with the weather on, never in a replay, again for a new place, else at most once a year
    started = []
    real_thread = LT.threading.Thread
    LT.threading.Thread = lambda target, args=(), **k: types.SimpleNamespace(start=lambda: started.append(args))
    try:
        lt3.fetch_at = None
        lt3._maybe_fetch(now + 86400)
        check("archive: not asked again within a year at the same place", not started)
        sets2.update({"weather": {"lat": 1.3}})
        lt3._maybe_fetch(now + 86400)
        check("archive: asked again for a new place", started and started[-1][0] == 1.3)
        check("archive: the old place's normal and temperatures are not used for the new one", lt3.normal() is None
          and lt3.archive_temp("1995-01-10") is None)
        lt3.fetch_busy, n0 = False, len(started)
        lt3._maybe_fetch(now + 86400 + 60)
        check("archive: after a try, not again for 6 h", len(started) == n0)
        lt3.fetch_at = None
        sets2.update({"weather": {"enabled": False}})
        lt3._maybe_fetch(now + 86400 * 2)
        check("archive: never with the outside temperature turned off", len(started) == n0)
        sets2.update({"weather": {"enabled": True}})
        C.REPLAY = True
        lt3._maybe_fetch(now + 86400 * 3)
        check("archive: never in a replay", len(started) == n0)
    finally:
        C.REPLAY = False
        LT.threading.Thread = real_thread
    sets2.update({"weather": {"lat": 1.23}})

    # ---------------------------------------------------------------- years before the monitor: the estimate
    dd = lambda day: LT.hdd(lt3.temp(day, {}))
    est, wait = LT.estimate({2000: 3000, 2001: 400}, DAYS[0], TODAY, dd, 1.5)
    s2000 = [v for k_, v in est.items() if LT.season_of(k_) == 2000]
    s2001 = {k_: v for k_, v in est.items() if LT.season_of(k_) == 2001}
    check(f"estimate: a season's kg spread over its days ({sum(s2000):.1f} kg)", abs(sum(s2000) - 3000) < 1 and len(s2000) == 365)
    check("estimate: a cold day gets more than a mild one, every day at least the hot water",
          est["2001-01-15"] > est["2000-08-15"] >= 1.5 - 1e-9)
    check("estimate: the season the monitor began in only before its first day", s2001 and max(s2001) < DAYS[0]
          and abs(sum(s2001.values()) - 400) < 1)
    check("estimate: never on a measured day", not set(est) & set(rows6))
    est2, wait2 = LT.estimate({1980: 3000}, DAYS[0], TODAY, lambda day: None, 1.5)
    check("estimate: waits without temperatures (no normal either)", not est2 and wait2 == [1980])
    small, _ = LT.estimate({2000: 100}, DAYS[0], TODAY, dd, 1.5)
    check("estimate: less than the hot water alone is spread evenly, never below 0",
          abs(sum(small.values()) - 100) < 1 and min(small.values()) > 0)

    # ---------------------------------------------------------------- the house's line
    pts = [(h, 2.0 + 0.8 * h + (0.3 if i % 2 else -0.3)) for i, h in enumerate(range(5, 25))]
    f = LT.fit_line(pts)
    check(f"fit: base and rate found ({f})", abs(f["base"] - 2.0) < 0.3 and abs(f["rate"] - 0.8) < 0.03 and f["n"] == 20)
    check("fit: mild days (under 5 degree days) and days without pellets left out",
          LT.fit_line(pts + [(1, 9.0), (2, 9.0), (10, 0)])["n"] == 20)
    check("fit: still learning with 13 heating days -> only n", LT.fit_line(pts[:13]) == {"n": 13})
    check("fit: days 5 to 24 degree days apart: its own base, not rough", f["rough"] is False and f["lo"] == 5 and f["hi"] == 24)
    check("fit: no line when more cold does not mean more pellets", "rate" not in LT.fit_line([(h, 20 - 0.5 * h) for h in range(5, 25)]))
    # a first season that began in November: every heating day between 11 and 19 degree days. Least squares would put
    # the line's start (hot water) at about 7.5 kg a day; the fit keeps a sane base and says it is rough
    narrow = [(11 + (i * 7) % 9, round(7.5 + 0.18 * (11 + (i * 7) % 9) + (0.8 if i % 3 == 0 else -0.4), 1)) for i in range(26)]
    fn = LT.fit_line(narrow)
    mean_x = sum(x for x, _ in narrow) / len(narrow)
    mean_y = sum(y for _, y in narrow) / len(narrow)
    check(f"fit, narrow range: rough, the base fixed at the default hot water ({fn})", fn["rough"] is True
          and fn["base"] == LT.HOT_KG and fn["n"] == 26)
    check("fit, narrow range: the line still meets the days it saw (within 5 % at their middle)",
          abs(fn["base"] + fn["rate"] * mean_x - mean_y) < 0.05 * mean_y)
    summer = [(0.5 + (i % 3) * 0.4, 2.2) for i in range(10)]
    fs = LT.fit_line(narrow + summer)
    check(f"fit, summer and cold days only (no days in between): the summer's kg are the base, still rough ({fs})",
          fs["base"] == 2.2 and fs["rough"] is True)
    check("fit, narrow range, no mild days: says it needs mild days", fn["need"] == "mild")
    check("fit: one odd mild day does not set the base (3+ mild days, the second-lowest)",
          LT.fit_line(narrow + [(0.5, 5.0)] * 8 + [(4.0, 3.1), (3.5, 3.2), (3.0, 3.3)])["base"] == 3.2)
    check("fit: the base is never above 4 kg a day", LT.fit_line(narrow + [(0.5, 6.0)] * 8)["base"] == LT.BASE_MAX)
    check("fit: the same days all at 10 degree days: a rough line, no free base",
          LT.fit_line([(10, 5.0)] * 20) == {"base": LT.HOT_KG, "rate": 0.35, "n": 20, "rough": True, "lo": 10, "hi": 10,
                                             "need": "mild"})
    # review 1.1.1: only cold days, but spread far (10 to 21 degree days, true base 2): never a free base of 0..4 by chance
    for k in range(5):
        cold = [(10 + (i * 5 + k) % 12, round(2.0 + 0.5 * (10 + (i * 5 + k) % 12) + ((i * 7 + k) % 5 - 2) * 0.4, 2)) for i in range(30)]
        fc = LT.fit_line(cold)
        check(f"fit, cold days 10-21 (true base 2): rough, or a base near 2 ({fc})", fc["rough"] or abs(fc["base"] - 2) < 0.5)
    # the real rows of a first season plus 4 very cold days (21-24): still rough, not the 4 kg cap as hot water
    fx = LT.fit_line(narrow + [(21, 11.5), (22, 11.8), (23, 12.4), (24, 12.6)])
    check(f"fit, narrow range plus 4 very cold days: still rough ({fx})", fx["rough"] is True)
    # a clean line with base 2.0 plus one odd mild day of 0.3 kg: the base stays near 2
    clean = [(x, 2.0 + 0.5 * x) for x in range(2, 22)] + [(x + 0.5, 2.0 + 0.5 * (x + 0.5)) for x in range(2, 22)]
    f1 = LT.fit_line(clean + [(3.0, 0.3)])
    check(f"fit: a clean line (base 2) plus one 0.3 kg mild day: the base stays near 2 ({f1})",
          abs(f1["base"] - 2.0) < 0.2 and f1["rough"] is False)
    # a wide range (mild and cold days): its own base; one odd mild day does not swing it
    wide = [(3 + (i * 7) % 17, round(2.0 + 0.5 * (3 + (i * 7) % 17) + ((i * 3) % 5 - 2) * 0.25, 2)) for i in range(40)]
    fw = LT.fit_line(wide)
    fo = LT.fit_line(wide + [(5.5, 14.0)])
    check(f"fit, wide range: its own base and rate, not rough ({fw})", fw["rough"] is False and abs(fw["rate"] - 0.5) < 0.05
          and abs(fw["base"] - 2.0) < 0.6)
    check(f"fit, wide range: one odd mild day (14 kg at 5.5) hardly moves the line ({fo})",
          abs(fo["rate"] - fw["rate"]) < 0.03 and abs(fo["base"] - fw["base"]) < 0.3)
    fn2 = LT.fit_line(narrow + [(5.5, 14.0)])
    check(f"fit, narrow range: one odd mild day hardly moves the rough line ({fn2})", fn2["rough"] and abs(fn2["rate"] - fn["rate"]) < 0.03)
    check("fit, wide range by mild and cold days (3 under 6, 3 over 12)", LT.fit_line(
        [(5.2, 4.7), (5.5, 4.8), (5.8, 5.0)] + [(13 + i % 3, 8.5 + 0.5 * (i % 3)) for i in range(14)])["rough"] is False)

    # ---------------------------------------------------------------- the answer for the page
    sets2.set_internal("pellets", "earlier", {"2000": 3000})          # (the form only takes the last 10 seasons)
    sets2.set_internal("pellets", "corrections", [{"f": 1.1}])
    out = lt3.feed(now=now)
    txt = json.dumps(out, allow_nan=False)
    cols = out["cols"]
    rowsd = {x[0]: dict(zip(cols, x)) for x in out["days"]}
    check(f"api: small ({len(txt)} bytes), no NaN or Infinity", len(txt) < 60000)
    check("api: every day of this season and the last, up to yesterday", out["days"][0][0] == "2000-07-01"
          and out["days"][-1][0] == "2001-12-10" and len(out["days"]) == 365 + 163)
    check("api: kg with the owner's correction (one kg)", abs(rowsd[DAYS[3]]["kg"] - round(KG[DAYS[3]] * 1.1, 2)) < 0.06)
    check("api: estimated days marked, measured not", rowsd["2001-01-15"]["e"] == 1 and rowsd[DAYS[3]]["e"] == 0)
    check("api: estimated days have no burner numbers", rowsd["2001-01-15"]["st"] is None and rowsd["2001-01-15"]["fl"] is None)
    check("api: days before the monitor without an estimate have no kg but their degree days",
          rowsd["2001-08-01"]["kg"] is None and rowsd["2001-08-01"]["dd"] is not None)
    cur = [s for s in out["seasons"] if s["s"] == 2001][0]
    check(f"api: this season's line from the measured days ({cur['fit']})", abs(cur["fit"]["rate"] - 0.88) < 0.05
          and cur["fit"]["n"] >= 30)
    s00 = [s for s in out["seasons"] if s["s"] == 2000][0]
    check("api: an estimated season has a total and no line", abs(s00["kg"] - 3000) < 2 and s00["e"] == 365 and "rate" not in s00["fit"])
    check("api: the normal and its state", out["nstate"] == "ok" and len(out["normal"]) == 366)
    check("api: the cleaning day", DAYS[20] in out["cleanings"])
    check("api: older seasons as months (winters ranked by the archive's cold)", any(s["s"] == 1995 and s["td"] > 300 for s in out["seasons"])
          and not out["months"])
    check("api: the hot-water base for estimates comes from the house's line", abs(out["est_base"] - cur["fit"]["base"]) < 0.01)
    check("api: cached", lt3.feed(now=now + 10) is out)
finally:
    shutil.rmtree(d, ignore_errors=True)

# ---------------------------------------------------------------- too little data: a new monitor, 2 days, no internet
d = tempfile.mkdtemp(prefix="lt_test_")
try:
    for day in DAYS[:2]:
        write_day(d, day, 6.0)
    sets, mod = mod_for(d, [], {})
    sets.set_internal("pellets", "earlier", {"2000": 2500})
    lt = LT.LongTerm(sets, mod, d, log)
    lt.update(DAYS[2])
    out = lt.feed(now=datetime.datetime.fromisoformat(DAYS[2] + "T12:00").timestamp())
    json.dumps(out, allow_nan=False)
    cur = [s for s in out["seasons"] if s["s"] == 2001][0]
    check("little data: two rows, the first day known", out["first"] == DAYS[0] and sum(1 for x in out["days"] if x[1] is not None and not x[3]) == 2)
    check("little data: the line is still learning (n of N)", cur["fit"] == {"n": 0} and out["fit_need"] == LT.FIT_NEED)
    check("little data: no normal, it says why (weather off)", out["normal"] is None and out["nstate"] == "off")
    s00 = [s for s in out["seasons"] if s["s"] == 2000][0]
    check("little data, weather off: earlier years spread evenly, the total right, marked estimated",
          out["est_even"] == [2000] and not out["est_wait"] and abs(s00["kg"] - 2500) < 2 and s00["e"] == 365)
    check("little data: unknown burner numbers are None, never NaN", all(x[4] is None for x in out["days"] if x[3] != 1))
    sets.update({"weather": {"enabled": True, "lat": 1.0, "lon": 2.0}})
    o2 = lt.feed(now=datetime.datetime.fromisoformat(DAYS[2] + "T13:00").timestamp())
    check("little data: weather on, archive not fetched yet -> 'wait'", o2["nstate"] == "wait")
    lt.fetch_busy = True
    check("normal state: being fetched now -> 'busy'", lt._normal_state() == "busy")
    lt.fetch_busy, lt.fetch_err, lt.fetch_place = False, "no internet", (1.0, 2.0)
    check("normal state: the last try failed -> 'err' (it tries again in 6 h)", lt._normal_state() == "err"
          and lt.feed(now=datetime.datetime.fromisoformat(DAYS[2] + "T13:01").timestamp())["nstate"] == "err")
    lt.fetch_place = (9.0, 9.0)
    check("normal state: a failed try for another place does not count -> 'wait'", lt._normal_state() == "wait")
    lt.fetch_err = None
    check("little data, weather on: earlier years wait for the temperatures (not spread evenly)",
          o2["est_wait"] == [2000] and not o2["est_even"] and not any(x[3] for x in o2["days"]))
    check("first day: a lone row far before the rest (a wrong clock) is left out",
          LT.first_day(["1999-01-01", "2001-11-01", "2001-11-02", "2001-11-03"]) == "2001-11-01"
          and LT.first_day(["2001-04-01", "2001-04-02", "2001-04-03", "2001-11-01"]) == "2001-04-01"
          and LT.first_day(["2001-11-05"]) == "2001-11-05" and LT.first_day([]) is None)
    empty = LT.build_feed({}, "2001-07-01", {}, 1.0, lambda day: None, None, "off", [])
    json.dumps(empty, allow_nan=False)
    check("no data at all: an answer with no rows (1 July: a new season, nothing yet)", empty["first"] is None
          and all(x[1] is None for x in empty["days"]))
finally:
    shutil.rmtree(d, ignore_errors=True)

# ---------------------------------------------------------------- the settings form "Pellets bought in earlier years"
d = tempfile.mkdtemp(prefix="lt_test_")
try:
    s = F.Settings(d, log)
    t = datetime.date.today()
    cur = t.year if t.month >= 7 else t.year - 1
    check("earlier: a season and kg are saved", s.update({"pellets": {"earlier": {str(cur - 1): "3200"}}})[0]
          and s.get("pellets")["earlier"] == {str(cur - 1): 3200})
    check("earlier: another season is added, not replacing", s.update({"pellets": {"earlier": {str(cur - 2): 2900.4}}})[0]
          and s.get("pellets")["earlier"] == {str(cur - 1): 3200, str(cur - 2): 2900})
    check("earlier: empty removes a season", s.update({"pellets": {"earlier": {str(cur - 2): None}}})[0]
          and s.get("pellets")["earlier"] == {str(cur - 1): 3200})
    for bad, why in (({str(cur - 11): 100}, "too old"), ({str(cur + 1): 100}, "future"), ({"20x4": 100}, "not a year"),
                     ({str(cur - 1): 0}, "0 kg"), ({str(cur - 1): 10 ** 6}, "too much"), ({str(cur - 1): "lots"}, "text"),
                     ([3200], "not an object")):
        check(f"earlier: refused ({why})", not s.update({"pellets": {"earlier": bad}})[0])
    s.data["pellets"]["earlier"]["1990"] = 1000          # kept from an old file, older than the form's range
    check("earlier: an old season can still be removed", s.update({"pellets": {"earlier": {"1990": None}}})[0]
          and "1990" not in s.get("pellets")["earlier"])
    check("earlier: a refused change leaves the saved ones", s.get("pellets")["earlier"] == {str(cur - 1): 3200})
    check("earlier: kept over a restart", F.Settings(d, log).get("pellets")["earlier"] == {str(cur - 1): 3200})
    check("earlier: the reserve is still its own setting", s.update({"pellets": {"reserve_kg": 200}})[0]
          and s.get("pellets")["earlier"] == {str(cur - 1): 3200})
finally:
    shutil.rmtree(d, ignore_errors=True)

print("FAILED:", FAILED)
sys.exit(1 if FAILED else 0)
