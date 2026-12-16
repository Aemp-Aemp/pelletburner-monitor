#!/bin/sh
# Logging for long unattended tests, also without internet. Run once on the Pi:
#   sudo sh pi/install-pi-logging.sh
# - pi-health-YYYY-MM-DD.jsonl in the data folder every minute (see pi_health.py)
# - the system journal is kept on the card across restarts (USB plug/unplug, Wi-Fi, power warnings), at most 200 MB
# Safe to run again: every update runs it (install-auto-update.sh), so pi_health.py and the journal limits on the
# Pi follow the program (1.1.1; before, an update never refreshed /usr/local/bin/pi_health.py).
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
DATA=$(cd "$HERE/.." && pwd)/data
# The user that owns the data folder: PI_USER (the easy install and pi/install.sh set it), else the user the
# installed service already runs as (an update keeps it), else "pi".
if [ -z "$PI_USER" ] && [ -f /etc/systemd/system/pi-health.service ]; then
  PI_USER=$(sed -n 's/^User=//p' /etc/systemd/system/pi-health.service | tail -n 1)
fi
PI_USER=${PI_USER:-pi}
# a first install turns the timer on; a refresh (the unit is there) only when it is on now: turned off stays off
FIRST=""
[ -f /etc/systemd/system/pi-health.timer ] || FIRST=1
# written next to the old one and moved in place (a run of the timer meanwhile keeps the old copy)
sed 's/\r$//' "$HERE/pi_health.py" > /usr/local/bin/pi_health.py.new
chmod 755 /usr/local/bin/pi_health.py.new
mv -f /usr/local/bin/pi_health.py.new /usr/local/bin/pi_health.py

cat > /etc/systemd/system/pi-health.service <<EOF
[Unit]
Description=Pellet burner monitor: one line of Pi health
[Service]
Type=oneshot
User=$PI_USER
ExecStart=/usr/bin/python3 /usr/local/bin/pi_health.py $DATA
EOF

cat > /etc/systemd/system/pi-health.timer <<'EOF'
[Unit]
Description=Pellet burner monitor: Pi health every minute
[Timer]
OnBootSec=30
OnUnitActiveSec=60
AccuracySec=5
[Install]
WantedBy=timers.target
EOF

mkdir -p /etc/systemd/journald.conf.d /var/log/journal
cat > /etc/systemd/journald.conf.d/pelletburner.conf.new <<'EOF'
[Journal]
Storage=persistent
SystemMaxUse=200M
SystemKeepFree=1G
MaxFileSec=1week
EOF
# journald is restarted only when its limits changed (also on a Pi installed before they existed)
JOURNAL_CHANGED=1
if cmp -s /etc/systemd/journald.conf.d/pelletburner.conf.new /etc/systemd/journald.conf.d/pelletburner.conf; then
  JOURNAL_CHANGED=""
fi
mv -f /etc/systemd/journald.conf.d/pelletburner.conf.new /etc/systemd/journald.conf.d/pelletburner.conf

systemctl daemon-reload
if [ -n "$JOURNAL_CHANGED" ]; then
  systemctl restart systemd-journald
  journalctl --vacuum-size=200M >/dev/null 2>&1 || true     # a journal that grew past the limit before
fi
if [ -n "$FIRST" ] || systemctl is-enabled --quiet pi-health.timer 2>/dev/null; then
  systemctl enable --now pi-health.timer
else
  echo "Pi health timer left off (it was turned off)"
fi
echo "Pi logging installed: $DATA/pi-health-*.jsonl and a persistent journal (journalctl -b -1 = the start before)."
