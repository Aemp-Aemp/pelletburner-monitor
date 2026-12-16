#!/usr/bin/env python3
"""Long term (1.1.0): one small row per day, kept for ever, for the three "Long term" cards on /home -> History
(Pellets this year, The house and the winter, The burner's year). READ ONLY: nothing here sends to the boiler.

  data/longterm.jsonl   one row per finished day (LT_V = the row format):
                        {"v": 1, "d": "YYYY-MM-DD", "kg": pellets (day_fuel, before the owner's correction - the page
                        gets them with the correction, like every other kg), "rh": hours recorded, "h": burning hours,
                        "st": real lightings, "fail": lightings that failed, "fl": median minutes to flame (None = no
                        lighting lit), "t": mean outside °C (None = not known), "cl": 1 = the burner was cleaned}.
                        A day is written when it is over, and again (a new line; the last line of a day counts) when its
                        numbers change. The history clean-up (30 days) never touches it. Broken lines are skipped.
  data/wx_normal.json   about 10 years of the place's daily mean temperature (Open-Meteo's archive, asked once, only
                        while the outside temperature is turned on) and the normal degree days made from them.

Degree days: BASE_C (17 °C) minus the day's mean outside temperature, never below 0. A season runs 1 July to 30 June
and is named by the year it starts (2025 = "2025/26")."""
import datetime, json, math, os, statistics, threading, time

import burner_common as C
import burner_features as F
from burner_common import read_jsonl, write_text_atomic, write_json_atomic, read_json, open_append, hist_files

LT_V = 1                         # the row format; rows of another version are not read
BASE_C = 17.0                    # degree days: 17 °C minus the day's mean outside temperature
FIT_HDD = 5.0                    # the house's line (fit) uses heating days: 5 degree days or more ...
FIT_NEED = 14                    # ... and needs 14 of them in a season
WHOLE_H = F.WHOLE_DAY_H          # ... each recorded for 20 h or more (the same rule as "per day")
HOT_KG = 1.5                     # kg a day for hot water in an estimate, until the house's own line is known
SPREAD_LO, SPREAD_HI = 6.0, 12.0  # the house's line trusts its own base only with mild days and cold ones ...
SPREAD_MIN = 8.0                 # ... or degree days this far apart (10 % to 90 % of the days); else it is "rough"
LINE_MIN = 2.0                   # a free line uses the days from 2 degree days on (under 2: summer, hot water only)
MILD_NEED = 7                    # a rough line's base: the summer days (under 2 degree days) when there are 7, else HOT_KG
BASE_MAX = 4.0                   # the base is never above 4 kg a day, nor above the 2nd-lowest kg of 3+ mild days
EARLIER_MAX = F.EARLIER_MAX      # "Pellets bought in earlier years": at most 10 seasons back
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
ARCHIVE_EVERY_S = 365 * 86400    # the 10-year temperatures are asked at most once a year ...
ARCHIVE_RETRY_S = 6 * 3600       # ... and after a failed try (no internet) again after 6 h
NORMAL_NEED_D = 5 * 365          # the normal needs at least 5 years of days
SMOOTH_D = 7                     # the normal is smoothed over ±7 days
EVERY_S = 3600                   # the rows are looked through once an hour (and when the day changes)
FEED_CACHE_S = 300               # /api/longterm is worked out again after 5 min, or at once when something changed


# ---------------------------------------------------------------------------- small helpers
def hdd(t):
    """Degree days of a day with mean outside temperature t (°C); None when t is not known."""
    return None if t is None else round(max(0.0, BASE_C - t), 1)


def season_of(day):
    """The season a day "YYYY-MM-DD" belongs to, as the year it starts (1 July to 30 June)."""
    y, m = int(day[:4]), int(day[5:7])
    return y if m >= 7 else y - 1


def season_name(y):
    return f"{y}/{(y + 1) % 100:02d}"


def md_index(day):
    """Day of the year 0..365 on a leap-year calendar (29 February = 59), so every year has the same places."""
    return datetime.date(2000, int(day[5:7]), int(day[8:10])).timetuple().tm_yday - 1


def days_between(a, b):
    """The days a..b (both "YYYY-MM-DD", both included), oldest first."""
    d, e, out = datetime.date.fromisoformat(a), datetime.date.fromisoformat(b), []
    while d <= e:
        out.append(d.isoformat())
        d += datetime.timedelta(days=1)
    return out


def _ok_day(s):
    try:
        return isinstance(s, str) and datetime.date.fromisoformat(s).isoformat() == s
    except ValueError:
        return False


# ---------------------------------------------------------------------------- the rows
def read_rows(path):
    """{day: row} from data/longterm.jsonl, streamed. The last line of a day wins; a broken line (power cut), a row
    of another format version or without a good day is skipped. Returns (rows, lines read)."""
    out, n = {}, 0
    try:
        for r in read_jsonl(path):
            n += 1
            if r.get("v") == LT_V and _ok_day(r.get("d")) and isinstance(r.get("kg"), (int, float)):
                out[r["d"]] = r
    except OSError:
        pass
    return out, n


def day_row(day, s, recs, t=None, cleaned=False):
    """One day's row from its day summary (s), the start records of that day (recs; None = no start records reach
    back to that day, so the burner numbers are not known) and its mean outside temperature."""
    n = F.day_numbers(s)
    row = {"v": LT_V, "d": day, "kg": round(F.day_fuel(s), 2), "rh": n["recorded_h"],
           "h": round((s.get("running_s") or 0) / 3600, 2), "st": None, "fail": None, "fl": None, "t": t}
    if recs is not None:
        real = [r for r in recs if F.real_lighting(r)]
        fl = [F.flame_min(r) for r in real if F.lit(r)]
        row.update(st=len(real), fail=sum(1 for r in real if r.get("result") == "failed"),
                   fl=round(statistics.median(fl), 1) if fl else None)
    if cleaned:
        row["cl"] = 1
    return row


# ---------------------------------------------------------------------------- the normal winter
def normal_from(start, temps):
    """The normal degree days for each day of the year (366 values, md_index order): the average of the real daily
    degree days on that day over the years, smoothed over ±SMOOTH_D days. Not 17 minus the average temperature:
    that would count mild days in spring and autumn as no heating at all. None with fewer than NORMAL_NEED_D days."""
    sums, cnt = [0.0] * 366, [0] * 366
    d = datetime.date.fromisoformat(start)
    for t in temps:
        if t is not None:
            i = md_index(d.isoformat())
            sums[i] += max(0.0, BASE_C - t)
            cnt[i] += 1
        d += datetime.timedelta(days=1)
    if sum(cnt) < NORMAL_NEED_D:
        return None
    out = []
    for i in range(366):
        s = n = 0
        for k in range(-SMOOTH_D, SMOOTH_D + 1):
            s += sums[(i + k) % 366]
            n += cnt[(i + k) % 366]
        out.append(round(s / n, 2) if n else 0.0)
    return out


# ---------------------------------------------------------------------------- the house's line
def _pct(xs, p):
    """The p-th part (0..1) of sorted xs (nearest rank)."""
    return xs[min(len(xs) - 1, max(0, int(round(p * (len(xs) - 1)))))]


def fit_line(pts):
    """kg a day = base + rate x degree days, over [(degree days, kg)] of whole days. The rate comes from the heating
    days (FIT_HDD or more, some kg); {"n"} alone while there are fewer than FIT_NEED of them or no clear line.
    The base (hot water and standby) is the line at 0 degree days: that is far outside the data when all heating days
    were cold (a first season that began in November). So a free base needs a real spread of degree days: at least 3
    mild days (under SPREAD_LO, counted over all the good days) and 3 cold heating days (over SPREAD_HI), or
    10 %..90 % of the heating days at least SPREAD_MIN apart with the 10 % point itself mild (SPREAD_LO + 2 or
    less). Else the base is fixed (the mean kg of the summer days under 2 degree days when there are MILD_NEED of
    them, else HOT_KG) and only the rate is fitted: "rough". The free line is a Theil-Sen line (median of the
    slopes), so one odd day does not swing it. The base is always kept between 0 and BASE_MAX, and with 3 or more
    mild days at most the second-lowest kg of a mild day (one odd mild day does not set it); a base that had to be
    moved more than a little (0.3 kg or 15 %) is "rough" too. {"base", "rate", "n", "rough", "lo", "hi", "need"}: need = "mild" / "cold" (what a rough
    line misses) or ""."""
    good = [(x, y) for x, y in pts if x is not None and y is not None and y > 0]
    heat = [(x, y) for x, y in good if x >= FIT_HDD]
    n = len(heat)
    if n < FIT_NEED:
        return {"n": n}
    xs = sorted(x for x, _ in heat)
    lo, hi = xs[0], xs[-1]
    mild = sorted(y for x, y in good if x < SPREAD_LO)
    n_mild, n_cold = len(mild), sum(1 for x in xs if x > SPREAD_HI)
    p10 = _pct(xs, 0.1)
    wide = (n_mild >= 3 and n_cold >= 3) or (_pct(xs, 0.9) - p10 >= SPREAD_MIN and p10 <= SPREAD_LO + 2)
    cap = min(BASE_MAX, mild[1]) if n_mild >= 3 else BASE_MAX
    summer = [y for x, y in good if x < 2]
    clamp = lambda b: max(0.0, min(cap, b))

    def through(b):                                  # least squares through a fixed base: rate = Σx(y-b) / Σx²
        return sum(x * (y - b) for x, y in heat) / sum(x * x for x, _ in heat)
    rough = not wide
    if wide:                                         # the free line also uses the mild days from 2 degree days on
        line = [(x, y) for x, y in good if x >= LINE_MIN]
        sl = sorted((y2 - y1) / (x2 - x1) for i, (x1, y1) in enumerate(line) for x2, y2 in line[i + 1:] if abs(x2 - x1) >= 1)
        rate = statistics.median(sl) if sl else 0.0
        if rate <= 0:                                # more cold, not more pellets: no line
            return {"n": n}
        b0 = statistics.median(y - rate * x for x, y in line)
        base = clamp(b0)
        if abs(base - b0) > 0.01:                    # the base was out of reach: the rate through the kept base,
            rate = through(base)                     # and rough when it had to move more than a little
            rough = abs(base - b0) > max(0.3, 0.15 * base)
    else:
        base = clamp(statistics.mean(summer) if len(summer) >= MILD_NEED else HOT_KG)
        rate = through(base)
    if rate <= 0:
        return {"n": n}
    need = "" if not rough else "mild" if n_mild < 3 else "cold" if n_cold < 3 else ""
    return {"base": round(base, 2), "rate": round(rate, 3), "n": n, "rough": rough, "lo": round(lo, 1), "hi": round(hi, 1),
            "need": need}


# ---------------------------------------------------------------------------- years before the monitor
def estimate(earlier, first, today, dd_of, base, even=False):
    """Spread each season's typed kg over its days before the monitor's first day (and before today): every day gets
    the hot-water base plus a share by its degree days. dd_of(day) -> degree days or None (not known). Returns
    ({day: kg}, [seasons that wait for temperatures]). Days with a measured row are never in it (they are not before
    `first`). even=True (the outside temperature is off): a season without temperatures is spread evenly, so its
    total still shows; turning the outside temperature on makes the months right."""
    out, wait = {}, []
    stop = min(first or today, today)
    for y, kg in sorted(earlier.items()):
        days = [d for d in days_between(f"{y}-07-01", f"{y + 1}-06-30") if d < stop]
        if not days or not kg or kg <= 0:
            continue
        dd = [dd_of(d) for d in days]
        if any(x is None for x in dd):
            if not even:
                wait.append(y)
                continue
            dd = [0.0] * len(days)
        n, tot = len(days), sum(dd)
        b = min(base, kg / n)                      # never more hot water than the season's pellets
        rate = (kg - b * n) / tot if tot > 0 else 0.0
        if tot <= 0:
            b = kg / n
        for d, x in zip(days, dd):
            out[d] = round(b + rate * x, 3)
    return out, wait


def earlier_of(settings):
    """The typed seasons {start year: kg} from the settings (pellets.earlier)."""
    e = ((settings.get("pellets") or {}).get("earlier") or {}) if settings else {}
    out = {}
    for k, v in e.items():
        try:
            y, kg = int(k), float(v)
        except (TypeError, ValueError):
            continue
        if math.isfinite(kg) and kg > 0:
            out[y] = kg
    return out


# ---------------------------------------------------------------------------- the monitor's part
class LongTerm:
    """Keeps data/longterm.jsonl and data/wx_normal.json, and answers /api/longterm. tick() runs on the loop thread
    and only starts background threads: the rows are written and the archive is asked off the loop."""

    def __init__(self, settings, mod, data_dir, log):
        self.settings, self.mod, self.log = settings, mod, log
        self.dir = data_dir
        self.path = os.path.join(data_dir, "longterm.jsonl") if data_dir else None
        self.npath = os.path.join(data_dir, "wx_normal.json") if data_dir else None
        self.lock = threading.Lock()
        self.rows, self.lines = read_rows(self.path) if self.path else ({}, 0)
        self.arch = self._load_archive()
        self.rev = 0                                 # changes when the rows or the archive change (feed cache)
        self.busy, self.last_run, self.last_day = False, 0.0, None
        self.fetch_busy, self.fetch_at, self.fetch_err, self.fetch_place = False, None, None, None
        self.cache = (None, 0.0, None)

    # ---- the archive (normal winter, temperatures of days before the monitor)
    def _load_archive(self):
        a = read_json(self.npath, None) if self.npath else None
        if not (isinstance(a, dict) and a.get("v") == 1 and _ok_day(a.get("from")) and isinstance(a.get("t"), list)
                and isinstance(a.get("at"), (int, float))):
            return None
        n = a.get("normal")
        if not (isinstance(n, list) and len(n) == 366):
            a["normal"] = None
        return a

    def _here(self, a):
        """True when the archive is for the place the weather setting uses now."""
        c = self._wcfg()
        return bool(a) and a.get("lat") == c.get("lat") and a.get("lon") == c.get("lon")

    def archive_temp(self, day):
        a = self.arch
        if not self._here(a):
            return None
        i = (datetime.date.fromisoformat(day) - datetime.date.fromisoformat(a["from"])).days
        t = a["t"][i] if 0 <= i < len(a["t"]) else None
        return t if isinstance(t, (int, float)) else None

    def _wcfg(self):
        return (self.settings.get("weather") or {}) if self.settings else {}

    def normal(self):
        """The normal degree days (366 values) for the place in use, or None."""
        a = self.arch
        return a["normal"] if self._here(a) and a.get("normal") else None

    def _maybe_fetch(self, now):
        c = self._wcfg()
        if C.REPLAY or not self.npath or self.fetch_busy or not c.get("enabled") or c.get("lat") is None:
            return
        a = self.arch
        today = datetime.date.fromtimestamp(now).isoformat()
        need_from = f"{season_of(today) - EARLIER_MAX}-07-01"
        place = (c.get("lat"), c.get("lon"))
        if self._here(a) and a.get("normal") and now - a["at"] < ARCHIVE_EVERY_S and a["from"] <= need_from:
            return                                   # fresh (a clock behind counts as fresh)
        if self.fetch_at is not None and abs(now - self.fetch_at) < ARCHIVE_RETRY_S and place == self.fetch_place:
            return                                   # tried lately for this place (no internet?)
        self.fetch_at, self.fetch_place, self.fetch_busy = now, place, True
        try:
            threading.Thread(target=self._fetch_safe, args=place, daemon=True, name="wx-archive").start()
        except RuntimeError:                         # no thread could start: try again next time
            self.fetch_busy = False

    def _fetch_safe(self, lat, lon):
        try:
            self.fetch(lat, lon)
            self.fetch_err = None
        except Exception as e:                       # no internet, service down: the cards say "needs internet once"
            self.fetch_err = str(e)[:120]
            self.log(f"# long term: the 10-year temperatures could not be fetched ({self.fetch_err}); "
                     f"trying again in {ARCHIVE_RETRY_S // 3600} h")
        finally:
            self.fetch_busy = False

    def fetch(self, lat, lon, now=None, get=None):
        """Ask Open-Meteo's archive for the daily mean temperature of the last ~10 seasons at the place (the same
        rounded coordinates as the weather setting; no key), and keep it with the normal made from it."""
        now = now or time.time()
        today = datetime.date.fromtimestamp(now)
        start = f"{season_of(today.isoformat()) - EARLIER_MAX}-07-01"
        end = (today - datetime.timedelta(days=2)).isoformat()      # the archive is a few days behind
        j = (get or F.Weather._get)(ARCHIVE_URL, {"latitude": lat, "longitude": lon, "start_date": start,
                                                  "end_date": end, "daily": "temperature_2m_mean",
                                                  "timezone": "auto"}, 60)
        got = dict(F.daily_means(j))
        if not got:
            raise ValueError("no temperatures in the answer")
        temps = [got.get(d) for d in days_between(start, end)]
        obj = {"v": 1, "lat": lat, "lon": lon, "at": round(now), "from": start, "t": temps,
               "normal": normal_from(start, temps)}
        write_json_atomic(self.npath, obj, separators=(",", ":"))
        with self.lock:
            self.arch = obj
            self.rev += 1
        self.log(f"# long term: 10-year temperatures kept ({sum(1 for t in temps if t is not None)} days)")

    # ---- the rows
    def tick(self, now=None):
        """On the loop thread, once a second: starts the hourly look through the days, and the archive fetch."""
        now = now or time.time()
        today = datetime.date.fromtimestamp(now).isoformat()
        if self.path and not self.busy and (today != self.last_day or not 0 <= now - self.last_run < EVERY_S):
            self.busy, self.last_day, self.last_run = True, today, now
            try:
                threading.Thread(target=self._update_safe, args=(today,), daemon=True, name="longterm").start()
            except RuntimeError:                     # no thread could start: try again next time
                self.busy = False
        self._maybe_fetch(now)

    def _update_safe(self, today):
        try:
            self.update(today)
        except Exception as e:                       # never stops the monitor
            self.log(f"# long term: update error {e!r}")
        finally:
            self.busy = False

    def temp(self, day, wdays=None):
        """The day's mean outside temperature: the weather days the monitor kept, else the archive."""
        w = wdays if wdays is not None else self._wdays()
        t = w.get(day)
        return float(t) if isinstance(t, (int, float)) else self.archive_temp(day)

    def _wdays(self):
        w = getattr(self.mod, "weather", None)
        return (getattr(w, "days_cache", None) or {}) if w else {}

    def update(self, today=None):
        """Write a row for every finished day that has a day summary (streamed: one day at a time, from the cached
        summary-*.json where there is one), and again for a day whose numbers changed. The first run seeds the
        file from everything still on disk. A row never gets replaced by one with fewer hours recorded (a clock step
        that wrote a few rows into an old day's file, or a day file cut short)."""
        today = today or datetime.date.today().isoformat()
        opt, ig = getattr(self.mod, "optimiser", None), getattr(self.mod, "ignitions", None)
        if not (self.dir and opt):
            return 0
        recs = sorted((r for r in (list(ig.records) if ig else []) if isinstance(r.get("epoch"), (int, float))),
                      key=lambda r: r["epoch"])
        by_day = {}
        for r in recs:
            by_day.setdefault(datetime.date.fromtimestamp(r["epoch"]).isoformat(), []).append(r)
        rec_from = min(by_day) if by_day else None
        cleaned = {datetime.date.fromtimestamp(m["t"]).isoformat() for m in F.clean_marks_of(self.settings)
                   if "burner" in (m.get("parts") or [])}
        wdays = self._wdays()
        files = dict(hist_files(self.dir))
        sums = {os.path.basename(p)[8:18]: p for p in _glob(self.dir, "summary-????-??-??.json")}
        new = []
        for day in sorted(set(files) | set(sums)):
            if day >= today or not _ok_day(day):
                continue                             # today is not over
            if day in files:
                s = opt._day_summary(files[day], day)
            else:                                    # the day file is gone, its summary is still here
                s = read_json(sums[day], None)     # (an older format is still good for these numbers)
                s = s if isinstance(s, dict) and isinstance(s.get("state_s"), dict) else None
            if not s:
                continue
            row = day_row(day, s, by_day.get(day, []) if rec_from and day >= rec_from else None,
                          self.temp(day, wdays), day in cleaned)
            if row["rh"] < 0.5:
                continue                             # almost nothing recorded that day
            old = self.rows.get(day)
            if old:
                if row["rh"] < (old.get("rh") or 0) - 0.1:
                    continue
                if row["t"] is None and old.get("t") is not None:
                    row["t"] = old["t"]
                if old.get("cl"):
                    row["cl"] = 1
                if row["st"] is None and old.get("st") is not None:      # start records gone since: keep the numbers
                    row.update(st=old["st"], fail=old.get("fail"), fl=old.get("fl"))
                if old == row:
                    continue
            new.append(row)
        seen = {r["d"] for r in new}
        for day, r in sorted(self.rows.items()):     # older rows: a temperature that became known since
            if day not in seen and r.get("t") is None:
                t = self.temp(day, wdays)
                if t is not None:
                    new.append(dict(r, t=t))
        if new:
            self._write(new)
        return len(new)

    def _write(self, new):
        with self.lock:
            rows = dict(self.rows)
            for r in new:
                rows[r["d"]] = r
            if self.lines + len(new) > len(rows) * 1.5 + 50:         # many old lines: one clean file (atomic)
                try:
                    write_text_atomic(self.path, "".join(json.dumps(rows[d], separators=(",", ":")) + "\n"
                                                         for d in sorted(rows)))     # (counts a failure itself)
                except OSError:
                    try:
                        os.remove(self.path + ".tmp")          # no half file left on a full disk
                    except OSError:
                        pass
                    return
                self.lines = len(rows)
            else:
                try:
                    with open_append(self.path, encoding="utf-8") as fh:
                        for r in new:
                            fh.write(json.dumps(r, separators=(",", ":")) + "\n")
                except OSError as e:
                    C.write_failed(self.path, e, self.log)
                    return
                C.write_ok(self.log)
                self.lines += len(new)
            self.rows = rows
            self.rev += 1

    # ---- the answer for the page
    def feed(self, now=None):
        """/api/longterm (cached; worked out on the web server's thread, never on the loop)."""
        now = now or time.time()
        today = datetime.date.fromtimestamp(now).isoformat()
        wdays = self._wdays()
        marks = F.clean_marks_of(self.settings)
        key = (self.rev, today, json.dumps(marks, sort_keys=True, default=str), json.dumps(earlier_of(self.settings), sort_keys=True), F.correction_of(self.settings),
               len(wdays), json.dumps(self._wcfg(), sort_keys=True, default=str), self.fetch_busy, self.fetch_err)
        k, at, out = self.cache
        if k == key and 0 <= now - at < FEED_CACHE_S:
            return out
        with self.lock:
            rows = dict(self.rows)
        out = build_feed(rows, today, earlier_of(self.settings), F.correction_of(self.settings),
                         lambda d: self.temp(d, wdays), self.normal(), self._normal_state(),
                         sorted({datetime.date.fromtimestamp(m["t"]).isoformat() for m in marks
                                 if "burner" in (m.get("parts") or [])} | {d for d, r in rows.items() if r.get("cl")}))
        self.cache = (key, now, out)
        return out

    def _normal_state(self):
        """ok / off (the outside temperature is turned off) / busy (being fetched now) / err (the last try failed:
        no internet?, again after ARCHIVE_RETRY_S) / wait (not asked yet)."""
        if self.normal():
            return "ok"
        c = self._wcfg()
        if not c.get("enabled") or c.get("lat") is None:
            return "off"
        if self.fetch_busy:
            return "busy"
        if self.fetch_err and self.fetch_place == (c.get("lat"), c.get("lon")):
            return "err"
        return "wait"


def _glob(d, pat):
    import glob
    return sorted(glob.glob(os.path.join(d, pat)))


def first_day(days):
    """The monitor's first day (days sorted): a lone day or two far (60+ days) before the rest is left out - a wrong
    clock once wrote rows into an old day's file."""
    if len(days) >= 4:
        for i in (0, 1):
            if (datetime.date.fromisoformat(days[i + 1]) - datetime.date.fromisoformat(days[i])).days >= 60:
                return days[i + 1]
    return days[0] if days else None


def season_fit(rows):
    """The house's line of one season: its measured days recorded in full (not estimated), mild ones included (they
    give a rough line its base and keep the base below their kg)."""
    return fit_line([(r["dd"], r["kg"]) for r in rows if r.get("m") and (r.get("rh") or 0) >= WHOLE_H])


def build_feed(rows, today, earlier, corr, temp_of, normal, nstate, cleanings):
    """The answer for the page. rows = {day: stored row}; temp_of(day) -> °C or None; normal = 366 values or None.
      days     every day of this season and the last, up to yesterday, as lists (cols): kg (with the correction;
               estimated or None), degree days, estimated (1/0), starts, burning hours, median minutes to flame,
               failed starts, hours recorded
      months   older seasons, one entry a month: kg, days with kg, estimated days, degree days and the normal ones
               over the days with a temperature, starts, hours, median minutes to flame
      seasons  each season: kg, days, estimated days, degree days, normal, the house's line (fit)"""
    yday = (datetime.date.fromisoformat(today) - datetime.timedelta(days=1)).isoformat()
    cur = season_of(today)
    measured = sorted(rows)
    first = first_day(measured)
    nd = (lambda d: normal[md_index(d)]) if normal else (lambda d: None)

    def dd_of(d):                                    # an estimate uses the real degree days, else the normal ones
        x = hdd(temp_of(d))
        return x if x is not None else nd(d)
    fits_m = {}
    for d in measured:                               # the house's line, per season, from the measured days
        r = rows[d]
        t = r.get("t") if r.get("t") is not None else temp_of(d)
        fits_m.setdefault(season_of(d), []).append({"m": 1, "kg": r["kg"] * corr, "dd": hdd(t), "rh": r.get("rh")})
    fits = {y: season_fit(v) for y, v in fits_m.items()}
    base = next((fits[y]["base"] for y in sorted(fits, reverse=True) if "base" in fits[y]), HOT_KG)
    typed = {y: kg for y, kg in earlier.items() if y <= cur}
    even = nstate == "off"                           # the outside temperature is off: spread evenly, total still right
    est, wait = estimate(typed, first, today, dd_of, base, even)
    flat = sorted({season_of(d) for d in est if dd_of(d) is None}) if even else []     # spread evenly
    # older seasons: back to the oldest data, or (for the winters ranked by cold) as far as there are temperatures
    oldest = min([cur - EARLIER_MAX] + [season_of(d) for d in measured] + list(earlier))

    def one(d):
        r = rows.get(d)
        t = (r.get("t") if r and r.get("t") is not None else None)
        t = t if t is not None else temp_of(d)
        x = {"d": d, "dd": hdd(t), "nd": nd(d) if t is not None else None}
        if r:
            x.update(kg=round(r["kg"] * corr, 2), e=0, st=r.get("st"), h=r.get("h"), fl=r.get("fl"),
                     fail=r.get("fail"), rh=r.get("rh"))
        elif d in est:
            x.update(kg=est[d], e=1)
        return x

    days, months, seasons = [], [], []
    for y in range(oldest, cur + 1):
        end = min(f"{y + 1}-06-30", yday)
        if end < f"{y}-07-01":
            all_ = []
        else:
            all_ = [one(d) for d in days_between(f"{y}-07-01", end)]
        if y >= cur - 1:
            days += [[x["d"], x.get("kg"), x["dd"], x.get("e"), x.get("st"), x.get("h"), x.get("fl"), x.get("fail"),
                      x.get("rh")] for x in all_]
        else:
            by = {}
            for x in all_:
                by.setdefault(x["d"][:7], []).append(x)
            for m, xs in sorted(by.items()):
                if any(x.get("kg") is not None for x in xs):     # months with pellets only
                    months.append(_sum(xs, m))
        s = _sum(all_, season_name(y))
        s["s"], s["fit"] = y, fits.get(y, {"n": 0})
        if s["n"] or s["td"] or y >= cur - 1:
            seasons.append(s)
    return {"v": 1, "today": today, "season": cur, "first": first, "corr": corr, "base_c": BASE_C,
            "fit_hdd": FIT_HDD, "fit_need": FIT_NEED,
            "cols": ["d", "kg", "dd", "e", "st", "h", "fl", "fail", "rh"], "days": days, "months": months,
            "seasons": seasons, "normal": normal, "nstate": nstate, "cleanings": cleanings,
            "earlier": {str(y): kg for y, kg in sorted(earlier.items())}, "est_wait": wait, "est_even": flat,
            "est_base": round(base, 2)}


def _sum(xs, name):
    """Totals of some days (one(d) dicts) for a month or a season."""
    kg = [x for x in xs if x.get("kg") is not None]
    td = [x for x in xs if x["dd"] is not None]
    fl = [x["fl"] for x in xs if x.get("fl") is not None]
    st = [x for x in xs if x.get("st") is not None]
    return {"m": name, "kg": round(sum(x["kg"] for x in kg), 1), "n": len(kg), "e": sum(1 for x in kg if x.get("e")),
            "dd": round(sum(x["dd"] for x in td), 1), "nd": round(sum(x["nd"] or 0 for x in td), 1), "td": len(td),
            "st": sum(x["st"] for x in st) if st else None, "h": round(sum(x.get("h") or 0 for x in st), 1) if st else None,
            "fl": round(statistics.median(fl), 1) if fl else None, "fail": sum(x.get("fail") or 0 for x in st) if st else None}
