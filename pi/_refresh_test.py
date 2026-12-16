#!/usr/bin/env python3
"""1.1.1: every update refreshes all the files the installers put on the Pi (runs on Windows, no Pi needed).

    python pi/_refresh_test.py

Before 1.1.1 an update refreshed only the updater and the Wi-Fi watchdog, so /usr/local/bin/pi_health.py (and
with it the 1.0.13 journal fix) never reached a Pi installed earlier. This test reads the install scripts: the host
files (programs in /usr/local, systemd units, journald and NetworkManager settings) written by the scripts that
pi/install.sh and the easy install run must all be written again by install-auto-update.sh, which the updater runs
after every update (pelletpi-update.sh refresh_updater). It also checks that a refresh keeps the user the Pi
health timer runs as, and restarts nothing that a phone may be using. Static: it does NOT run anything on a Pi.
"""
import os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAILS = []


def check(cond, msg):
    if not cond:
        FAILS.append(msg)


def rd(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


HOST = re.compile(r"(/usr/local/(?:bin|lib/pelletpi)/[\w.-]+|/etc/systemd/system/[\w.@-]+|"
                  r"/etc/systemd/journald\.conf\.d/[\w.-]+|/etc/NetworkManager/conf\.d/[\w.-]+|/etc/default/[\w.-]+)")
CALL = re.compile(r'sh "\$(?:HERE|APP/pi|d)/([\w.-]+\.sh)"')


def writes(rel):
    """Host files a script writes itself (> file, mv -f x file, install x file); temporary .new names left out."""
    out = set()
    for ln in rd(rel).splitlines():
        s = ln.split("#", 1)[0] if not ln.lstrip().startswith("cat >") else ln
        if not re.search(r">\s*/|\bmv -f\b|\binstall -m\b", s):
            continue
        for m in HOST.finditer(s):
            p = m.group(1)
            if p.endswith(".new"):
                p = p[:-4]
            if re.search(r"(>|mv -f \S+|install -m \d+ \S+)\s*" + re.escape(m.group(1)), s):
                out.add(p)
    return out


def reach(rel, seen=None):
    """The script and every install script it runs (sh "$HERE/x.sh"), as pi/... paths."""
    seen = set() if seen is None else seen
    if rel in seen:
        return seen
    seen.add(rel)
    for m in CALL.finditer(rd(rel)):
        nxt = "pi/" + m.group(1)
        if os.path.exists(os.path.join(ROOT, nxt)):
            reach(nxt, seen)
    return seen


def files_of(scripts):
    out = set()
    for s in scripts:
        out |= writes(s)
    return out


installed = files_of(reach("pi/install.sh") | reach("pi/firstboot/firstboot.sh"))
refreshed = files_of(reach("pi/install-auto-update.sh"))
for need in ("/usr/local/bin/pi_health.py", "/etc/systemd/system/pi-health.service", "/etc/systemd/system/pi-health.timer",
             "/etc/systemd/journald.conf.d/pelletburner.conf", "/usr/local/lib/pelletpi/pelletpi_wifi_watchdog.py",
             "/usr/local/lib/pelletpi/pelletpi_wifi_setup.py", "/etc/systemd/system/pelletpi-wifi-setup.service",
             "/usr/local/bin/pelletpi-update", "/etc/systemd/system/pelletburner-port80.service"):
    check(need in installed, f"the scan does not see {need} being installed (test out of date?)")
# the card-only helpers of the easy install (they run once, before the program exists) are not refreshed
card_only = {p for p in installed if "pelletpi-setup-page" in p or "pelletpi-firstboot" in p}
missing = sorted(installed - refreshed - card_only)
check(not missing, f"an update does not refresh: {missing}")

upd = rd("pi/install-auto-update.sh")
check('NO_LOGGING' in upd and '-f /etc/systemd/system/pi-health.service' in upd,
      "install-auto-update.sh: Pi health is refreshed only where it was installed (and NO_LOGGING leaves it out)")
check('-f /etc/systemd/system/pelletburner-port80.service' in upd, "install-auto-update.sh: port 80 only where installed")
check("refresh_updater" in rd("pi/pelletpi-update.sh") and "install-auto-update.sh" in rd("pi/pelletpi-update.sh"),
      "pelletpi-update.sh: runs install-auto-update.sh after an update")

lg = rd("pi/install-pi-logging.sh")
check("sed -n 's/^User=//p' /etc/systemd/system/pi-health.service" in lg,
      "install-pi-logging.sh: a refresh keeps the user the timer runs as")
check("/usr/local/bin/pi_health.py.new" in lg and "mv -f /usr/local/bin/pi_health.py.new" in lg,
      "install-pi-logging.sh: pi_health.py written next to the old one and moved in place")
for k in ("SystemMaxUse=200M", "SystemKeepFree=1G", "MaxFileSec=1week"):
    check(k in lg, f"install-pi-logging.sh: journal limit {k}")
check("cmp -s /etc/systemd/journald.conf.d/pelletburner.conf.new" in lg
      and lg.index("cmp -s") < lg.index("systemctl restart systemd-journald"),
      "install-pi-logging.sh: journald is restarted only when its limits changed")

ws = rd("pi/install-wifi-setup.sh")
wd = rd("pi/install-wifi-watchdog.sh")
check('REFRESH=1 sh "$HERE/install-wifi-setup.sh"' in wd, "install-wifi-watchdog.sh: refreshes the setup hotspot")
i_ref = ws.index('if [ -n "$REFRESH" ]')
check("grep -qx pelletpi-setup" in ws[i_ref:] and "systemctl enable" not in ws[i_ref:ws.index("exit 0", i_ref)],
      "install-wifi-setup.sh REFRESH: never restarted while its hotspot is open, never enabled again")

# review 1.1.1: an update never turns back on what the owner turned off. Each script enables its unit only on a first
# install (its unit file was not there yet) or when `systemctl is-enabled` says it is on already
for rel, unit in (("pi/install-pi-logging.sh", "pi-health.timer"), ("pi/enable-port-80.sh", "pelletburner-port80.service"),
                  ("pi/install-wifi-watchdog.sh", "pelletpi-wifi-watchdog.timer")):
    t = rd(rel)
    first = f"[ -f /etc/systemd/system/{unit} ] || FIRST=1"
    guard = f'if [ -n "$FIRST" ] || systemctl is-enabled --quiet {unit}'
    check(first in t and guard in t, f"{rel}: enables {unit} only on a first install or when it is on")
    check(first in t and t.index(first) < t.index(f"cat > /etc/systemd/system/{unit.split('.')[0]}"),
          f"{rel}: 'first install' is decided before the unit file is written")
    calls = [m.start() for m in re.finditer(r"systemctl (?:enable|restart|start)\b[^\n]*" + re.escape(unit), t)]
    gi = t.index(guard) if guard in t else -1
    check(calls and all(gi != -1 and gi < c < t.index("\nfi", gi) for c in calls),
          f"{rel}: every enable / start of {unit} is inside that check")

h = rd("pi/pi_health.py")
check("timedatectl" not in re.sub(r'""".*?"""|#.*', "", h, flags=re.S),
      "pi_health.py: no timedatectl call (it starts systemd-timedated every minute and fills the journal)")

if FAILS:
    for f in FAILS:
        print("FAIL " + f)
    sys.exit(1)
print(f"OK: an update refreshes all {len(installed - card_only)} host files the installers put on the Pi")
