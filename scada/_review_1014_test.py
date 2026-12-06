"""Night review of 1.0.13, fixed in 1.0.14 (no hardware, made-up data, a few seconds):
idle page connections time out, the counters warning from the history files and on /status.json, restart notices,
the Notifier's 1-min step on the monotonic clock, and the shared counters texts on /home and /classic."""
import datetime, json, os, socket, sys, tempfile, time, urllib.request
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import burner_common as C
import burner_features as F
import burner_notify as N
import burner_responder as R

FAILED = 0


def check(name, cond, extra=""):
    global FAILED
    print(("PASS " if cond else "FAIL ") + name + (("  " + str(extra)) if extra and not cond else ""), flush=True)
    FAILED += 0 if cond else 1


LOG = []
log = LOG.append

# ---------------------------------------------------------------- S1: an idle connection ends (handler timeout)
PORT = 8857
mod = R.Module(0x01)
srv = R.start_http(mod, PORT, lambda *a: None)
H = srv.RequestHandlerClass
check("page server: idle connections time out after 30 s", H.timeout == 30)
H.timeout = 1                                       # the same mechanism, quicker for the test
s = socket.create_connection(("127.0.0.1", PORT), timeout=10)
t0 = time.monotonic()
try:
    got = s.recv(100)                               # sends nothing: the server closes it
except OSError:
    got = b""
s.close()
check(f"an idle socket is closed by the server ({time.monotonic() - t0:.1f} s)", got == b"" and time.monotonic() - t0 < 8)
with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/status.json", timeout=5) as r:
    st = json.loads(r.read())
check("normal requests still work", r.status == 200 and st.get("version"))
check("no counters note on /status.json while all is well", "silo_bad" not in st)

# ---------------------------------------------------------------- the counters note on /status.json (for /classic)
d = tempfile.mkdtemp(prefix="pb_1014_")
sets = F.Settings(d, log)
sets.set_internal("counters", "silo_bad", {"at": 1, "ign_from": 20, "ign_to": 10, "off": 50.0})
mod.settings = sets
check("/status.json has silo_bad while the counters note is on", (mod.feed_snapshot().get("silo_bad") or {}).get("off") == 50.0)
sets.set_internal("counters", "silo_bad", None)
check("... and not after the silo was set", "silo_bad" not in mod.feed_snapshot())
mod.settings = None
srv.shutdown()

# ---------------------------------------------------------------- S3: first start, the counters from the history files
DAY = datetime.date.today()


def hist(dd, day, rows):
    with open(os.path.join(dd, f"hist-{day.isoformat()}.jsonl"), "a", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")


def day_rows(day, ign, silo, n=30, kg=0.1, at="08:00"):
    t = datetime.datetime.combine(day, datetime.time.fromisoformat(at)).timestamp()
    out = []
    for i in range(n):
        out.append({"epoch": t + 10 * i, "state": 4, "ignitions": ign, "silo_kg": round(silo - kg * i, 1)})
    return out


def watch(dd):
    """A start: the history check runs in the background; its result is taken by the next live row."""
    st_ = F.Settings(dd, log)
    evs = []
    cw = F.CounterWatch(st_, log, evs.append, dd)
    if cw._thread:
        cw._thread.join(10)
    cw._apply_history()
    return st_, cw, evs


# a normal install: the starts only go up, the silo goes down (and once up: set by the owner)
dd = tempfile.mkdtemp(prefix="pb_1014_")
for k in range(10):
    day = DAY - datetime.timedelta(days=10 - k)
    hist(dd, day, day_rows(day, 100 + 4 * k, 300 - 10 * k))
hist(dd, DAY - datetime.timedelta(days=3), day_rows(DAY - datetime.timedelta(days=3), 128, 500, at="20:00"))  # refilled
st_, cw, evs = watch(dd)
c = st_.get("counters")
check("history, normal install: nothing noted, the last values kept", c["silo_bad"] is None and c["ign"] == 136
      and cw.ign == 136 and cw.silo == c["silo"])
cw.on_row({"epoch": 1, "ignitions": 136, "silo_kg": c["silo"]})
check("... and no warning", evs == [])

# a jump back in the history (as on a real Pi), nothing set after it: noted once, with the size of the jump
dd = tempfile.mkdtemp(prefix="pb_1014_")
for k in range(6):
    day = DAY - datetime.timedelta(days=6 - k)
    hist(dd, day, day_rows(day, 200 + k, 300 - 10 * k))
day = DAY - datetime.timedelta(days=1)
hist(dd, day, day_rows(day, 180, 340, at="12:00"))   # the board restored an old snapshot: starts back, silo +90
st_, cw, evs = watch(dd)
bad = st_.get("counters")["silo_bad"]
check(f"history: a jump back is caught {bad}", bad and bad["ign_from"] == 205 and bad["ign_to"] == 180
      and abs(bad["off"] - 92.9) < 0.01)
check("silo-low uses the kg without the jump", abs(C.silo_trusted(st_, 337.1) - 244.2) < 0.01)
cw.on_row({"epoch": 2, "ignitions": 180, "silo_kg": 337.1})
cw.on_row({"epoch": 12, "ignitions": 180, "silo_kg": 337.0})
w = [e for e in evs if e.get("kind") == "counters_back"]
check("history: one warning for the page, with the shared text", len(w) == 1
      and w[0]["text"].startswith("The boiler lost power and its counters went back."))
st2, cw2, evs2 = watch(dd)
check("the next start does not look again (the counters are saved)", st2.get("counters")["silo_bad"] == bad
      and cw2._tell is None and evs2 == [], (st2.get("counters"), bad, cw2._tell, evs2))

# an install that ran 1.0.13 (counters saved, its first value was already the restored one): looked at once
for f in os.listdir(dd):
    if f.startswith("settings"):
        os.remove(os.path.join(dd, f))
s13 = F.Settings(dd, log)
s13.set_internal("counters", "ign", 181)
s13.set_internal("counters", "silo", 336.0)
st_, cw, evs = watch(dd)
c = st_.get("counters")
check("1.0.13 install: the history is looked at once, the saved values are kept",
      c["silo_bad"] and abs(c["silo_bad"]["off"] - 92.9) < 0.01 and c["ign"] == 181 and c["silo"] == 336.0
      and c["hist_checked"] is True and F.Settings(dd, log).get("counters")["hist_checked"] is True)

# two jumps: the sizes add up (as live)
hist(dd, DAY, day_rows(DAY, 180, 330, at="09:00") + day_rows(DAY, 175, 345, n=3, at="10:00"))
st_, cw, evs = watch(tempfile.mkdtemp(prefix="pb_1014_"))
check("no history: nothing noted, nothing saved", st_.get("counters")["ign"] is None and st_.get("counters")["silo_bad"] is None)
for f in os.listdir(dd):                            # a first start again (no saved counters)
    if f.startswith("settings"):
        os.remove(os.path.join(dd, f))
st_, cw, evs = watch(dd)
bad = st_.get("counters")["silo_bad"]
check(f"history: two jumps add up {bad}", bad and abs(bad["off"] - (92.9 + 345 - 327.1)) < 0.01)

# a jump, then the owner set the silo (while running, or while the monitor was off): nothing noted
dd = tempfile.mkdtemp(prefix="pb_1014_")
d1, d2 = DAY - datetime.timedelta(days=2), DAY - datetime.timedelta(days=1)
hist(dd, d1, day_rows(d1, 200, 300) + day_rows(d1, 180, 380, at="12:00") + day_rows(d1, 180, 250, at="12:05"))
st_, cw, evs = watch(dd)
check("history: a jump, then the silo set (close rows): nothing noted", st_.get("counters")["silo_bad"] is None)
dd = tempfile.mkdtemp(prefix="pb_1014_")
hist(dd, d1, day_rows(d1, 200, 300) + day_rows(d1, 180, 380, at="12:00"))
hist(dd, d2, day_rows(d2, 182, 420))                 # set while the monitor was off: a rise, starts not back
st_, cw, evs = watch(dd)
check("history: a jump, then a rise across a gap (set while off): nothing noted", st_.get("counters")["silo_bad"] is None)
dd = tempfile.mkdtemp(prefix="pb_1014_")
hist(dd, d1, day_rows(d1, 200, 300) + day_rows(d1, 180, 380, at="12:00"))
hist(dd, d2, day_rows(d2, 182, 360))                 # 20 kg burned while the monitor was off: not a set
st_, cw, evs = watch(dd)
check("history: a jump, then a drop across a gap (burned while off): still noted", st_.get("counters")["silo_bad"] is not None)
dd = tempfile.mkdtemp(prefix="pb_1014_")
old = DAY - datetime.timedelta(days=20)
hist(dd, old, day_rows(old, 200, 300) + day_rows(old, 180, 380, at="12:00"))
hist(dd, d2, day_rows(d2, 182, 360))
st_, cw, evs = watch(dd)
check("history: all kept days are read (a jump 20 days ago is found)", st_.get("counters")["silo_bad"] is not None
      and st_.get("counters")["ign"] == 182)
dd = tempfile.mkdtemp(prefix="pb_1014_")
with open(os.path.join(dd, f"hist-{d2.isoformat()}.jsonl"), "w", encoding="utf-8") as fh:
    fh.write('{"epoch": 1, "ignitions": 50, "silo_kg": 10}\n{"epoch": 2, "ignit\x00\x00\n[1,2]\n{"epoch": 3, "ignitions": "x"}\n')
st_, cw, evs = watch(dd)
check("history: broken lines are skipped, no error", st_.get("counters")["ign"] == 50 and st_.get("counters")["silo_bad"] is None)

# the check runs in the background and its result is taken by the next live row (never two writers)
dd = tempfile.mkdtemp(prefix="pb_1014_")
hist(dd, d1, day_rows(d1, 200, 300) + day_rows(d1, 180, 380, at="12:00"))
st_ = F.Settings(dd, log)
cw = F.CounterWatch(st_, log, None, dd)
cw._thread.join(10)
check("background check: nothing saved before a live row", st_.get("counters")["silo_bad"] is None
      and st_.get("counters")["hist_checked"] is False and cw._hist is not None)
cw.on_row({"epoch": 5, "ignitions": 180, "silo_kg": 377.1})
check("... the live row takes it", st_.get("counters")["silo_bad"] is not None and st_.get("counters")["hist_checked"] is True)
dd = tempfile.mkdtemp(prefix="pb_1014_")
hist(dd, d1, day_rows(d1, 200, 300) + day_rows(d1, 180, 380, at="12:00"))
st_ = F.Settings(dd, log)
st_.set_internal("counters", "ign", 180); st_.set_internal("counters", "silo", 380.0)
st_.set_internal("counters", "silo_bad", {"at": 1, "ign_from": 200, "ign_to": 180, "off": 80.0})
cw = F.CounterWatch(st_, log, None, dd)
cw._thread.join(10)
cw._hist, held = None, cw._hist                     # a live set comes before the result is taken
cw.on_row({"epoch": 5, "ignitions": 180, "silo_kg": 377.0})
cw.on_row({"epoch": 15, "ignitions": 180, "silo_kg": 250.0})
cw._hist = held
cw.on_row({"epoch": 25, "ignitions": 180, "silo_kg": 249.9})
check("... a silo set seen live is not undone by the older jump in the history", st_.get("counters")["silo_bad"] is None)
C.REPLAY = True
dd = tempfile.mkdtemp(prefix="pb_1014_")
hist(dd, d1, day_rows(d1, 200, 300) + day_rows(d1, 180, 380, at="12:00"))
cw = F.CounterWatch(F.Settings(dd, log), log, None, dd)
check("replay: no history check", cw._thread is None)
C.REPLAY = False

# ---------------------------------------------------------------- Notifier: restart notices, 1-min step
nm = type("M", (), {"latest": None, "tracker": None, "store": None})()
nd = tempfile.mkdtemp(prefix="pb_1014_")
ns = F.Settings(nd, log)


class Be:
    def __init__(self): self.sent = []
    def send(self, *a, **k): self.sent.append(a); return True


n = N.Notifier(ns, nm, nd, log, backend=Be(), sleep=lambda s: None, start=False)
said = []
n.notify = lambda key, **k: said.append(key)
n.on_event({"type": "transition", "from": None, "to": 3, "epoch": 1, "at_start": True})   # unknown before: nothing
n.on_event({"type": "transition", "from": 0, "to": 6, "epoch": 1, "at_start": True})      # alarm: the alarm check's
check("found at restart: nothing for an unknown earlier state or an alarm", said == [], said)
n.on_event({"type": "transition", "from": 0, "to": 4, "epoch": 1, "at_start": True})
n.on_event({"type": "transition", "from": 4, "to": 0, "epoch": 1, "at_start": True})
check("found at restart: its own 'found at restart' messages", said == ["burner_start_found", "burner_stop_found"], said)
check("... worded so (EN + DA)", N.message("burner_stop_found", "en")[0] == "Burner stopped (found at restart)"
      and N.message("burner_stop_found", "da")[0] == "Brænderen var stoppet (fundet ved genstart)"
      and "found at restart" in N.message("burner_start_found", "en")[0]
      and "fundet ved genstart" in N.message("burner_start_found", "da")[0])
check("... switched with the normal start / stop alerts", N.SWITCH["burner_start_found"] == "burner_start"
      and N.SWITCH["burner_stop_found"] == "burner_stop")
said.clear()
n.on_event({"type": "transition", "from": 0, "to": 2, "epoch": 2})
n.on_event({"type": "transition", "from": 4, "to": 0, "epoch": 3})
check("a live start and stop still do", said == ["burner_start", "burner_stop"], said)

pis = []
n._check_pi = lambda now: pis.append(now)
n._check_net = lambda now, mono: None
n._check_ash = lambda now: None
n._check_daily = lambda now: None
T, M = 1.0e9, 5000.0
n.check(T, M)
n.check(T + 30, M + 30)
n.check(T - 3600, M + 61)                          # the wall clock stepped back an hour: the Pi check still runs
check(f"Notifier: the 1-min step runs on the monotonic clock ({len(pis)} checks)", len(pis) == 2)
n.check(T + 3600, M + 70)                          # a step forward does not make extra checks
check("... and a step forward makes no extra one", len(pis) == 2)

# ---------------------------------------------------------------- the same counters texts on /home and /classic
home = open(os.path.join(HERE, "home.html"), encoding="utf-8").read()
dash = open(os.path.join(HERE, "dashboard.html"), encoding="utf-8").read()
EN = "The boiler lost power and its counters went back. Set the silo content on the boiler again."
DA = "Kedlen mistede strøm, og dens tællere gik tilbage. Indstil siloens indhold på kedlen igen."
check("counters text: the same EN and DA words on both pages", all(x in home and x in dash for x in (EN, DA))
      and "restarted and its counters" not in dash)
check("/classic silo tile: a hint while the counters note is on", 'siloBad?t("silo_back")' in dash
      and dash.count("silo_back:") == 2 and "siloBad=!!j.silo_bad" in dash)

print("FAILED:", FAILED)
sys.exit(1 if FAILED else 0)
