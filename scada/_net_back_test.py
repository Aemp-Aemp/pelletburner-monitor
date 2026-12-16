"""1.1.1 fixes from 10 days offline: the ash bin and the other one-time reminders are kept when they can not be sent,
the alert retry lines are quiet during an outage, the phone listener's back-off starts over after a stream that
worked and when the internet comes back (notifier or pi-health), it logs once per outage, a "status" sent just before
a restart is still answered (once), and each command and answer is logged without secrets.
Made-up data, no network, no boiler. Run: py scada\\_net_back_test.py"""
import os, sys, time, tempfile, shutil, types
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import burner_features as F
import burner_notify as N
import burner_phone as P

fails = 0
def check(name, cond):
    global fails
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        fails += 1

def no_net(*a, **k):
    raise AssertionError("a test tried to use the network")
N._urlopen = no_net

class Log:
    def __init__(self): self.lines = []
    def __call__(self, *a): self.lines.append(" ".join(str(x) for x in a))

class Backend:
    name = "fake"
    def __init__(self): self.sent, self.down, self.n = [], False, 0
    def send(self, server, topic, title, body, priority="default", tags="", actions=""):
        if self.down:
            raise N.SendError("net", "no connection to the server (URLError)", True)
        self.n += 1
        self.sent.append({"title": title, "body": body})
        return f"own{self.n}"

class Mod:
    def __init__(self):
        self.calls, self.remote_armed = [], True
        self.latest = {"epoch": time.time(), "fields": {"state": 0, "alarm": 0}}
        self.optimiser = None
        self.store = None
    def request_run_mode(self, cmd, source, from_hub=False):
        self.calls.append(cmd)
        return True, "queued", 200

class Mono:
    t = 1000.0
    def __call__(self): return self.t

PIN = "582014"
dirs = []

def make(lang="en", d=None):
    d = d or tempfile.mkdtemp()
    dirs.append(d)
    log = Log()
    st = F.Settings(d, log)
    assert st.update({"ntfy": {"enabled": True, "lang": lang, "cmd_pin": PIN,
                               "events": {"ash": True, "silo_low": True, "pi": True, "net": True}}})[0]
    assert st.update({"ntfy": {"cmd_enabled": True}})[0]
    be, mod = Backend(), Mod()
    nt = N.Notifier(st, mod, d, log, backend=be, sleep=lambda s: None, start=False)
    return d, st, be, mod, nt, log

def pump(nt):
    while not nt.q.empty():
        nt.send_one(nt.q.get(), retries=())

try:
    # ---------------------------------------------------------------- 2. the ash bin alert is kept while offline
    d, st, be, mod, nt, log = make()
    mod.optimiser = types.SimpleNamespace(ash_status=lambda: {"emptied_at": 1234, "full_pct": 92},
                                          health=lambda days: None, report_days=lambda: 30)
    be.down = True
    nt._check_ash(time.time()); pump(nt)
    check("ash bin 92 % while offline: kept, not lost", [x["key"] for x in nt.pending()] == ["ash_bin"]
          and nt.state.get("ash_bin_for") == 1234)
    nt._check_ash(time.time()); pump(nt)
    check("... and not queued twice", len(nt.pending()) == 1)
    be.down = False
    nt.q.put_nowait({"key": "_flush"}); pump(nt)
    check("... sent when the connection is back", len(be.sent) == 1 and "ash" in be.sent[0]["title"].lower()
          and not nt.pending())
    check("all one-time reminders are kept when they fail",
          {"ash_bin", "ash_clean", "ash_plate", "silo_low", "pi_disk", "pi_volt", "pi_hot", "net_weak"} <= N.KEEP)
    check("burner start / stop and the start message are still dropped",
          not ({"burner_start", "burner_stop", "monitor_start", "phone", "test"} & N.KEEP))

    # ---------------------------------------------------------------- 4. alert retry lines quiet during an outage
    d, st, be, mod, nt, log = make()
    be.down = True
    nt.deliver({"key": "burner_start", "title": "t", "body": "b"})          # first failure: the retries are logged
    n_first = sum("new try in" in l for l in log.lines)
    nt.deliver({"key": "burner_stop", "title": "t", "body": "b"})
    n_second = sum("new try in" in l for l in log.lines)
    check(f"retry lines: logged for the first failed message ({n_first}), quiet for the next ones",
          n_first == len(N.Notifier.RETRIES) and n_second == n_first)
    check("one 'failed' line per outage", sum(l.startswith("ntfy: failed") for l in log.lines) == 1)

    # ---------------------------------------------------------------- 3. the notifier wakes the phone listener
    woke = []
    nt.phone = types.SimpleNamespace(net_back=lambda: woke.append(1), actions=lambda: "")
    be.down = False
    nt.deliver({"key": "burner_start", "title": "t", "body": "b"})
    check("a send works again after an outage: the phone listener is woken", woke == [1])
    nt.deliver({"key": "burner_start", "title": "t", "body": "b"})
    check("... once, not at every send", woke == [1])
    import burner_ext as X
    real_nt = X.net_trouble
    try:
        X.net_trouble = lambda *a, **k: {"weak_min": 0, "down_min": 40}
        nt._check_net(time.time())
        check("pi-health 'no internet': no wake", woke == [1])
        X.net_trouble = lambda *a, **k: {"weak_min": 0, "down_min": 0}
        nt._check_net(time.time())
        check("pi-health 'internet back': the phone listener is woken", woke == [1, 1])
        nt._check_net(time.time())
        check("... once", woke == [1, 1])
    finally:
        X.net_trouble = real_nt
    nt.phone = None

    # ---------------------------------------------------------------- 3 + 4. the listener's back-off and log lines
    d, st, be, mod, nt, log = make()
    mono = Mono()
    pc = P.PhoneCommands(nt, mod, log, start=False, mono=mono)
    def fail_open(req, timeout=None, context=None):
        raise OSError("network is unreachable")
    N._urlopen = fail_open
    waits = []
    for _ in range(8):
        waits.append(pc.step()); mono.t += waits[-1]
    check(f"failed tries: short first, capped at 2 min {waits}", waits == [5, 10, 30, 60, 120, 120, 120, 120])
    fl = [l for l in log.lines if "listening on" in l]
    check("one log line for the whole outage", len(fl) == 1 and "failed" in fl[0])
    pc.net_back()
    check("net_back wakes the listener", pc.wake.is_set())
    pc.wake.clear()
    check("after net_back the next failed try waits 5 s again", pc.step() == 5)
    check("... still no new log line (same outage)", sum("listening on" in l for l in log.lines) == 1)

    class Resp:
        """Opens, gives one line, then the read times out (the internet drops again)."""
        def __init__(self, lines, then=None): self.lines, self.then = list(lines), then
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def readline(self, n=-1):
            if self.lines:
                return self.lines.pop(0)
            if self.then:
                raise self.then
            return b""
        def close(self): pass
    N._urlopen = lambda req, timeout=None, context=None: Resp([b'{"event":"open","time":%d}\n' % int(time.time())],
                                                             TimeoutError("timed out"))
    mono.t += 7200
    w = pc.step()
    again = [l for l in log.lines if "listening again" in l]
    check("the stream opens: one 'listening again' line with the outage time", len(again) == 1 and "hours" in again[0])
    check("a stream that opened and then broke: the next try in 5 s (not the old back-off)", w == 5)
    check("... and that new outage is logged once", sum("listening on" in l for l in log.lines) == 2)
    N._urlopen = lambda req, timeout=None, context=None: Resp([b'{"event":"open","time":%d}\n' % int(time.time())])
    check("a stream the server closed: reconnect in 2 s", pc.step() == 2)
    # review 1.1.1: a stream that opens and closes at once (no "open" event) does not reset the back-off
    pc._n = 3
    N._urlopen = lambda req, timeout=None, context=None: Resp([])
    check("a stream closed at once without 'open': the back-off goes on (60 s), no reset", pc.step() == 60 and pc._n == 4)
    # ... but one that stayed open 30 s does (keepalives only)
    class Slow(Resp):
        def readline(self, n=-1):
            mono.t += 20
            return super().readline(n)
    pc._n = 3
    N._urlopen = lambda req, timeout=None, context=None: Slow([b'{"event":"keepalive"}\n', b'{"event":"keepalive"}\n'])
    check("a stream that lived 30 s: the back-off starts over", pc.step() == 2 and pc._n == 0)
    import urllib.error
    def refused(req, timeout=None, context=None):
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, None)
    N._urlopen = refused
    check("the server refuses (429): wait 12 min", pc.step() == P.HTTP_WAIT_S)
    pc.listening = True
    pc.net_back()
    check("net_back does nothing while listening", not pc.wake.is_set())
    pc.listening = False
    N._urlopen = no_net
    check("no command topic in the log", all(st.get("ntfy")["cmd_topic"] not in l for l in log.lines))

    # ---------------------------------------------------------------- 6. a status sent just before a restart
    for lang in ("en", "da"):
        d, st, be, mod, nt, log = make(lang)
        mono = Mono()
        srv0 = 1.7e9
        srv = lambda: srv0 + mono.t
        pc = P.PhoneCommands(nt, mod, log, clock=srv, start=False, mono=mono)
        check(f"{lang}: the listener asks from 5 min before its start", pc.since == str(int(srv() - P.MAX_AGE_S)))
        pc.handle({"event": "open", "time": srv()})
        r = pc.handle({"event": "message", "id": f"a{lang}", "time": int(srv() - 120), "message": "status"})
        pump(nt)
        check(f"{lang}: a status sent 2 min before the start is answered", r == "status" and len(be.sent) == 1)
        check(f"{lang}: logged: the command received and the answer sent",
              any(l == "# phone commands: got status (2 min old)" for l in log.lines)
              and "ntfy: sent phone status (ok)" in log.lines)
        r = pc.handle({"event": "message", "id": f"b{lang}", "time": int(srv() - 200), "message": "start"})
        check(f"{lang}: a start sent before the start is still not acted on", r == "old" and not mod.calls)
        r = pc.handle({"event": "message", "id": f"c{lang}", "time": int(srv() - 400), "message": "status"})
        check(f"{lang}: a status older than 5 min before the start is not answered", r == "old")
        # the program restarts (an update) within the 5 minutes: the same status is not answered twice
        mono.t += 60
        nt2 = N.Notifier(st, mod, d, log, backend=be, sleep=lambda s: None, start=False)
        pc2 = P.PhoneCommands(nt2, mod, log, clock=srv, start=False, mono=mono)
        pc2.handle({"event": "open", "time": srv()})
        r = pc2.handle({"event": "message", "id": f"a{lang}", "time": int(srv() - 180), "message": "status"})
        check(f"{lang}: after another restart the status answered before is not answered again", r == "old")
        r = pc2.handle({"event": "message", "id": f"d{lang}", "time": int(srv() - 30), "message": "status"})
        pump(nt2)
        check(f"{lang}: a newer one is", r == "status" and len(be.sent) == 2)
        code_lines = len(log.lines)
        pc2.handle({"event": "message", "id": f"e{lang}", "time": int(srv()), "message": "start"}); pump(nt2)
        code = pc2.pending["code"]
        pc2.handle({"event": "message", "id": f"f{lang}", "time": int(srv()), "message": f"{code} {PIN}"}); pump(nt2)
        new = log.lines[code_lines:]
        check(f"{lang}: start + code reply logged as received, answers logged as sent",
              "# phone commands: got start" in new and "# phone commands: got a code reply" in new
              and "ntfy: sent phone ask_start (ok)" in new and "ntfy: sent phone done_start (ok)" in new)
        check(f"{lang}: no PIN and no code in the log", all(PIN not in l and code not in l for l in log.lines))
finally:
    N._urlopen = no_net
    for d in dirs:
        shutil.rmtree(d, ignore_errors=True)
print("ALL OK" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
