# Raspberry Pi card setup

Tested on a Raspberry Pi 4 with Raspberry Pi OS Lite 64-bit (Trixie).

## Easy install (ready SD card)

> The easy install is new and has not been tried on a fresh card yet; if you get stuck, the manual setup below is the tested way.
> So far it has passed only static checks (`python pi/_card_test.py`).

For people: see "Easy install" at the top of the main README. What happens behind it:

1. Imager writes the card and its own `user-data` / `network-config` (user, password, Wi-Fi, host name).
   We never touch those files.
2. `vendor-data` (our file, next to them) is read by cloud-init on the first start. It runs
   `pelletpi/install.sh`, which installs and starts `pelletpi-firstboot.service`.
3. `pelletpi/firstboot.sh` runs as that service, after every start, until it is done. Steps, each with a
   marker in `/var/lib/pelletpi/done-<step>` so it goes on where it stopped:
   USB-C network (`pelletpi-setup.sh`, plus `dtoverlay=dwc2` in `config.txt`) - Wi-Fi setup hotspot - wait for internet and the
   clock - `docker.io docker-compose git` from Debian - the program (`app.tar.gz` from the card folder, or
   `git clone REPO_URL`) into `~/pelletburner-monitor` - `docker compose up -d --build` - Pi health
   logging - auto-update - port 80. Then it writes `/var/lib/pelletpi/installed` and restarts once.
   Any failure: systemd starts it again after 1 minute.
4. Progress: `pelletpi-status.txt` and `pelletpi-install.log` on the boot drive, and a small "Setting up…"
   page on port 80 (python3 `http.server`) until the real page takes over.

**Fallback** if cloud-init does not run `vendor-data` (no `pelletpi-status.txt` after 20 minutes): add to the end
of the single line in `cmdline.txt`:
` systemd.run=/boot/firmware/pelletpi/install.sh systemd.run_success_action=reboot systemd.unit=kernel-command-line.target`

### Building the card zip (maintainers)

```bash
python scripts/make_card.py --ref v1.0.0
```

Writes `dist/pelletpi-card.zip` (attach it to the GitHub release). It holds the program as `app.tar.gz`, so
the Pi does not need GitHub for the install, and `REPO_URL` in `settings.txt` for the updates. `REPO_URL` is
the project's public repository unless you give `--repo-url https://github.com/<account>/<your copy>.git`
(for a fork: its Pis then follow the fork's releases). Updates off on a card: `AUTO_UPDATE=no`, or an empty
`REPO_URL=` (then the page's button says there is no update address).
No Wi-Fi data, passwords or keys go into it.

### Building a ready card image (maintainers, Linux or a Pi)

```bash
sudo scripts/make-image.sh 2025-xx-xx-raspios-trixie-arm64-lite.img.xz pelletpi.img https://github.com/Aemp-Aemp/pelletburner-monitor.git
```

Mounts the official image through a loop device, puts the card folder on the boot partition, adds the USB-C
overlay and enables `pelletpi-firstboot.service` directly (no cloud-init hook needed), then writes
`pelletpi.img.xz`. People flash it with Imager → *Use custom* and still set host name, user and Wi-Fi in
Imager's settings. Untested; whether Imager offers its settings for a custom image depends on the Imager version.

### Safe auto-update

`install-auto-update.sh` (run by the easy install; by hand: `sudo REPO_URL=... sh pi/install-auto-update.sh`)
installs `/usr/local/bin/pelletpi-update` with a timer (hourly 01:00-05:59; 5 minutes after a start it only tidies up a cut-short update) and
a path unit for the page's buttons. Each run:

- looks for the newest release tag `vX.Y.Z` of `REPO_URL` (never a branch, never a pre-release like
  `v1.2.0-rc1`, never an older version than the running one). `REPO_URL` must be `https://`. A running copy
  that is not exactly a release or pre-release name (a branch, `v1.2.0-3-gabc`, a dirty copy) is never
  replaced at night; the button replaces it only when its commit is older than the release;
- swaps only when the burner is off (state 0) or waiting (state 1) in `/status.json`, or when the boiler has
  been silent for 10 minutes (switched off, cable out), or when the monitor's container is stopped, or when its
  page has not answered for 10 minutes and nothing has come from the boiler for 10 minutes (`data/last_rx`,
  `data/hist-*`). Never while lighting or burning: a gap in the module traffic then can make the boiler show
  alarm 15. The page's port is `BURNER_HTTP_PORT` of the container (or `.env`, else 8787);
- builds the new version while the old one runs, swaps (a few seconds), then tests the new one: it answers
  within 2 minutes with a valid `/status.json`, `data/settings.json` still has its sections and
  `/api/settings` answers, and if the boiler was connected before it is connected again within 5 more
  minutes. If not: back to the old files and image, and that version is skipped from then on
  (`/var/lib/pelletpi/bad-<version>`; `pelletpi-update retry` or the page's **Try again** clears it);
- keeps the old version for 14 days (image tag `pelletpi-previous`, git tag `pelletpi-previous`) for
  `pelletpi-update back` / the page's **Go back**; the version that was left is then skipped like a failed one;
- writes `/var/lib/pelletpi/in-progress` before it changes anything. A run that was cut short (power cut) is
  tidied up by the next run: the new version stays if it runs and answers, else the old one comes back
  (files, image and program together, only when the burner is off or waiting);
- after a good update it runs the new version's `pi/install-auto-update.sh`, so the updater and its systemd
  units follow the program, and with them (1.1.1) every other host file the installers wrote: the Wi-Fi watchdog
  and setup hotspot, `pi_health.py` with its timer and the journal limits, port 80 (each only where it was
  installed). `python pi/_refresh_test.py` checks that nothing is left out;
- keeps `data/`, logs to `data/update.log`, and writes `data/update.json` for the pages.

**From the page.** The buttons POST `/api/update/check`, `/install`, `/retry` or `/back` (same protection as
the other control routes: `X-Burner` header, JSON, local host name). The monitor writes that one word to
`data/update-request`; the path unit starts `pelletpi-update check`, which reads the word and treats anything
else as `check`. No address, version or command can come from the browser. **Check** only looks (the page then
offers **Install**); **Install** installs right away (also when `AUTO_UPDATE=no`); if the burner is busy it
waits up to 6 hours after the download. The switch *Automatic updates at night* POSTs `/api/update/auto-on` or
`/auto-off`, stored in `data/update-auto` (`on` / `off`); the updater reads it on its next run.
`AUTO_UPDATE=no` on the card stays off whatever the switch says.

| Case | How it ends |
|---|---|
| No internet when checking | "No internet"; nothing changed |
| Internet lost during the download or build, or the card is full | Old files and image name restored; old version never stopped |
| Burner busy for 6 hours after the download | Old files restored; press again later |
| New version does not start, shows no valid status, cannot read the settings, or the boiler does not connect again | Back to the old version; the new one is skipped |
| Power cut during download or build | Old container starts as usual; the next run restores the old files |
| Power cut during the test | The next run keeps the new version if it answers, else goes back |
| Go back while the burner works | Refused; nothing changed |
| The older version does not start after Go back | Returns to the newer one |

Off: the page's switch, or `AUTO_UPDATE=no` in `pelletpi/settings.txt` on the boot drive (or
`/etc/default/pelletpi-update`); the page's Install button still works. By hand: `sudo pelletpi-update now`, `sudo pelletpi-update back`.
A Pi installed with the first updater needs `sudo sh pi/install-auto-update.sh` once (in the program folder);
until then it updates, but the page shows no progress and no Go back.
A monitor that restarts again and again and has never logged: `docker compose stop` in the program folder;
the next nightly run then updates it.
Tested without a Pi by `scada/_update_test.py` (the real script against a made-up repository and a stand-in
`docker`). Untested on a Pi; releases are not signed yet (next step: check signed tags).

### Wi-Fi setup hotspot

> **New, not tested on a real Pi.** Only the logic and the page are tested, with a fake `nmcli`
> (`python pi/_wifi_setup_test.py`).

`install-wifi-setup.sh` (run by the easy install and `pi/install.sh`; by hand: `sudo sh pi/install-wifi-setup.sh`)
installs `pelletpi-wifi-setup.service` (`pelletpi_wifi_setup.py`, python3 + NetworkManager's `nmcli`, nothing new
installed). When the Pi has no cable and no Wi-Fi for 3 minutes, it scans once and opens the open Wi-Fi
`pelletpi-setup`. Join it with a phone and open `http://10.42.0.1:8099` (English/Danish): pick your Wi-Fi,
type the password, Save. The hotspot goes off, the Pi joins (connection `pelletpi-home-wifi`); if that fails,
the hotspot comes back with "Wrong password?". With no visitor for 15 minutes it goes off and the Pi tries its
known networks; it comes back every 10 minutes while still offline. After a network was lost (the Pi was online
before, or has a saved Wi-Fi after a restart) it waits 10 minutes instead of 3, so the watchdog goes first, and then
opens 10 minutes on, 20 off, for as long as there is no network (1.1.1; it was 5 minutes in about 65). A known
Wi-Fi in range is joined instead; when it refuses the Pi twice, the hotspot opens anyway (10 on, 10 off). After a
power cycle the hotspot is there within 10 minutes (about 20 with the refusing Wi-Fi). Never while a network works. The boiler
link is USB, so the monitor keeps logging. Off: `sudo systemctl disable --now pelletpi-wifi-setup`.

### Wi-Fi watchdog

> **New, not tested on a real Pi.** The decisions are tested with a fake `nmcli` (`scada/_wifi_watchdog_test.py`).

Why: on one Pi 4 the Wi-Fi chip had a scan error (`brcmf_cfg80211_scan: scan error (-52)`), a few joins to a weak
phone hotspot failed, and NetworkManager then marked the connection failed (`no-secrets`) and never tried again.

`install-wifi-watchdog.sh` (run by `pi/install.sh`, the easy install and every `install-auto-update.sh` run, so an
existing Pi gets it with its next update; by hand: `sudo sh pi/install-wifi-watchdog.sh`):

- writes `/etc/NetworkManager/conf.d/pelletpi-wifi.conf` (`wifi.powersave = 2`; `install-wifi-setup.sh` too) and
  sets `connection.autoconnect-retries 0` and `802-11-wireless.powersave 2` on every Wi-Fi client connection
  (found by type, access points skipped, changed only when not set yet). The setup page does the same for the
  network it saves, and the watchdog checks again after every start and every hour;
- installs the setup hotspot when it is missing, and `pelletpi-wifi-watchdog.timer` (every minute, as root):

| Without network for | The watchdog |
|---|---|
| 0-2 min | nothing |
| 3 min | logs "lost", `nmcli connection up` the known Wi-Fi (by UUID; also clears the "failed" mark) |
| 5 min | radio off/on, then connection up |
| 7 min | reloads `brcmfmac` once (earlier when the kernel log has 2 scan errors in 10 min or wlan0 is gone; at most every 30 min, 4 times per start) |
| 10 min | the setup hotspot service opens `pelletpi-setup` (the watchdog starts the service if it is enabled but not running) |
| later | connection up every 3 min and the radio every 20 min while the hotspot is off; nothing while it is on |
| after 1 h | connection up every 15 min, the radio every 2 h (1.1.1) |
| any time | nothing while NetworkManager is joining by itself (state "connecting"); after 5 such runs in a row it acts anyway |
| back | logs "back" with the lost and back times |

Never touches the boiler's USB adapter or the container. Events: `data/wifi-watchdog.jsonl` (no network names; when it
is trimmed the repeated "action" lines go first, so the lost / back events stay);
the phone alert "internet was down" adds "Wi-Fi was lost at hh:mm and came back at hh:mm". Look without changing
anything: `sudo python3 /usr/local/lib/pelletpi/pelletpi_wifi_watchdog.py --dry-run`. Off: `WIFI_WATCHDOG=no` in
`pelletpi/settings.txt` on the boot drive (or `/etc/default/pelletpi-wifi-watchdog`). Check power save:
`sudo /sbin/iw dev wlan0 get power_save`.

### What is untested

- cloud-init running our `vendor-data` script on Raspberry Pi OS (main trigger); the `cmdline.txt` fallback
  is the same method as the tested `pelletpi-setup.sh`.
- The whole unattended run (Docker install, build, port 80, restart), the setup page and the status file.
- `make-image.sh` and Imager settings on a custom image.
- The update (nightly and from the page), the test after the swap, the roll-back, Go back and the updater
  replacing itself, on a real Pi with Docker and systemd.
- The Wi-Fi setup hotspot (scan, hotspot, joining, fallback) on a real Pi 4.
- The Wi-Fi watchdog (reconnect, radio, driver reload, the two connection settings) on a real Pi 4.

## 1. Write the card

Use Raspberry Pi Imager. In the settings, choose a host name (e.g. `pelletpi`), a user, your SSH public key,
your Wi-Fi and your time zone. Your Wi-Fi password and keys stay on your card only. Never commit them.

## 2. Add the USB-C network setup

After writing, open the card's boot partition (`bootfs`) on your PC:

1. Copy `pelletpi-setup.sh` to the root of `bootfs`.
2. In `config.txt`, add at the end, under `[all]`:
   ```
   dtoverlay=dwc2,dr_mode=peripheral
   ```
3. In `cmdline.txt` (one single line, do not add line breaks), add at the end:
   ```
    systemd.run=/boot/firmware/pelletpi-setup.sh systemd.run_success_action=reboot systemd.unit=kernel-command-line.target
   ```

On the first start the Pi runs the script once, removes it from `cmdline.txt` and reboots. The script:

- makes the USB-C port a network adapter that Windows, macOS and Linux recognise by themselves
  (RNDIS with Microsoft OS descriptors), with the Pi at `10.55.0.1` handing the PC an address;
- writes `pi-setup.log` and, after every start, `pi-diag.txt` to `bootfs`, so you can read the Pi's
  status by putting the card in any PC.

## 3. Connect

Plug the Pi's USB-C port into the PC (this also powers the Pi; use a strong USB-C port), wait about 2 minutes,
then log in with the user you chose in Imager:

```bash
ssh <user>@10.55.0.1
```

## 4. Docker

```bash
sudo apt-get install -y docker.io docker-compose
sudo usermod -aG docker $USER
```

Then follow the main README. Or, after cloning, do steps 4-6 in one go: `sudo sh pi/install.sh`.

## 5. Page without a port number (optional)

```bash
sudo sh pi/enable-port-80.sh
```

Then the page opens at `http://pelletpi.local` (no `:8787`).

## 6. Logging for long tests (optional, recommended)

```bash
sudo sh pi/install-pi-logging.sh
```

Writes one line of Pi health per minute to `data/pi-health-*.jsonl` and keeps the system journal across
restarts. Works without internet.
