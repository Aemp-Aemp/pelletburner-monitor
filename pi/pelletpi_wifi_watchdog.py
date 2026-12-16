#!/usr/bin/env python3
"""Wi-Fi watchdog for the Pi (new, not tested on a real Pi yet). Runs every minute as root (pelletpi-wifi-watchdog.timer).

Why: the Pi 4 Wi-Fi chip (brcmfmac) can fail its scans ("scan error -52"); NetworkManager then marks the known
Wi-Fi as failed ('no-secrets') and never tries it again, so the Pi stays off the network until a power cycle.

What it does while the Pi has no network (no cable, Wi-Fi not connected or without an address):
  after 3 min    'connection up' for the known Wi-Fi (this also clears NetworkManager's "failed" mark)
  after 5 min    Wi-Fi radio off and on, then 'connection up' again
  scans failing  reload the Wi-Fi driver (brcmfmac), at most every 30 min and 4 times per start;
                 after 7 min it does this once anyway as the last resort
  after 10 min   makes sure the setup hotspot service runs; it opens "pelletpi-setup" (pelletpi_wifi_setup.py)
  meanwhile      'connection up' every 3 min and the radio every 20 min while the hotspot is off; after the first
                 hour only every 15 min and every 2 h (1.1.1); nothing at all while the hotspot is on (a phone may
                 be using it), and nothing while NetworkManager is connecting by itself (it often gets there first)
Always: known Wi-Fi connections get autoconnect-retries 0 (try forever) and power save off.
While online: when the monitor's container has a stale DNS file (it was started while the Pi was offline), the
host's /etc/resolv.conf is copied into it in place. The container is never restarted.
Never touches the USB link to the boiler. Never writes Wi-Fi names (connections are
picked by type and used by UUID). Events go to <data dir>/wifi-watchdog.jsonl ("lost", "action", "setup", "back").
Off: WIFI_WATCHDOG=no in pelletpi/settings.txt on the card's boot drive, or in /etc/default/pelletpi-wifi-watchdog.

    pelletpi_wifi_watchdog.py DATA_DIR             one run (the timer)
    pelletpi_wifi_watchdog.py --dry-run DATA_DIR   look and say what it would do; changes nothing, writes nothing
    pelletpi_wifi_watchdog.py --fix-only           only the two connection settings (used by the installer)
"""
import datetime, json, os, re, subprocess, sys, time

HOTSPOT = "pelletpi-setup"          # the setup hotspot's connection (pelletpi_wifi_setup.py)
SETUP_UNIT = "pelletpi-wifi-setup.service"
CONTAINER = "pelletburner"          # the monitor's container (docker-compose.yml container_name)
STATE_FILE = "/run/pelletpi/wifi-watchdog.json"     # cleared at every start (tmpfs)
CARD_SETTINGS = "/boot/firmware/pelletpi/settings.txt"
CONF = "/etc/default/pelletpi-wifi-watchdog"
LOG_NAME = "wifi-watchdog.jsonl"
LOG_MAX = 200_000                   # bytes; then trimmed to half: the repeated "action" lines go first, the lost / back /
                                    # setup / dns events are kept much longer (1.1.1)

LOST_AFTER = 180        # s without network before anything is done
RADIO_AFTER = 300
DRIVER_AFTER = 420      # the last-resort driver reload (once per outage)
SETUP_AFTER = 600       # the setup hotspot service must run from here on
GAP = 110               # s between two actions (the timer runs every 60 s)
CONNECT_EVERY = 180     # later: 'connection up' this often while the hotspot is off
RADIO_EVERY = 1200
LATE_AFTER = 3600       # down this long: the outage is a long one (the known Wi-Fi is just not there) ...
CONNECT_EVERY_LATE = 900     # ... so 'connection up' only this often
RADIO_EVERY_LATE = 7200      # ... and the radio only this often
BUSY = ("connecting", "deactivating")   # NetworkManager is busy with the device: never interrupt it
BUSY_MAX = 5            # ... but act anyway after this many runs in a row that saw it busy (stuck)
DRIVER_EVERY = 1800
DRIVER_MAX = 4          # per start of the Pi
SCAN_ERRORS = 2         # scan errors in the last 10 min that mean "the chip is stuck"
FIX_EVERY = 3600        # check the two connection settings this often while all is well
ECHO = True             # also print each event (to the journal)


def run(args, timeout=60):
    """Run a command; returns (exit code, stdout). Tests replace this."""
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


def fields(line):
    """Split one `nmcli -t` line: ':' separates fields, '\\:' and '\\\\' are escaped."""
    out, cur, esc = [], "", False
    for ch in line:
        if esc:
            cur, esc = cur + ch, False
        elif ch == "\\":
            esc = True
        elif ch == ":":
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return out


def setting(path, key):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            vals = [ln.strip().split("=", 1)[1].strip() for ln in f if ln.strip().startswith(key + "=")]
        return vals[-1] if vals else ""
    except OSError:
        return ""


def turned_off(card=None, conf=None):
    """WIFI_WATCHDOG=no on the card (wins) or in /etc/default/pelletpi-wifi-watchdog."""
    v = setting(card or CARD_SETTINGS, "WIFI_WATCHDOG") or setting(conf or CONF, "WIFI_WATCHDOG")
    return v.lower() in ("no", "off", "0", "false")


# ---------------------------------------------------------------- looking (only reads)
def known_wifi():
    """UUIDs of the Wi-Fi client connections NetworkManager knows, most recently used first (not our hotspot,
    not any access-point connection). Picked by type; names are never used, they can hold the network name."""
    code, out = run(["nmcli", "-t", "-f", "UUID,TYPE,TIMESTAMP,NAME", "connection", "show"])
    cons = []
    for ln in out.splitlines() if code == 0 else []:
        f = fields(ln)
        if len(f) >= 4 and f[1] == "802-11-wireless" and f[3] != HOTSPOT:
            cons.append((int(f[2]) if f[2].isdigit() else 0, f[0]))
    out_ = []
    for _, uuid in sorted(cons, reverse=True):
        if con_props(uuid).get("802-11-wireless.mode", "") != "ap":
            out_.append(uuid)
    return out_


def con_props(uuid):
    code, out = run(["nmcli", "-t", "-f", "connection.autoconnect-retries,802-11-wireless.powersave,"
                     "802-11-wireless.mode", "connection", "show", uuid])
    props = {}
    for ln in out.splitlines() if code == 0 else []:
        k, _, v = ln.partition(":")
        props[k.strip()] = v.strip()
    return props


def scan_errors():
    """Scan errors of the last 10 minutes: brcmfmac's in the kernel log, and wpa_supplicant's "Failed to initiate
    sched scan" (how a stuck chip shows on a real Pi 4, hundreds per outage) from wpa_supplicant / NetworkManager."""
    code, out = run(["journalctl", "-k", "-q", "--no-pager", "--since", "-10min"])
    n = sum(1 for ln in out.splitlines() if "scan error" in ln and "brcmf" in ln) if code == 0 else 0
    code, out = run(["journalctl", "-q", "--no-pager", "--since", "-10min", "-u", "wpa_supplicant.service",
                     "-u", "NetworkManager.service"])
    if code == 0:
        n += sum(1 for ln in out.splitlines() if "failed to initiate sched scan" in ln.lower())
    return n


def observe():
    """What the network looks like now. No names in it, only device names and yes/no."""
    code, out = run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device", "status"])
    devs = [fields(ln) for ln in out.splitlines() if ln.strip()] if code == 0 else []
    o = {"nm": code == 0, "cable": False, "dev": None, "state": "", "hotspot": False, "wifi_ok": False}
    for d in devs:
        if len(d) < 4:
            continue
        up = d[2].startswith("connected")
        if d[1] == "ethernet" and up and not d[0].startswith("usb"):
            o["cable"] = True                     # a cable to the router (usb0 is the USB-C link to a PC)
        if d[1] == "wifi" and o["dev"] is None:
            o["dev"], o["state"] = d[0], d[2]
            o["hotspot"] = up and d[3] == HOTSPOT
            o["wifi_ok"] = up and d[3] != HOTSPOT
    if o["wifi_ok"]:                              # connected without an address is not working
        code, out = run(["ip", "-4", "-o", "addr", "show", "dev", o["dev"]])
        o["wifi_ok"] = code == 0 and " inet " in " " + out
    o["driver"] = os.path.isdir("/sys/module/brcmfmac")
    o["online"] = o["cable"] or o["wifi_ok"]
    return o


# ---------------------------------------------------------------- deciding (no side effects, tested)
def decide(st, o, now, known, scan_err, setup_active):
    """-> list of actions for this run, in order: 'connect', 'radio', 'driver', 'start_setup'.
    Changes st (the watchdog's own memory). Only called while the Pi has no network."""
    acts = []
    since = st.setdefault("down_since", now)
    down = now - since
    if o["hotspot"] or not o["nm"]:
        return acts                                # a phone may be on the hotspot; never disturb it
    if down >= SETUP_AFTER and not setup_active and now - st.get("t_setup", 0) >= SETUP_AFTER:
        st["t_setup"] = now
        acts.append("start_setup")
    if not known or down < LOST_AFTER or now - st.get("t_act", 0) < GAP:
        return acts
    if o["state"].startswith(BUSY) and st.get("n_busy", 0) < BUSY_MAX:
        st["n_busy"] = st.get("n_busy", 0) + 1     # NetworkManager is joining by itself: leave it alone this time
        return acts
    st["n_busy"] = 0
    late = down >= LATE_AFTER
    radio_every = RADIO_EVERY_LATE if late else RADIO_EVERY
    connect_every = CONNECT_EVERY_LATE if late else CONNECT_EVERY
    stuck = scan_err >= SCAN_ERRORS or o["dev"] is None or o["state"].startswith("unavailable")
    driver_ok = (o["driver"] and now - st.get("t_driver", -1e9) >= DRIVER_EVERY
                 and st.get("n_driver", 0) < DRIVER_MAX)
    n = st.get("n_act", 0)
    if driver_ok and (stuck or (down >= DRIVER_AFTER and not st.get("driver_this_outage"))):
        acts += ["driver", "connect"]
        st["t_driver"], st["n_driver"], st["driver_this_outage"] = now, st.get("n_driver", 0) + 1, True
    elif o["dev"] is None:
        return acts                                # no Wi-Fi device and no driver reload allowed: nothing to do
    elif n == 0:
        acts.append("connect")
    elif (down >= RADIO_AFTER and not st.get("t_radio")) or (st.get("t_radio") and now - st["t_radio"] >= radio_every):
        acts += ["radio", "connect"]
        st["t_radio"] = now
    elif now - st.get("t_connect", 0) >= connect_every:
        acts.append("connect")
    else:
        return acts
    st["t_act"], st["n_act"] = now, n + 1
    if "connect" in acts:
        st["t_connect"] = now
    return acts


# ---------------------------------------------------------------- doing
def connect(dev, known):
    """A fresh scan, then 'connection up' for each known Wi-Fi (most recent first) until one works; it also clears
    NetworkManager's 'failed / no-secrets' mark. ('device connect' is not used: it always fails for Wi-Fi with
    "A 'wireless' setting is required".) -> True / False, or "busy" when NetworkManager began joining by itself
    meanwhile (the scan often makes it): then it is left alone, a 'connection up' would break its join."""
    if dev:
        run(["nmcli", "device", "wifi", "rescan", "ifname", dev], timeout=30)
        time.sleep(5)                              # the scan results come in
        if dev_state().startswith(BUSY):
            return "busy"
    for uuid in known[:3]:
        if run(["nmcli", "-w", "40", "connection", "up", "uuid", uuid] + (["ifname", dev] if dev else []),
               timeout=60)[0] == 0:
            return True
    return False


def dev_state():
    """State of the first Wi-Fi device ('' when there is none)."""
    code, out = run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device", "status"])
    for ln in out.splitlines() if code == 0 else []:
        f = fields(ln)
        if len(f) >= 3 and f[1] == "wifi":
            return f[2]
    return ""


def radio(wait=15):
    """Radio off and on, then wait (up to `wait` s) until the Wi-Fi device is ready again: a 'connection up' right
    after 'radio on' fails with "not available on device"."""
    run(["nmcli", "radio", "wifi", "off"])
    time.sleep(3)
    ok = run(["nmcli", "radio", "wifi", "on"])[0] == 0
    for _ in range(wait):
        st = dev_state()
        if st and not st.startswith("unavailable"):
            break
        time.sleep(1)
    return ok


# ---------------------------------------------------------------- the container's DNS
def nameservers(text):
    return [ln.split()[1] for ln in text.splitlines() if ln.strip().startswith("nameserver") and len(ln.split()) > 1]


def sync_container_dns(name=CONTAINER, host_file="/etc/resolv.conf", dry=False):
    """The monitor's container (network_mode: host) gets a COPY of the host's resolv.conf when it starts. Started
    while the Pi was offline, that copy has no nameserver, and it never gets one: no alerts, no weather.
    When the host has nameservers and the container's copy differs, write the host's text into the copy in place
    (same file, so the container sees it at once; no restart). -> True when it was changed."""
    code, out = run(["docker", "inspect", "-f", "{{.ResolvConfPath}}", name], timeout=20)
    path = out.strip() if code == 0 else ""
    if not path or not os.path.isabs(path):
        return False                               # no docker, or no such container
    try:
        with open(host_file, encoding="utf-8", errors="replace") as f:    # follows a symlink (systemd-resolved)
            host = f.read()
        if not nameservers(host) or os.path.islink(path) or not os.path.isfile(path):
            return False                           # host offline, or not Docker's own plain file: leave it
        with open(path, encoding="utf-8", errors="replace") as f:
            cur = f.read()
        if nameservers(cur) == nameservers(host):
            return False
        if not dry:
            with open(path, "r+", encoding="utf-8") as f:    # in place: the bind mount keeps the same file
                f.seek(0)
                f.write(host)
                f.truncate()
        return True
    except OSError:
        return False


def driver():
    """Reload the built-in Wi-Fi driver (Pi 4: SDIO, not USB, so the boiler's USB adapter is not touched)."""
    mods = [m for m in ("brcmfmac_wcc", "brcmfmac") if os.path.isdir("/sys/module/" + m)]
    if "brcmfmac" not in mods:
        return False
    run(["modprobe", "-r"] + mods, timeout=30)
    time.sleep(2)
    ok = run(["modprobe", "brcmfmac"], timeout=30)[0] == 0
    time.sleep(8)                                  # the chip loads its firmware, wlan0 comes back
    return ok


def fix_connections(known=None, dry=False):
    """Known Wi-Fi: autoconnect-retries 0 (NetworkManager never gives up) and power save off (2 = disable).
    Returns how many connections were changed."""
    changed = 0
    for uuid in known if known is not None else known_wifi():
        p = con_props(uuid)
        mods = []
        if p.get("connection.autoconnect-retries", "0") != "0":
            mods += ["connection.autoconnect-retries", "0"]
        ps = p.get("802-11-wireless.powersave", "2")
        if not (ps.startswith("2") or "disable" in ps):
            mods += ["802-11-wireless.powersave", "2"]
        if mods and not dry:                       # applies from the next activation; the link stays as it is
            if run(["nmcli", "connection", "modify", "uuid", uuid] + mods)[0] == 0:
                changed += 1
        elif mods:
            changed += 1
    return changed


def hm(t):
    return datetime.datetime.fromtimestamp(t).strftime("%H:%M")


def log_event(data, ev, now, dry=False, **kw):
    rec = {"epoch": round(now), "t": datetime.datetime.fromtimestamp(now).isoformat(timespec="seconds"), "ev": ev}
    rec.update(kw)
    line = json.dumps(rec, separators=(",", ":"))
    if ECHO or dry:
        print(line, flush=True)
    if dry or not data:
        return
    path = os.path.join(data, LOG_NAME)
    try:
        if os.path.getsize(path) > LOG_MAX:
            trim_log(path)
    except OSError:
        pass
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass                                       # a full card must not stop the watchdog


def trim_log(path, size=None):
    """Cut the log to about half of LOG_MAX, whole lines, in their order. The outage history (lost, back, setup, dns
    and other events) is kept first, up to half of that; the repeated "action" lines fill the rest, newest first. So
    a long outage with a connect every few minutes no longer pushes its own "lost" line out."""
    budget = (size or LOG_MAX) // 2
    with open(path, "rb") as f:
        lines = [ln for ln in f.read().split(b"\n") if ln.strip()]
    is_action = [bool(re.search(rb'"ev"\s*:\s*"action"', ln)) for ln in lines]
    events = [i for i, a in enumerate(is_action) if not a]
    actions = [i for i, a in enumerate(is_action) if a]
    keep, used = set(), 0
    for group, limit in ((events, budget // 2), (actions, budget)):
        for i in reversed(group):
            n = len(lines[i]) + 1
            if used + n > limit:
                break
            keep.add(i)
            used += n
    write_replace(path, b"".join(lines[i] + b"\n" for i in sorted(keep)))


def load_state(path):
    try:
        with open(path) as f:
            st = json.load(f)
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


def write_replace(path, data):
    """Write `data` (bytes) to `path` through path.new and a rename. When the rename is refused (Windows: a virus
    scanner or indexer can hold the new file for a moment), write the file directly instead, so the data is never
    lost. On the Pi the rename does not fail."""
    tmp = path + ".new"
    with open(tmp, "wb") as f:
        f.write(data)
    try:
        os.replace(tmp, path)
    except OSError:
        with open(path, "wb") as f:
            f.write(data)
        try:
            os.remove(tmp)
        except OSError:
            pass


def save_state(path, st):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        write_replace(path, json.dumps(st).encode("utf-8"))
    except OSError:
        pass


def once(data, now=None, dry=False, state_file=None):
    """One run of the timer. Returns the actions taken (for tests and --dry-run)."""
    now = time.time() if now is None else now
    sf = state_file or STATE_FILE
    st = load_state(sf)
    o = observe()
    if not o["nm"]:
        return []
    if o["online"]:
        if st.get("lost_logged"):
            log_event(data, "back", now, dry, lost_at=hm(st["down_since"]), back_at=hm(now),
                      min=round((now - st["down_since"]) / 60), actions=st.get("n_act", 0),
                      via="cable" if o["cable"] and not o["wifi_ok"] else "wifi")
        keep = {k: st[k] for k in ("t_driver", "n_driver", "t_fix") if k in st}
        if sync_container_dns(dry=dry):
            log_event(data, "dns", now, dry, note="container DNS updated from the host")
        if now - keep.get("t_fix", 0) >= FIX_EVERY:
            fix_connections(dry=dry)
            keep["t_fix"] = now
        if not dry:
            save_state(sf, keep)
        return []
    known = known_wifi()
    first = "down_since" not in st
    st.setdefault("down_since", now)
    if not first and not st.get("lost_logged") and now - st["down_since"] >= LOST_AFTER:
        st["lost_logged"] = True
        log_event(data, "lost", now, dry, lost_at=hm(st["down_since"]), known=len(known), state=o["state"])
    if o["hotspot"] and not st.get("setup_logged"):
        st["setup_logged"] = True
        log_event(data, "setup", now, dry, note="setup hotspot open")
    elif not o["hotspot"]:
        st["setup_logged"] = False
    serr = scan_errors() if o["dev"] is None or now - st["down_since"] >= LOST_AFTER else 0
    # a setup service that was turned off on purpose (systemctl disable) is left off
    setup_active = (run(["systemctl", "is-active", "--quiet", SETUP_UNIT])[0] == 0
                    or run(["systemctl", "is-enabled", "--quiet", SETUP_UNIT])[0] != 0)
    acts = decide(st, o, now, known, serr, setup_active)
    for a in acts:
        ok = True
        if not dry:
            if a == "connect":
                fix_connections(known)
                ok = connect(observe()["dev"] or o["dev"], known)
                if ok == "busy":
                    log_event(data, "action", now, dry, do=a, ok=None, note="NetworkManager was joining: left alone",
                              down_min=round((now - st["down_since"]) / 60))
                    continue
            elif a == "radio":
                ok = radio()
            elif a == "driver":
                ok = driver()
            elif a == "start_setup":
                ok = run(["systemctl", "start", SETUP_UNIT])[0] == 0
        log_event(data, "action", now, dry, do=a, ok=ok, down_min=round((now - st["down_since"]) / 60),
                  scan_errors=serr)
    if not dry:
        save_state(sf, st)
    return acts


def main(argv):
    args = [a for a in argv if not a.startswith("--")]
    if "--fix-only" in argv:
        print(f"Wi-Fi connections changed: {fix_connections()}")
        return 0
    if turned_off():
        return 0
    if run(["nmcli", "--version"])[0] != 0:
        return 0                                   # no NetworkManager: nothing to watch
    once(args[0] if args else None, dry="--dry-run" in argv)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
