"""1.0.13 burner logic after power cuts and clock steps (made-up times in the year 2000, no real readings):
a restart during a start, the state found at a restart, clock steps, rows that go back in time, the boiler's
counters going back, the pellet sum over deleted day files, and the heating plan's stop limit per burn.
Run: py scada\\_burn_logic_test.py"""
import os, sys, tempfile, datetime, time, glob
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import burner_common as C
import burner_ext as X
import burner_features as F
import burner_notify as N

fails = 0
def check(name, cond):
    global fails
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        fails += 1


class Clk:
    t = 0.0          # wall clock (time.time)
    m = 1000.0       # monotonic clock (burner_common.MONO)
CLK = Clk()
time.time = lambda: CLK.t
C.MONO = lambda: CLK.m
LOG = []
log = LOG.append


def at(day, hhmm):
    return datetime.datetime.strptime(f"2000-01-{day:02d} {hhmm}", "%Y-%m-%d %H:%M:%S").timestamp()


class Mod:
    latest = None
    latest_cfg = {"raw": {"014": 40, "017": 800}, "fields": {}}
    def __init__(self):
        self.events = []
    def note_event(self, ev):
        self.events.append(ev)


class Monitor:
    """The parts of the monitor that see the rows, in the order the responder calls them."""
    def __init__(self, d, mod=None):
        self.store = X.Store(d, 30, log)
        self.settings = F.Settings(d, log)
        self.tracker = X.Tracker(self.store)
        self.evs = []
        self.tracker.listeners.append(self.evs.append)
        self.mod = mod or Mod()
        self.ign = F.IgnitionLog(self.settings, self.tracker, self.mod, d, log)

    def row(self, st, flame=0, ign=100, silo=300.0, **kw):
        r = dict({"epoch": CLK.t, "state": st, "alarm": 0, "flame": flame, "ignitions": ign, "silo_kg": silo}, **kw)
        self.store.add_raw(r)
        self.ign.on_row(r)
        self.store.add_row(r)
        self.tracker.on_row(r, [r])
        return r

    def run(self, st, secs, step=2, **kw):
        for _ in range(int(secs / step)):
            self.row(st, **kw)
            CLK.t += step
            CLK.m += step


def light(m, flame_after=210, lit_for=900):
    """STOPPET, a start at the current time + 10 s, lighting from +36 s, flame `flame_after` s into the lighting."""
    m.run(0, 10)
    m.run(2, 26)
    m.run(3, flame_after)
    m.run(3, lit_for - flame_after, flame=40)


# ---------------------------------------------------------------- 3) a restart (power cut) during a start
d = tempfile.mkdtemp()
CLK.t, CLK.m = at(3, "13:00:00"), 1000.0
m = Monitor(d)
t_start = CLK.t + 10
light(m)
check("no record while lighting", m.ign.records == [] and m.ign.cur is not None)
last_before = CLK.t - 2
CLK.t -= 26                                        # the power cut: the Pi boots with its clock 26 s behind
CLK.m = 5.0                                        # (and a new monotonic clock)
m2 = Monitor(d)
check("the open start is carried on", m2.ign.cur is not None and m2.ign.cur.get("reopened")
      and m2.ign.cur["flame_s"] is not None and abs(m2.ign.cur["flame_s"] - 210) <= 2)
m2.run(4, 60, flame=40)                            # the boiler came back burning
tn = [e for e in m2.evs if e.get("type") == "transition"]
check("the state found at the restart is logged once (IGNITION -> DRIFT, at_start)",
      [(e["from"], e["to"], bool(e.get("at_start"))) for e in tn] == [(3, 4, True)])
recs = C.rows_of(os.path.join(d, "ignitions.jsonl"))
check("one record for the start, with the right time to flame",
      len(recs) == 1 and recs[0]["epoch"] == t_start and recs[0]["result"] == "ok" and abs(recs[0]["flame_s"] - 210) <= 2
      and recs[0].get("restart") and recs[0]["cfg"].get("014") == 40)
check("the record's time to DRIFT is close to the real one", abs(recs[0]["minutes"] * 60 - (last_before - t_start)) < 40)
# a second restart while still burning: nothing new
m3 = Monitor(d)
m3.run(4, 60, flame=40)
check("normal restart: no transition, no second record",
      [e for e in m3.evs if e.get("type") == "transition"] == [] and len(m3.ign.records) == 1 and m3.ign.cur is None)
m3.run(0, 10)
stop = [e for e in m3.evs if e.get("type") == "transition"][-1]
check("the stop counts DRIFT from the restart, not from the first row after it",
      stop["to"] == 0 and stop["dwell_s"] > 100)

# a normal restart (update) while lighting: one record, from the saved rows plus the live ones
d = tempfile.mkdtemp()
CLK.t, CLK.m = at(4, "09:00:00"), 1000.0
m = Monitor(d)
t_start = CLK.t + 10
m.run(0, 10); m.run(2, 26); m.run(3, 100)
m2 = Monitor(d)
m2.run(3, 110); m2.run(3, 300, flame=40); m2.run(4, 20, flame=40)
recs = C.rows_of(os.path.join(d, "ignitions.jsonl"))
check("restart while lighting, no state change: one record, time to flame over the restart",
      len(recs) == 1 and recs[0]["epoch"] == t_start and abs(recs[0]["flame_s"] - 210) <= 4
      and [e["to"] for e in m2.evs if e.get("type") == "transition"] == [4])
# a start older than REOPEN_MAX_S is not carried on
d = tempfile.mkdtemp()
CLK.t, CLK.m = at(5, "09:00:00"), 1000.0
m = Monitor(d)
m.run(0, 10); m.run(2, 26); m.run(3, 60)
CLK.t += F.IgnitionLog.REOPEN_MAX_S + 60
m2 = Monitor(d)
check("a start from hours ago is not carried on", m2.ign.cur is None)
# a restart finds a start that began while the monitor was off (OPSTART after STOPPET, IGNITION after WAITING):
# its start time is not known, so no record (one from the restart time would give a too short time to flame)
for before, found in ((0, 2), (1, 3)):
    d = tempfile.mkdtemp()
    CLK.t, CLK.m = at(5, "12:00:00"), 1000.0
    m = Monitor(d)
    m.run(4, 10, flame=40)                         # a burn ends, so the saved log has a last state
    m.run(before, 30)
    CLK.t += 600
    m2 = Monitor(d)
    m2.run(found, 20)
    m2.run(3, 100)
    m2.run(3, 60, flame=40)
    m2.run(4, 20, flame=40)
    tn = [(e["from"], e["to"], bool(e.get("at_start"))) for e in m2.evs if e.get("type") == "transition"]
    check(f"restart finds state {found} after {before}: no start record from the restart time",
          tn[0] == (before, found, True) and m2.ign.records == [] and m2.ign.cur is None)
# saved in OPSTART, found in IGNITION: one record (from the real start), but no time to flame
d = tempfile.mkdtemp()
CLK.t, CLK.m = at(5, "15:00:00"), 1000.0
m = Monitor(d)
t_start = CLK.t + 10
m.run(0, 10); m.run(2, 26)
CLK.t += 120
m2 = Monitor(d)
m2.run(3, 60); m2.run(3, 60, flame=40); m2.run(4, 20, flame=40)
recs = C.rows_of(os.path.join(d, "ignitions.jsonl"))
check("lighting began while off: one record from the real start, time to flame unknown",
      len(recs) == 1 and recs[0]["epoch"] == t_start and recs[0]["flame_s"] is None and recs[0].get("ign_unknown"))

# ---------------------------------------------------------------- 2) a clock step (time sync) during a start
d = tempfile.mkdtemp()
CLK.t, CLK.m = at(6, "17:15:00"), 1000.0
m = Monitor(d)
m.run(0, 10)
t_start = CLK.t
m.run(2, 26)
m.run(3, 600)
CLK.t += 300                                       # the time sync sets the clock 300 s forward
m.run(3, 34 * 60 - 26 - 600, flame=40)
m.run(4, 10, flame=40)
recs = C.rows_of(os.path.join(d, "ignitions.jsonl"))
check("clock step: the start takes 34 min, not 39", len(recs) == 1 and abs(recs[0]["minutes"] - 34.0) < 0.1
      and recs[0].get("clock_step_s") == 300)
check("clock step: time to flame without the step", abs(recs[0]["flame_s"] - 600) <= 2)
dr = [e for e in m.evs if e.get("type") == "transition" and e["to"] == 4][0]
check("clock step: the time in IGNITION without the step", abs(dr["dwell_s"] - (34 * 60 - 26)) <= 3)

# ---------------------------------------------------------------- 2) rows that go back in time
T = at(7, "13:00:00")
rows = ([{"epoch": T + i, "state": 3, "flame": 30} for i in range(0, 120, 2)]
        + [{"epoch": T + 80 + i, "state": 4, "flame": 40, "power_pct": 50, "fuel_gph": 3000} for i in range(0, 240, 2)])
check("forward_rows: the rows that go back are left out",
      all(a["epoch"] <= b["epoch"] for a, b in zip(list(C.forward_rows(rows)), list(C.forward_rows(rows))[1:]))
      and len(list(C.forward_rows(rows))) == 161)          # (a row at the very same time is kept)
far = [{"epoch": T + i} for i in range(0, 50, 10)] + [{"epoch": T + 9 * 86400}] \
    + [{"epoch": T + 50 + i} for i in range(0, 50, 10)]
got = [r["epoch"] - T for r in C.forward_rows(far)]
check(f"forward_rows: one row far ahead (clock wrong for a moment) is left out, the rest go on {got}",
      got == [0, 10, 20, 30, 40, 50, 60, 70, 80, 90])
gap = [{"epoch": T}, {"epoch": T + 3 * 86400}, {"epoch": T + 3 * 86400 + 10}, {"epoch": T + 5}]
got = [r["epoch"] - T for r in C.forward_rows(gap)]
check(f"forward_rows: a real gap of days (the next row agrees) goes on from there {got}",
      got == [0, 3 * 86400 + 10])
Rw = type("Rw", (), {"__init__": lambda self, e: setattr(self, "epoch", e)})
got = [r.epoch for r in C.forward_rows([Rw(1.0), Rw(3.0), Rw(2.0), Rw(4.0)], key=lambda r: r.epoch)]
check(f"forward_rows: key= for Row objects (the Discoveries) {got}", got == [1.0, 3.0, 4.0])
s = F.summarise_rows(rows)
check("summary: no time below zero, one change to DRIFT (no false flips)",
      all(v >= 0 for v in s["state_s"].values()) and s["starts"] == 0 and s["rescues"] == 0
      and abs(s["state_s"]["3"] - 118) < 1 and abs(s["state_s"]["4"] - 238) < 1)
mixed = sorted(rows, key=lambda r: r["epoch"])
flips = sum(1 for a, b in zip(mixed, mixed[1:]) if a["state"] != b["state"])
check("(sorting them by time would have made false state changes)", flips > 1)
recs = F.ignition_records([{"epoch": T - 40, "state": 0}, {"epoch": T - 30, "state": 2}] + rows)
check("start records from such rows: one, ok", len(recs) == 1 and recs[0]["result"] == "ok")
lx = F.lux_samples_from_rows(rows)
check("flame samples from such rows: no error", isinstance(lx, list))
dd = tempfile.mkdtemp()
st = X.Store(dd, 30, log)
for r in rows:
    st.add_row(r)
got = st.load_rows(1000)
check("saved history loads without the rows that go back", len(got) == 161
      and all(a["epoch"] <= b["epoch"] for a, b in zip(got, got[1:])))

# ---------------------------------------------------------------- 4) the boiler's counters go back
d = tempfile.mkdtemp()
CLK.t, CLK.m = at(8, "12:00:00"), 1000.0
m = Monitor(d)
m.run(0, 10, ign=200, silo=290.0)
m.run(0, 10, ign=200, silo=289.0)
check("normal: the boiler's silo kg is used", C.silo_trusted(m.settings, 289.0) == 289.0)
m2 = Monitor(d, m.mod)                             # a power loss: the board restored an old snapshot
m2.run(0, 10, ign=180, silo=370.0)
bad = m2.settings.get("counters")["silo_bad"]
check("counters back: noted once, with the size of the silo jump", bad and bad["off"] == 81.0 and bad["ign_from"] == 200
      and bad["ign_to"] == 180)
w = [e for e in m.mod.events if e.get("type") == "warning" and e.get("kind") == "counters_back"]
check("counters back: one warning for the page", len(w) == 1 and w[0]["source"] == "boiler")
check("counters back: logged once", sum("counters went back" in x for x in LOG) == 1)
check("silo-low uses the kg without the jump", C.silo_trusted(m2.settings, 368.0) == 287.0)
check("kept over a restart", C.silo_trusted(F.Settings(d, log), 370.0) == 289.0)
# the silo-low alert does not use the stale higher number
st_ = F.Settings(d, log)
st_.update({"ntfy": {"enabled": True, "silo_low_kg": 300}})


class Be:
    def __init__(self): self.sent = []
    def send(self, *a, **k): self.sent.append(a); return True


nm = type("M", (), {"latest": None, "tracker": None, "store": None})()
n = N.Notifier(st_, nm, d, log, backend=Be(), sleep=lambda s: None, start=False)
n._set(silo_armed=True)
n._check_silo({"silo_kg": 365})                    # 365 on the boiler = about 284 kg really: below 300
check("silo-low alert from the kg without the jump", not n.state.get("silo_armed"))
m4 = Monitor(d, m.mod)                             # the monitor was down while 6 kg burned: not "set again"
m4.run(0, 10, ign=181, silo=364.0)
check("6 kg burned while the monitor was down: the silo is not taken as set again",
      m4.settings.get("counters")["silo_bad"] is not None and C.silo_trusted(m4.settings, 364.0) == 283.0)
m3 = Monitor(d, m.mod)
m3.run(0, 4, ign=181, silo=364.0)
m3.run(0, 10, ign=181, silo=250.0)                 # the owner set the silo on the boiler
check("owner set the silo: the boiler's kg is used again", m3.settings.get("counters")["silo_bad"] is None
      and C.silo_trusted(m3.settings, 250.0) == 250.0)
check("no second warning", len([e for e in m.mod.events if e.get("kind") == "counters_back"]) == 1)
# 1.0.14: the owner set the silo on the boiler while the monitor was not running (first row of a run)
d5 = tempfile.mkdtemp()
m5 = Monitor(d5)
m5.run(0, 10, ign=200, silo=290.0)
m5b = Monitor(d5, m5.mod)
m5b.run(0, 10, ign=180, silo=370.0)                # counters went back
m5c = Monitor(d5, m5.mod)                          # restart; burned 3 kg, then the owner set 400 kg
m5c.run(0, 10, ign=181, silo=400.0)
check("1.0.14 silo set while the monitor was off (a rise, starts not back): cleared",
      m5c.settings.get("counters")["silo_bad"] is None and C.silo_trusted(m5c.settings, 400.0) == 400.0)
m5d = Monitor(d5, m5.mod)                          # another power loss: starts back AND the kg up: a new jump, not a set
m5d.run(0, 10, ign=170, silo=420.0)
check("1.0.14 a rise WITH the starts going back is a new jump, not a set",
      m5d.settings.get("counters")["silo_bad"] is not None)
m5e = Monitor(d5, m5.mod)                          # restart: only 4 kg higher (rounding, small change): not a set
m5e.run(0, 10, ign=170, silo=424.0)
check("1.0.14 a rise of 5 kg or less at a restart does not clear it",
      m5e.settings.get("counters")["silo_bad"] is not None)
m5f = Monitor(d5, m5.mod)                          # restart after 30 kg burned (a drop): S3 review fix, not a set
m5f.run(0, 10, ign=175, silo=394.0)
check("1.0.14 a drop at a restart (burned while off) still does not clear it",
      m5f.settings.get("counters")["silo_bad"] is not None)

# ---------------------------------------------------------------- 5) pellets: the sum survives deleted day files
d = tempfile.mkdtemp()
store = X.Store(d, 30, log)
CLK.t = at(10, "08:00:00")
for day in range(10, 16):
    for i in range(0, 3600, 10):
        store.add_row({"epoch": at(day, "10:00:00") + i, "state": 4, "power_pct": 50, "fuel_gph": 3000})
sets = F.Settings(d, log)
sets.set_stock(500)                                # at 2000-01-10 08:00
CLK.t = at(16, "12:00:00")
opt = F.Optimiser(sets, store, None, log)
b1 = opt.burned_since(sets.get("pellets")["stock"]["at"])
check("burned since the stock: 6 days of 1.5 kg", abs(b1 - 9.0) < 0.1)
kept = list((sets.get("burn_sum") or {}).values())
check("finished days are added up in settings", len(kept) == 1 and kept[0]["to"] == "2000-01-15" and abs(kept[0]["kg"] - 7.5) < 0.1)
for p in glob.glob(os.path.join(d, "hist-2000-01-1[0-3].jsonl")) + glob.glob(os.path.join(d, "summary-*.json")):
    os.remove(p)                                   # the clean-up deleted the old day files
opt2 = F.Optimiser(F.Settings(d, log), store, None, log)
check("the stock does not rise when old day files are deleted", abs(opt2.burned_since(sets.get("pellets")["stock"]["at"]) - b1) < 0.01)
check("pellet stock: left stays the same", abs(opt2.pellet_stock()["left"] - (500 - b1)) < 0.1)
# an older install (no kept sum): starts one from the files still there
d = tempfile.mkdtemp()
store = X.Store(d, 30, log)
for day in range(10, 13):
    for i in range(0, 3600, 10):
        store.add_row({"epoch": at(day, "10:00:00") + i, "state": 4, "power_pct": 50, "fuel_gph": 3000})
sets = F.Settings(d, log)
sets.data["pellets"]["stock"] = {"kg": 400, "at": at(10, "08:00:00")}
sets.save()
CLK.t = at(13, "12:00:00")
opt = F.Optimiser(F.Settings(d, log), store, None, log)
check("older install: same result as before, sum started", abs(opt.pellet_stock()["burned"] - 4.5) < 0.1
      and list(F.Settings(d, log).get("burn_sum").values())[0]["to"] == "2000-01-12")
# the clock far ahead for a moment: the kept sum goes no further than the newest day file, so no real day is skipped
d = tempfile.mkdtemp()
store = X.Store(d, 30, log)
for day in range(10, 13):
    for i in range(0, 3600, 10):
        store.add_row({"epoch": at(day, "10:00:00") + i, "state": 4, "power_pct": 50, "fuel_gph": 3000})
sets = F.Settings(d, log)
sets.data["pellets"]["stock"] = {"kg": 400, "at": at(10, "08:00:00")}
sets.save()
opt = F.Optimiser(F.Settings(d, log), store, None, log)
st_at = at(10, "08:00:00")
opt.burned_since(st_at, today=datetime.date(2000, 6, 1))
check("future clock: the kept sum stops at the newest day file",
      list(F.Settings(d, log).get("burn_sum").values())[0]["to"] == "2000-01-12")
for i in range(0, 3600, 10):
    store.add_row({"epoch": at(13, "10:00:00") + i, "state": 4, "power_pct": 50, "fuel_gph": 3000})
opt = F.Optimiser(F.Settings(d, log), store, None, log)
check("... and the days after it still count", abs(opt.burned_since(st_at, today=datetime.date(2000, 1, 14)) - 6.0) < 0.1)
# a hand-edited burn_sum with the kg as text: read as a number, no error
d = tempfile.mkdtemp()
with open(os.path.join(d, "settings.json"), "w", encoding="utf-8") as fh:
    fh.write('{"burn_sum": {"1.000": {"to": "2000-01-12", "kg": "12.5"}, "2.000": {"to": "2000-01-12", "kg": "x"}}}')
try:
    bs = F.Settings(d, log).get("burn_sum")
    ok = bs == {"1.000": {"to": "2000-01-12", "kg": 12.5}}
except TypeError:
    ok = False
check("hand-edited burn_sum: kg as text is read, a broken one left out", ok)

# ---------------------------------------------------------------- 7 / 8) the heating plan's stop limit per burn
J = [{"name": "Start 09:00", "start": "09:00", "end": "09:30", "days": list(range(7)), "kind": "start", "stop_pct": 50}]


class WStore:
    def __init__(self, evs): self.evs, self.hist = evs, []
    def _load(self, prefix, n, days=2): return list(self.evs) if prefix == "events" else list(self.hist)


class WMod:
    remote_armed = True
    latest = None
    latest_cfg = {"raw": {}, "fields": {"setpoint_c": 65}}
    store = None


def warm(d, evs=(), new=True):
    s = F.Settings(d, log)
    if new:
        assert s.update({"warm": {"enabled": True, "use_board": False, "stop_pct": 40, "pause_h": 0, "periods": J}})[0]
    mod, sent, ev = WMod(), [], []
    mod.store = WStore(list(evs))
    w = F.WarmMode(s, type("T", (), {"listeners": []})(), mod, lambda c, src: sent.append((c, src)), log, ev.append)
    return w, mod, sent, ev


def wrun(w, mod, st, secs, pw=0, bc=60, step=5):
    for _ in range(int(secs / step)):
        CLK.t += step
        CLK.m += step
        mod.latest = {"epoch": CLK.t, "fields": {"state": st, "power_pct": pw, "alarm": 0, "boiler_c": bc}}
        w.tick()


# 7) burning (started from the phone) when "Start 09:00" begins: the period's 50 % does not stop it
d = tempfile.mkdtemp()
CLK.t = at(17, "08:20:00")
w, mod, sent, ev = warm(d)
wrun(w, mod, 4, 45 * 60, pw=45)                    # 08:20 - 09:05 at 45 %
check("a period does not stop a burn already running with its own 50 %", sent == [] and w.burn_stop is None)
wrun(w, mod, 4, 180, pw=38)
check("that burn still stops at the normal 40 %", sent == [("stop", "warm mode (low power)")])

# 8) the burn started by the period keeps the period's 50 % over a restart
d = tempfile.mkdtemp()
CLK.t = at(18, "08:59:00")
w, mod, sent, ev = warm(d)
wrun(w, mod, 0, 90)
check("the period starts the burn with its 50 %", sent == [("start", "warm mode")] and w.burn_stop == 50)
wrun(w, mod, 2, 60)
wrun(w, mod, 4, 600, pw=80)
w2, mod2, sent2, _ = warm(d, new=False)            # power cut: the program starts again
wrun(w2, mod2, 4, 150, pw=45)
check("after a restart the burn's own 50 % still holds", w2.burn_stop == 50 and sent2 == [("stop", "warm mode (low power)")])
check("... and the stop says so", any("stop at 50 %" in (h.get("why") or "") for h in w2.history))
wrun(w2, mod2, 0, 30)
check("the burn ended: its limit is gone, also in settings",
      w2.burn_stop is None and not F.Settings(d, log).get("warmstate").get("burn_stop"))
# a kept limit whose burn stopped while the program was off is dropped
d = tempfile.mkdtemp()
CLK.t = at(19, "08:59:00")
w, mod, sent, ev = warm(d)
wrun(w, mod, 0, 90)
t_sent = CLK.t
w2, mod2, sent2, _ = warm(d, [{"type": "transition", "from": 4, "to": 0, "epoch": t_sent + 900}], new=False)
CLK.t = t_sent + 1800
wrun(w2, mod2, 4, 60, pw=80)
check("a kept limit is dropped when that burn stopped meanwhile", w2.burn_stop is None)
# a kept limit after the monitor was off more than 10 min: what burns now may be another burn
for gap, kept in ((1800, False), (60, True)):
    d = tempfile.mkdtemp()
    CLK.t = at(21, "08:59:00")
    w, mod, sent, ev = warm(d)
    wrun(w, mod, 0, 90)
    wrun(w, mod, 2, 60)
    wrun(w, mod, 4, 300, pw=80)
    last = CLK.t
    CLK.t = last + gap
    w2, mod2, sent2, _ = warm(d, new=False)
    mod2.store.hist = [{"epoch": last - 10, "state": 4}, {"epoch": last, "state": 4}]
    wrun(w2, mod2, 4, 30, pw=80)
    check(f"monitor off {gap} s while burning: the burn's own limit is " + ("kept" if kept else "dropped"),
          (w2.burn_stop == 50) == kept)
# a new start with the same limit gets its own time (the kept limit belongs to the newest start)
w2._set_burn(50, "P", now=at(21, "10:00:00"))
w2._set_burn(50, "P", now=at(21, "11:00:00"))
check("same limit, new start: burn_at is the new start", w2.burn_at == round(at(21, "11:00:00"))
      and F.Settings(d, log).get("warmstate")["burn_at"] == round(at(21, "11:00:00")))

# 2) warm mode freshness: a clock step is not lost contact
d = tempfile.mkdtemp()
CLK.t = at(20, "12:00:00")
w, mod, sent, ev = warm(d)
wrun(w, mod, 0, 20)
CLK.t += 300                                       # time sync: the clock jumps 5 min, the data is 1 s old
CLK.m += 1
w.last_eval = 0
w.tick()
check("clock step: not 'no fresh data'", w.status["code"] != "no_link")
CLK.m += 70
w.last_eval = 0
w.tick()
check("really no data for 70 s: 'no fresh data'", w.status["code"] == "no_link")

print("ALL OK" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
