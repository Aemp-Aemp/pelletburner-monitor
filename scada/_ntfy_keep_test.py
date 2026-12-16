"""Phone alerts while the internet is down: important messages are kept (ntfy-state.json, at most 50) and sent when
it is back, oldest first, each with the time it happened; low-value ones are dropped; the daily summary is done only
once it was sent; the rate limit counts sends. Also: the update message has its own rate key, the Danish roll-back
text, and the start message's waiting loop (fake sleep). Made-up data, no network. Run: py scada\\_ntfy_keep_test.py"""
import os, sys, json, time, datetime, tempfile, shutil, types
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import burner_features as F
import burner_notify as N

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
    """down=True: every send fails like a missing internet connection."""
    name = "fake"
    def __init__(self): self.sent, self.down = [], False
    def send(self, server, topic, title, body, priority="default", tags="", actions=""):
        if self.down:
            raise N.SendError("net", "no connection to the server (URLError)", True)
        self.sent.append({"title": title, "body": body})
        return None

def make(lang="en", events=None):
    d = tempfile.mkdtemp()
    dirs.append(d)
    st = F.Settings(d, Log())
    ev = dict({"monitor_start": True, "burner_start": True, "daily": True}, **(events or {}))
    assert st.update({"ntfy": {"enabled": True, "lang": lang, "events": ev}})[0]
    be = Backend()
    n = N.Notifier(st, types.SimpleNamespace(latest=None, optimiser=None, store=None), d, Log(), backend=be,
                   sleep=lambda s: None, start=False)
    return d, st, be, n

def pump(n):
    while not n.q.empty():
        n.send_one(n.q.get(), retries=())

dirs = []
try:
    # ---------------------------------------------------------------- kept while down, sent oldest first when back
    d, st, be, n = make()
    be.down = True
    t1 = datetime.datetime.now().replace(hour=14, minute=32, second=0, microsecond=0).timestamp()
    n.notify("link_lost", now=t1, min=6); pump(n)
    n.notify("burner_start", now=t1 + 60, who=""); pump(n)
    n.notify("alarm", now=t1 + 120, code=3, name="Flame lost"); pump(n)
    check("down: the alarm and 'no contact' are kept, 'burner started' is dropped",
          [x["key"] for x in n.pending()] == ["link_lost", "alarm"] and not be.sent)
    saved = json.load(open(os.path.join(d, "ntfy-state.json"), encoding="utf-8"))
    check("kept in ntfy-state.json (survives a restart)", [x["key"] for x in saved["pending"]] == ["link_lost", "alarm"])
    n2 = N.Notifier(st, n.mod, d, Log(), backend=be, sleep=lambda s: None, start=False)
    check("a restart loads them", len(n2.pending()) == 2)
    check("rate limit counts sends: 'no contact' was not sent, so it is not yet counted as sent",
          "link_lost" not in (n.state.get("sent") or {}))
    be.down = False
    n.notify("link_back", now=t1 + 600); pump(n)
    titles = [x["title"] for x in be.sent]
    check("back: kept ones first, oldest first, then the new one",
          titles == ["No contact with the boiler", "Boiler alarm: Flame lost", "Contact with the boiler is back"])
    check("each kept one says when it happened", be.sent[0]["body"].startswith("at 14:32: ")
          and be.sent[1]["body"].startswith("at 14:34: ") and not be.sent[2]["body"].startswith("at "))
    check("nothing kept after sending", n.pending() == [] and "link_lost" in n.state["sent"])
    n.notify("link_lost", min=6)
    check("sent once: the 30-min rate limit counts from the send", n.q.empty())

    # ---------------------------------------------------------------- the minute check sends them without a new message
    d, st, be, n = make(lang="da")
    be.down = True
    n.notify("monitor_updated", now=t1, frm="v1", to="v2"); pump(n)
    be.down = False
    n._pi_t = 0; n.check(t1 + 600); pump(n)
    check("da: kept message sent by the once-a-minute try, with 'kl. 14:32: '",
          be.sent and be.sent[0]["body"].startswith("kl. 14:32: Monitoren kører nu v2"))

    # ---------------------------------------------------------------- one the server refuses for good does not block
    d, st, be, n = make()
    be.down = True
    n.notify("alarm", now=t1, code=3, name="A"); n.notify("alarm_clear", now=t1 + 60, name="A"); pump(n)
    be.down = False
    real_send = be.send
    def refuse_first(server, topic, title, body, *a, **k):
        if title.startswith("Boiler alarm"):
            raise N.SendError("http", "the server answered 400", False)
        return real_send(server, topic, title, body, *a, **k)
    be.send = refuse_first
    check("a kept message refused for good (4xx) is dropped, the next ones still go", n.flush() is True
          and n.pending() == [] and [x["title"] for x in be.sent] == ["Alarm cleared"])

    # ---------------------------------------------------------------- at most 50 kept, the newest
    d, st, be, n = make()
    be.down = True
    for i in range(60):
        n.notify("alarm", now=t1 + i, code=i, name=f"A{i}"); pump(n)
    p = n.pending()
    check("at most 50 kept, the oldest dropped", len(p) == N.PENDING_MAX and p[0]["title"].endswith("A10")
          and p[-1]["title"].endswith("A59"))

    # ---------------------------------------------------------------- the daily summary: done only once sent
    d, st, be, n = make()
    st.update({"ntfy": {"daily_at": "20:00"}})
    n.mod.store = types.SimpleNamespace(dir=d)
    n.state["link_lost"] = True                          # (the made-up boiler sends nothing: no 'no contact' here)
    at20 = datetime.datetime.now().replace(hour=20, minute=5, second=0, microsecond=0).timestamp()
    today = datetime.date.fromtimestamp(at20).isoformat()
    be.down = True
    n.check(at20); pump(n)
    check("daily failed: not marked done", n.state.get("daily_last") != today
          and [x["key"] for x in n.pending()] == ["daily"])
    n.check(at20 + 30); pump(n)
    check("... and not made twice while it waits", [x["key"] for x in n.pending()] == ["daily"])
    be.down = False
    n._pi_t = 0; n.check(at20 + 120); pump(n)
    check("daily sent when back, then marked done", n.state.get("daily_last") == today and len(be.sent) == 1
          and be.sent[0]["title"] == "Last 24 h at the boiler")

    # ---------------------------------------------------------------- 'monitor updated' after a reboot message
    d, st, be, n = make()
    with open(os.path.join(d, "update.json"), "w", encoding="utf-8") as fh:
        json.dump({"checked": time.time(), "code": "updated", "from": "v1.0.2", "to": "v1.0.5", "current": "v1.0.5"}, fh)
    n.notify("monitor_start", now=time.time() - 25 * 60); pump(n)
    n._tell_start(d, sleep=lambda s: None); pump(n)
    check("update message not swallowed by a reboot message 25 min earlier",
          [x["title"] for x in be.sent] == ["Monitor started", "Monitor updated"])
    with open(os.path.join(d, "update.json"), "w", encoding="utf-8") as fh:
        json.dump({"checked": time.time(), "code": "rolled_back", "current": "v1.0.5"}, fh)
    k, pp = N.Notifier.start_message(d, lang="da")
    check("da roll-back: no English 'the new version'", k == "monitor_rolled_back" and pp["tried"] == "den nye version")
    check("en roll-back keeps 'the new version'", N.Notifier.start_message(d)[1]["tried"] == "the new version")

    # ---------------------------------------------------------------- _tell_start waits while the updater tests
    d, st, be, n = make()
    with open(os.path.join(d, "update.json"), "w", encoding="utf-8") as fh:
        json.dump({"phase": "install", "current": "v1.0.2"}, fh)
    slept = []
    def fake_sleep(s):
        slept.append(s)
        if len(slept) == 3:                              # the updater finishes during the third wait
            with open(os.path.join(d, "update.json"), "w", encoding="utf-8") as fh:
                json.dump({"phase": "idle", "checked": time.time(), "code": "updated", "from": "v1.0.2",
                           "to": "v1.0.5", "current": "v1.0.5"}, fh)
    n._tell_start(d, step=10, sleep=fake_sleep); pump(n)
    check("start message waits while the update is tested, then says 'updated'", slept == [10, 10, 10]
          and [x["title"] for x in be.sent] == ["Monitor updated"])
    d, st, be, n = make()
    with open(os.path.join(d, "update.json"), "w", encoding="utf-8") as fh:
        json.dump({"phase": "install", "current": "v1.0.2"}, fh)
    slept = []
    n._tell_start(d, wait=60, step=10, sleep=slept.append); pump(n)
    check("... but not longer than the wait, then the plain start message", slept == [10] * 6
          and [x["title"] for x in be.sent] == ["Monitor started"])

    # ---------------------------------------------------------------- 'internet was down' is kept too (1.0.13)
    d, st, be, n = make()
    be.down = True
    n.notify("net_down", now=t1, min=40, wifi=""); pump(n)
    check("net_down that could not be sent is kept", [x["key"] for x in n.pending()] == ["net_down"])
    s0 = n.status()
    check("status: 1 waiting, no good send yet", s0["waiting"] == 1 and s0["last_ok_t"] is None)
    be.down = False
    n.flush()
    check("... and sent when it works", n.pending() == [] and be.sent and be.sent[0]["title"] == "Monitor: internet was down")
    s1 = n.status()
    check("status: 0 waiting, time of the last good send", s1["waiting"] == 0
          and abs((s1["last_ok_t"] or 0) - time.time()) < 5)
    be.down = True
    n.notify("alarm", now=t1, code=3, name="A"); pump(n)
    check("status: a failed send keeps the last good time", n.status()["last_ok_t"] == s1["last_ok_t"]
          and n.status()["waiting"] == 1)
    be.down = False

    # ---------------------------------------------------------------- only the newest daily summary waits
    d, st, be, n = make()
    for i, day in enumerate(("2026-11-30", "2026-12-01", "2026-12-02")):
        n._keep({"key": "daily", "title": "Last 24 h", "body": day, "day": day, "at": t1 + i * 86400})
    n._keep({"key": "alarm", "title": "A", "body": "a", "at": t1})
    check("older daily summaries dropped from the queue", [(x["key"], x.get("day")) for x in n.pending()]
          == [("daily", "2026-12-02"), ("alarm", None)])
    # a queue kept by 1.0.12 (every daily summary waits): only the newest one is sent
    d, st, be, n = make()
    n.state["pending"] = [{"key": "daily", "title": "Last 24 h", "body": f"day {i}", "day": f"2026-11-{20 + i}",
                           "at": t1 + i * 86400} for i in range(7)] + [{"key": "alarm", "title": "A", "body": "a",
                                                                       "at": t1}]
    n._save_state()
    n = N.Notifier(st, types.SimpleNamespace(latest=None, optimiser=None, store=None), d, Log(), backend=be,
                   sleep=lambda s: None, start=False)
    check("old queue from 1.0.12: 7 daily summaries, 1 sent", n.flush() and len(be.sent) == 2
          and sum("day 6" in x["body"] for x in be.sent) == 1 and not any("day 5" in x["body"] for x in be.sent))

    # ---------------------------------------------------------------- reminders: one per kind, dropped first, over -> not sent
    d, st, be, n = make()
    now_ = time.time()
    n._keep({"key": "alarm", "title": "A", "body": "a", "at": now_, "rk": "alarm"})
    for i in range(3):
        n._keep({"key": "ash_bin", "title": f"Ash {i}", "body": "b", "at": now_ + i, "rk": "ash_bin"})
    check("a newer kept reminder replaces the older one of its kind",
          [x["title"] for x in n.pending()] == ["A", "Ash 2"])
    for i in range(N.PENDING_MAX):
        n._keep({"key": "pi_disk" if i % 2 else "pi_hot", "title": f"P{i}", "body": "p", "at": now_, "rk": f"pi{i}"})
    for i in range(5):
        n._keep({"key": "link_lost", "title": f"L{i}", "body": "l", "at": now_ + 10 + i, "rk": f"link{i}"})
    keys = [x["key"] for x in n.pending()]
    check("full: reminders go first, never the alarm or 'no contact'", len(keys) == N.PENDING_MAX
          and keys.count("alarm") == 1 and keys.count("link_lost") == 5)
    # at sending: the bin was emptied since, the silo filled, the Pi is fine again, a Wi-Fi one is a day old
    d, st, be, n = make()
    st.set_internal("ash", "emptied_at", now_ - 100)
    n.state["ash_bin_for"] = now_ - 5000                 # told for an earlier emptying
    n.state["silo_armed"] = True                         # filled since the silo reminder
    n.pi_on = {"pi_hot", "net_weak"}
    for k, at in (("ash_bin", now_), ("silo_low", now_), ("pi_disk", now_), ("pi_hot", now_), ("net_weak", now_ - 2 * 86400),
                  ("alarm", now_)):
        n._keep({"key": k, "title": k, "body": k, "at": at, "rk": k})
    check("flush: reminders that are over are dropped, the rest sent", n.flush()
          and [x["title"] for x in be.sent] == ["pi_hot", "alarm"] and not n.pending())

    # ---------------------------------------------------------------- one 'failed' log line per outage
    d, st, be, n = make()
    be.down = True
    n.notify("alarm", now=t1, code=3, name="A"); pump(n)
    for i in range(5):
        n.flush()
    fl = [x for x in n.log.lines if x.startswith("ntfy: failed")]
    check("no connection: one 'failed' line, not one a minute", len(fl) == 1)
    be.down = False
    n.flush()
    be.down = True
    n.notify("alarm", now=t1 + 3600, code=4, name="B"); pump(n); n.flush()
    fl = [x for x in n.log.lines if x.startswith("ntfy: failed")]
    check("... a new outage logs again, and 'works again' between", len(fl) == 2
          and "ntfy: sending works again" in n.log.lines)

    # ---------------------------------------------------------------- the Pi online, the monitor's sends failing
    import burner_ext as X
    real_nt = X.net_trouble
    try:
        net = {"weak_min": 0, "down_min": 0}
        X.net_trouble = lambda *a, **k: dict(net)
        d, st, be, n = make()
        tn = time.time()
        n._check_net(tn)
        be.down = True
        n.notify("alarm", now=tn, code=3, name="A"); pump(n)
        n._check_net(tn + 300)
        check("send failing 5 min, Pi online: not yet shown", not n.status()["net_split"])
        n._check_net(tn + 660); n._check_net(tn + 720)
        check("send failing 10+ min, Pi online: shown on the page, logged once", n.status()["net_split"]
              and sum("monitor can not reach" in x for x in n.log.lines) == 1)
        be.down = False
        n.flush()
        check("a good send clears it", not n.status()["net_split"])
        d, st, be, n = make()                         # the Pi itself was offline: that is not a split
        be.down = True
        net["down_min"] = 40
        n._check_net(tn)
        n.notify("alarm", now=tn, code=3, name="A"); pump(n)
        n._check_net(tn + 900)
        net["down_min"] = 0
        n._check_net(tn + 960)
        check("Pi just came back online: not shown at once", not n.status()["net_split"])
        n._check_net(tn + 960 + 600)
        check("... but after 10 min online with sends still failing", n.status()["net_split"])
    finally:
        X.net_trouble = real_nt
finally:
    for x in dirs:
        shutil.rmtree(x, ignore_errors=True)
print("ALL OK" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
