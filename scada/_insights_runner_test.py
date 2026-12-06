"""The Discoveries run (burner_responder.InsightsRunner) never holds up the serial loop: tick() only starts a helper
thread, the cards are built in a separate process, at most once an hour, and soon after a start only when the
saved cards are missing or old. Synthetic data (scada/_synth.py)."""
import os, sys, time, tempfile, shutil

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))
import _synth
import burner_responder as R

FAILED = 0


def check(name, cond):
    global FAILED
    print(("PASS " if cond else "FAIL ") + name)
    FAILED += 0 if cond else 1


TMP = tempfile.mkdtemp(prefix="insights_runner_")
d = _synth.make_data(os.path.join(TMP, "data"), days=3)
SCRIPT = os.path.join(HERE, "insights_gen.py")
now = [1000.0]
mono = lambda: now[0]
logs = []

# no insights.json yet: the first run comes FIRST_S after the start
run = R.InsightsRunner(SCRIPT, d, logs.append, mono=mono)
check("no cards yet: first run 2 min after the start", run.next == 1000.0 + run.FIRST_S)
check("not due yet: tick does nothing", run.tick() is False and not run.busy)
now[0] += run.FIRST_S
t = time.perf_counter()
started = run.tick()
dt = time.perf_counter() - t
check(f"due: tick starts the run and returns at once ({dt * 1000:.1f} ms)", started and dt < 0.05)
worst, again, n, t_end = 0.0, False, 0, time.time() + 120
while run.busy and time.time() < t_end:            # the serial loop keeps ticking while the run goes on
    now[0] += 3601 if n == 5 else 0                 # even when the next hour is due meanwhile
    t = time.perf_counter()
    again = again or run.tick()
    worst = max(worst, time.perf_counter() - t)
    n += 1
    time.sleep(0.01)
check(f"while it runs ({n} ticks), tick never waits ({worst * 1000:.2f} ms at most) and starts no second run",
      n > 5 and worst < 0.01 and not again and not run.busy)
out = os.path.join(d, "insights.json")
check("the run wrote insights.json in the data folder", os.path.exists(out))
check(f"the run is logged ({logs})", any("cards from" in x for x in logs) and not any("error" in x for x in logs))
check("next run an hour after the start of this one", run.next == 1000.0 + run.FIRST_S + run.EVERY_S)

# fresh cards on disk: after a restart the next run waits until they are an hour old
os.utime(out, (time.time() - 600, time.time() - 600))
run2 = R.InsightsRunner(SCRIPT, d, logs.append, mono=mono)
check("fresh cards: next run when they turn an hour old", abs(run2.next - (now[0] + 3000)) < 5)
os.utime(out, (time.time() - 7200, time.time() - 7200))
run3 = R.InsightsRunner(SCRIPT, d, logs.append, mono=mono)
check("old cards: run 2 min after the start", run3.next == now[0] + run3.FIRST_S)

# a broken run is logged and the next one still comes
logs.clear()
bad = R.InsightsRunner(os.path.join(TMP, "missing.py"), d, logs.append, mono=mono)
now[0] = bad.next
bad.tick()
for _ in range(100):
    if not bad.busy:
        break
    time.sleep(0.1)
check(f"a failing run is logged ({logs[-1:]})", any("insights error" in x for x in logs) and not bad.busy)

# an error while the child runs: the child is killed, not left running on its own
import subprocess
slow = os.path.join(TMP, "slow.py")
with open(slow, "w") as fh:
    fh.write("import time\ntime.sleep(60)\n")
kids, RealPopen = [], subprocess.Popen


class BoomPopen(RealPopen):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        kids.append(self)

    def communicate(self, *a, **k):
        if k.get("timeout"):
            raise RuntimeError("made-up error")
        return super().communicate(*a, **k)


subprocess.Popen = BoomPopen
try:
    logs.clear()
    boom = R.InsightsRunner(slow, d, logs.append, mono=mono)
    now[0] = boom.next
    boom.tick()
    for _ in range(100):
        if not boom.busy:
            break
        time.sleep(0.1)
finally:
    subprocess.Popen = RealPopen
check(f"an error during the run kills the child ({logs[-1:]})",
      kids and kids[0].poll() is not None and not boom.busy and any("made-up error" in x for x in logs))

# no thread could be started: not stuck as busy
class NoThread:
    def __init__(self, *a, **k): pass
    def start(self): raise RuntimeError("can't start new thread")


RealThread, R.threading.Thread = R.threading.Thread, NoThread
try:
    nt = R.InsightsRunner(slow, d, logs.append, mono=mono)
    now[0] = nt.next
    try:
        nt.tick()
        raised = False
    except RuntimeError:
        raised = True
finally:
    R.threading.Thread = RealThread
check("no thread: tick raises (the loop logs it) and is not stuck busy", raised and not nt.busy)

shutil.rmtree(TMP, ignore_errors=True)
print("FAILED:", FAILED)
sys.exit(1 if FAILED else 0)
