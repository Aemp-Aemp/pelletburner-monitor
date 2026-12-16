# Changelog

What changed in each version of the pellet burner monitor. The newest version is at the top.
The version is shown at the bottom of both pages, in Settings → About this monitor and in `/status.json` (`"version"`).
A release is a git tag like `v1.0.0`; the Pi's auto-update only installs release tags.

## 1.1.1

### Fixed
- An update now refreshes everything the monitor put on the Pi: `pi_health.py` (so the 1.0.13 fix for a full journal reaches Pis installed earlier), its timer, the journal limits, the setup hotspot's service and port 80. A timer or port 80 the owner turned off stays off.
- The ash bin alert (and the other one-time alerts: cleaning, silo low, ash plate, Pi disk / power / heat, weak Wi-Fi) is kept when the Pi is offline and sent when the internet is back (only the newest of each kind, never at the cost of a kept alarm, and not when it is over by then: bin emptied, silo filled, the Pi fine again, or a Pi / Wi-Fi one a day old). Before, it was lost for good.
- Phone commands: the listener tries again within seconds when the internet comes back, and after a stream that worked (ntfy's "open", or 30 s open); it waits at most 2 minutes between tries, 12 minutes when the server refuses (429 / 403 / 404). One log line per outage, plus one "listening again".
- Phone commands: a `status` sent up to 5 minutes before a restart or update is still answered (once). Start and stop keep the strict rule. Each command received and each answer sent is logged (never the code or PIN).
- Alerts: the "new try in ..." lines are quiet during an outage.
- Heating plan: the low-power stop is no longer delayed by 1 % blips. A reading 1 % over "stop at" keeps the 2-minute wait going; it starts over only after a minute above that. The stop itself needs a reading at or below "stop at"; /classic says "just above" (no countdown) while it is over the limit.
- Wi-Fi watchdog: after the first hour without Wi-Fi it reconnects every 15 minutes and turns the radio off/on every 2 hours (was every 3 and 20 minutes for days). While NetworkManager is joining by itself it waits, and acts only after 5 such runs in a row (stuck).
- Wi-Fi watchdog log: the lost / back events are kept; the repeated reconnect lines are trimmed first.
- Setup hotspot: when it could not start (the Wi-Fi radio busy), it tries again after 3 minutes, not 10 or 20.
- Setup hotspot during a long outage: 10 minutes on, 20 off (was 5 minutes in about 65). After a power cycle without network it opens within 10 minutes (about 20 when the old Wi-Fi is in range but refuses the Pi).
- **The house and the winter:** with only cold days (a first season that began in November) the line no longer guesses hot water far outside the data (it said 7.5 kg a day). The line finds its own hot water only with mild days (under 6 degree days, at least 3) as well as cold ones; until then (or when its hot water had to be kept within limits) it uses about 1.5 kg a day (or the summer days' mean) and says it is **rough**: hot water "not known yet", "On pace for" and "In a normal winter" rounded to 100 kg and marked rough. Hot water is never more than 4 kg a day, nor (with 3 or more mild days) the second-lowest kg of a mild day. The card says the days were too alike in temperature and what it still needs (mild or cold days); a rough line of last season is marked rough and not compared. One odd day no longer swings the line (median slopes).
- "Pellets and the weather" and "Did the change help?" (/home and /classic) no longer say "Learning: 18 of 14 days": with enough days they say the weather does not explain them clearly yet.
- The ash bin over full says "Full since about <date>: empty it" instead of "Full around <today>" moving along every day.
- Phone: a tap on the Long term charts (days, added up, the house, the burner) shows the item under the finger; a tap elsewhere hides it.
- "No outside temperature for 1 of these days" no longer counts today (it has no daily mean yet).
- The burner card's "I cleaned the burner" hint points to History (Burner health), not Pellets & ash.
- An older month the monitor only measured in part says "November 2026: 142 kg in 15 days (from 11 Nov)", not "so far" ("from <day>" only when it began after the 1st).
- Small things: the minutes-to-flame view shows "earlier" only with earlier months and draws the cleaning dot at the top; a week on its line says "on its season's line"; the burner's month bars mark this month "so far"; the section line drops "kg only"; the day tip reads "2026: 13 kg"; the normal winter says "not fetched yet", "being fetched now" or "could not be fetched yet" (new `nstate` values `busy` and `err`) instead of always "needs internet once".


## 1.1.0

### New
- History → **Long term** (Danish: Over tid): three new cards. **Pellets this year** (per month against last season, a click opens the days, or the season added up with a forecast; a weather mark per month and a short list). **The house and the winter** (kg against degree days, one dot per week, a line per season; how this winter compares with a normal one). **The burner's year** (starts, burning hours and minutes to flame per month, with the cleanings).
- The monitor keeps one small row per day for ever (`data/longterm.jsonl`): kg, starts, burning hours, minutes to flame, failed starts, outside temperature. It survives the 30-day clean-up. The first start fills it from the day files still on disk.
- The normal winter: with the outside temperature on, the monitor asks Open-Meteo's archive once for about 10 years of daily temperatures at the same rounded place (`data/wx_normal.json`; again at most once a year). Without it the cards say so and leave out "against normal".
- Settings → Pellets & ash: **Pellets bought in earlier years**, a kg number per season. The cards spread it over the days by the weather and mark those days as estimated. Estimated days never replace measured ones.
- New route: `GET /api/longterm` (read-only).

## 1.0.14

### Fixed
- The page server closes a connection that sends nothing for 30 s (a phone that left the Wi-Fi), so threads no longer pile up over weeks.
- "Set the silo on the boiler again" now also clears when you set the silo while the monitor was not running.
- The first start of 1.0.14 looks once through the kept history, in the background, for a counters jump the monitor missed (from before 1.0.13).
- Both pages show the version that runs, also in the update card and after a hand deploy.
- "With this plan, about a day" leaves out "Started by hand" and says so.
- /classic: the silo tile says when the counters went back; /home and /classic use the same counters text.
- A clock step (time sync) no longer shortens the heating plan's waits, or holds up the alerts' 1-minute checks.
- Wrong phone PIN tries are forgotten after 24 hours. 3 wrong tries within a day still lock for 15 minutes.
- A start or stop found at a restart is now sent as "found at restart", not as if it just happened.

## 1.0.13

### New
- "Pellets and the weather" also learns from days the Pi was offline: when it is back online it fetches the outside temperature of the days it missed (up to 3 months back).

### Fixed
- Phone alerts work again after the Pi was offline at start: the Wi-Fi watchdog gives the monitor the Pi's current DNS servers (no restart).
- "Internet was down" is kept until it can be sent, says how long in minutes, hours or days, and only the newest daily summary waits in the queue (also when 1.0.12 kept several).
- No false "no contact with the boiler" when the Pi's clock is set after a start without internet.
- The page says so when the Pi has internet but the monitor cannot reach the alert server.
- The setup hotspot no longer keeps the Pi off a known Wi-Fi: it joins a known Wi-Fi in range, and opens only every 30-60 min after 2 unused rounds. A Wi-Fi that never worked (a typo in Imager) does not count: the hotspot still comes after 3 min. When a known Wi-Fi will not take its password (new router password), the hotspot comes back about every 15 min.
- The watchdog waits for the Wi-Fi to be ready and scans before it joins.
- Less log and journal noise: one "failed" line per outage, and the clock check no longer runs `timedatectl` every minute.
- A power cut or restart during a start no longer loses that start: it is recorded once, with the right time to flame. A start that began while the monitor was off gets no record with a too short time to flame.
- /classic: a state change found at a restart says "found at restart", not "already in alarm when the program started".
- After a restart the log shows the state the boiler is in now (for example IGNITION → RUNNING), so the times in each state stay right.
- A burn started by a plan period keeps that period's "stop at" after a restart.
- A plan period no longer stops a burn that was already running when the period began. Its own "stop at" only holds for the burn it starts.
- When the Pi's clock is set (time sync after a boot without internet), start times and "no fresh data" are no longer thrown off.
- Rows saved just after a power cut can be older than the rows before it. Summaries, start records, the flame sensor and the graphs no longer get confused by them.
- After a power loss the boiler can put its counters back to old values. The monitor notes it once, asks you (EN + DA) to set the silo content on the boiler again, and the silo-low alert and Home Assistant leave out the jump until you do.
- Pellets at home no longer start to rise after 30 days, when old history files are deleted. Existing installs carry on by themselves.
- No internet for days: the line on the Now page said "for 162 min". It now says since when ("since 29 Nov 14:16"). /classic shows the line too.
- Settings → Outside temperature: an old reading no longer says "now"; it shows how old it is.
- "Pellets and the weather" says when no outside temperature has come for a day, and "Pellets per day" notes days without one.
- Phone alerts: shows how many messages wait and when the last one got out (with a monitor that sends it).
- Pellets: "≈ N days" now reads "to empty" (the buy date keeps the reserve); the daily use and the plan's daily total say how many days they use.
- "I cleaned the burner": "Burner pot and ash" in English, and no button name that only /classic has.
- "Did the change help?" says it compares at most the 20 starts nearest the change on each side.
- Now chart: plan names no longer sit on the boiler line, and "now" moved to the time axis. Map: town names no longer cover the chosen place.
- The footer shows the version that runs, and its "No internet" line says it is about the update check.
- Discoveries are built in their own low-priority process from at most 31 days (1-s rows for the last 3 days, 10-s history before), so they need about 100 MB instead of several GB and never hold up the boiler link. After a power cut they skip rows whose time went back, instead of mixing them in.
- "Pellets per period": a start from the phone, web page, Home Assistant or boiler panel counts as "Started by hand", not "Boiler on its own".
- A clock jump (time set after boot) no longer makes the monitor think the board went silent and reopen the port.

## 1.0.12

### New
- Heating plan, "Pellets per period": a total line, "With this plan, about N kg a day", so you see what the plan uses daily.

## 1.0.11

### Better
- "Did the change help?" needs 8 starts on each side and a clear difference before it says better or worse, so it is rarely fooled by chance. If the flame came sooner but more starts failed, it says "mixed". Pellet batch names that differ only in capitals count as one batch.
- "Pellets and the weather" uses the same kg as the rest of the page, counts days without burning, says "roughly" while it is young, and only takes over the "Buy before" date after 21 learned days and inside the temperatures it has seen.
- One rule for a real lighting everywhere (no relights, no starts that went on burning).
- Burner health gives the same verdict on the page, in Home Assistant and in the phone alert; it says "Still learning" instead of "All good" while rows are learning.
- "Picture for service" uses the right factory values for your software.
- Discoveries use the same state names and the same pellet numbers as the rest of the page.

### Fixed
- Danish dates no longer end with two full stops.
- Phone: "Flame and fan by power" shows hours; the Today chart labels no longer run into the "now" line; the /classic tabs wrap instead of hiding.
- "1 emptying(s)" reads "1 emptying".
- Removed the unused "pump start" setting and other leftovers.

## 1.0.10

### New
- "I cleaned the burner" asks what you cleaned: burner, herd and ash / fan and chamber / flame sensor glass. Only those parts learn again.

### Better
- Phone: a start or stop that is more than 5 minutes old (for example after the internet was down) is not acted on; you get "Too old: send it again". Repeats act once.
- Phone alerts: alarms and other important messages are kept while the internet is down and sent when it is back, with the time they happened. The daily summary is marked done only when it was sent.
- "Monitor updated" has its own slot, so a restart message can no longer swallow it.
- The automatic update installs only at night; after a restart it only tidies up an interrupted update.
- Home Assistant: the old auto-start schedule switch is gone; "last lighting time" is the time to flame of real lightings; the start counter is no longer seen as a meter reset after a power cut.
- Raspberry Pi: the status says "hotspot" when the Pi is on its own setup Wi-Fi; the Wi-Fi watchdog sees the scan failures seen on a real Pi; records after a power cut are no longer lost.
- Docs: what you need (USB-RS-485 adapter, cut cable to J4), the install order (IO BOKS on after the page opens), the IO BOKS menu path, unzipping on Windows, when pelletpi.local does not open, getting help, cleaning, and a Danish "Start her".

## 1.0.9

### Better
- Pellets & ash: pellets left, then Pellets per day (full width), then the ash bin, then Pellets and the weather.
- History: Burner health, then Lighting time per start, then Starts per day (full width), ..., Did the change help? just above Recent events.
- Burner health is only on History now; its "I cleaned the burner" button is there too.
- All cards on /home have the same width, padding and spacing; long titles no longer squeeze on a phone.

### Fixed
- Two timing races in a Wi-Fi setup test (no change on the Pi).

## 1.0.8

### New
- "Did the change help?" (History): every cold start as a dot, a line where a setting, the pellet batch or a cleaning changed, and a plain verdict for time to flame, full heat, failed starts, flame strength and short burns: better / worse / the same / too few to say.
- "Pellets and the weather" (Pellets & ash): learns your house's line (kg a day against the outside temperature). Until it has 14 good days it says "Learning". Then: "At 0 °C about X kg a day" and the coming week in kg from the weather forecast. kg only.
- Phone alerts: after an update the message says "Monitor updated: now on v1.0.8 (was v1.0.7)", or that the update did not work and it went back.

### Better
- Discoveries: the misleading "How fast the boiler warms at each power" chart is gone.

## 1.0.7

### Better
- README: a short Start here (what you need, how to install, where the help is). README and guide describe Check / Install and the nightly switch.
- Every release has pelletpi-card.zip attached (made by GitHub itself).

### Fixed
- A test that sometimes failed on GitHub (Wi-Fi setup); no change on the Pi.

## 1.0.6

### Better
- New guide pictures (made from the demo), including Burner health and the update card.
- /classic Overview: the temperature control line says PID with P, I and D and the factory values.
- /home: a little more room under the big boiler number.
- The Pi tests run with all the other tests.

## 1.0.5

### Fixed
- GitHub's own test machine installs the picture library too; no changes on the Pi.

## 1.0.4

### New
- History tab: Burner health is the hub. Time to flame, Flame sensor and the new Fire rescues row open in place: closed when all is fine, open by themselves when something needs a look.
- Time to flame shows the last 10 starts (who started it, time to flame, time to full heat, off before), a line where a boiler setting changed between them, and the lighting settings compared with their typical time to flame. The "Trouble lighting?" help is inside it.
- Fire rescues: when each one happened and whether the boiler relit it.
- Phone alerts: the reply to "status" includes a picture of today's and tomorrow's graph (07:00-22:00, at most once an hour), with Danish letters.

### Better
- The flame sensor check learns from short burns (ready after about 2-3 days) and from the saved history, instead of needing 6 h of steady burning.
- Settings → About this monitor shows the port the browser uses.
- /classic: the old start windows and three cards that the new page already has are gone.

### Fixed
- "Off (h)" before a start is known again after a restart of the monitor.
- A start that went on burning without lighting is no longer counted as a start in the averages.
- GitHub's own test no longer fails on a new version number.

## 1.0.3

### New
- Wi-Fi watchdog on the Pi: if the Wi-Fi is gone for 3 minutes it reconnects by itself, restarts the Wi-Fi if needed, and opens the setup Wi-Fi after about 10 minutes. The Pi never gives up on a known Wi-Fi and Wi-Fi power saving is off.
- Switch in the update card: Automatic updates at night on/off.

### Better
- Check for update only looks; Install X installs. Nothing is installed until you press Install.
- The phone alert about lost internet says when the Wi-Fi was lost and came back.

## 1.0.2

### Fixed
- Update card: after Go back it says you went back (not that the version failed) and offers Try again.
- The update card follows a button press by itself; no need to reload the page.

## 1.0.1

### Better
- A test of the automatic update: no changes you can see, only the version number.

## 1.0.0 (the first release)

Everything in 0.9.0, plus:

### New

- Start and stop from the phone (optional, off by default): send "start" or "stop" in the ntfy app, then reply
  with a one-time code and your PIN. Refused during an alarm; 3 wrong tries lock it for 15 minutes.
- Phone alert when the Wi-Fi was weak for 30 minutes or the internet was down, and a notice on the home page.
- Heating plan tab: "How the plan works out" - was the house warm in time, and pellets used per period.
- Warm by: the boiler starts earlier by its own learned lighting and warm-up time (at most 90 minutes extra).
- Boiler settings history: every change of a boiler setting is logged (also one made while the monitor was off);
  /classic Analysis shows the last 10 in plain words.
- History: short burns (under 30 minutes) are shown as the light part of each bar in "Starts per day".
- The home page shows a short notice while the monitor cannot save data (full SD card).
- One-command install on the Raspberry Pi: `sudo sh pi/install.sh`.
- `AI.md`: a short install guide for your own AI assistant, with the safety rules it must follow.
- Tests run on GitHub on every push and pull request (`run_tests.py --no-browser` skips the browser tests).
- "Trouble lighting?" card (/home History, /classic Analysis): how the last 10 starts went, the boiler's lighting
  settings next to the factory values, and what to try, one thing at a time. "Copy lighting report" gives a short
  text to paste where you ask for help. Read only: the monitor changes no boiler setting.
- Update from the page (Raspberry Pi): a **Check for update** button in Settings → About this monitor checks,
  downloads and installs the newest release and shows each step, in English and Danish.
- **Go back to the previous version** for 14 days after an update (only while the boiler is off or waiting).
- Guide: what to do before and after upgrading the boiler's software (1.13 → 1.40 or newer).

### Better

- Safer updates: the new version must start, answer and reach the boiler again, or the Pi goes back by itself and
  the page says why. The updater never installs a pre-release or an older version and tidies up after a power cut.
  A Pi with the first updater needs `sudo sh pi/install-auto-update.sh` once.
- New SD cards point at the project's public repository, so they get updates out of the box.

- Much less Wi-Fi traffic: an open page uses about 10 kB a minute instead of about 100 kB a second. On slow
  Wi-Fi the pages no longer pile up waiting requests.
- No data on the page: it says "This device has no network" when the phone or PC itself is offline, instead of
  blaming the monitor.
- Daily phone summary covers the last 24 hours before it is sent (across midnight) and counts alarms.
- After the heating plan's own low-power stop, the headline says "Resting until 09:00" / "Hviler til 09:00"
  instead of "Paused by the page".
- Settings are a list of small pages and save at once. Number fields take plain digits only (also on /classic).
- The SD card is spared: settings are only written when something changed.
- Danish texts everywhere on the home page, including flame, hot-water, auto-start and alarm reset messages;
  plainer English and Danish wording overall, Danish decimal comma.
- Heating plan: the minimum boiler temperature shows "off" / "fra" instead of "0 °C".
- Burner health, Discoveries and the lighting-time card all use the same usual time to flame. The fan line says
  how many % slower the fan is.
- Fan relearn button: "Fan replaced or fan settings changed", so it is clear it is also for changed fan settings.
- After changing the boiler type, the usual lighting times start over (the page says so).
- Discoveries are kept over a restart.
- Charts use round axis steps (fan rpm in 1000 steps); short labels on the classic flame-and-fan chart on phones.
- Guide: the fan screen on controller 1.40, the hidden service menu with its default values, a warning that
  changing the boiler type resets other settings, and a short soot tip.
- Phone alerts: changing to a new topic is explained better and the old topic gets a last message.
- Log lines carry a local date and time; a full disk logs one line per outage, not one per write.
- More safety tests: a check-only boiler setting is proven never to be written, and the whole suite can run at
  any clock time.

### Fixed

- A setting that cannot be saved (full or read-only SD card) is no longer shown as saved; the page says so.
  Same for the pellet count and a new pellet batch.
- Full SD card: a write cut off half-way no longer spoils the next records.
- Bad values in settings (too big, not a number, wrong type) get a clear error instead of breaking the settings
  file.
- /classic "Pellet use" (and the kW from it) was about twice too high; it now agrees with the silo counter.
- /classic: the Power tile shows "–" while the burner is stopped, waiting or in alarm; the Analysis cards switch
  language at once; the state diagram says "stop" and "resting until …" like /home.
- A restart during a heating period no longer starts the boiler again when that period was already done.
- Warm mode no longer counts the same cool-down twice after a restart, which spoiled the warm-by start time.
- Phone commands work even when the Pi clock is off, a message is never acted on twice, and codes typed in other
  digit styles are accepted.
- Data files survive a power cut while writing; settings keep a backup copy that is used if the file is broken.
- Outside temperature just below zero shows "0.0°", not "-0.0°". Pellets: "Burned since" shows "0 kg", not
  "- 0 kg", before the first burn.
- Pellet batches whose names differ only in capitals or spaces count as one batch.
- Opening the page under a host name that is not allowed shows a plain message on what to do.
- On Windows, a web port already in use now gives a clear message instead of two programs sharing it.
- Burner health "Time to flame": no longer says "Still learning" when the usual time is already known, and it
  judges the last 3 starts that lit, not only the newest (one slow start showed a green tick).
- /classic Analysis: "Started by" is filled in when the page is opened straight on the Analysis tab.
- /classic Settings: the heating plan line is now Danish on the Danish page. Step by step no longer points at a
  highlighted card that is not there while running.
- /home day chart on a phone: crowded start times no longer lose their labels.

## 0.9.0 (never released; the state before 1.0.0)

The monitor as it was when the project went public:

- Two web pages: the home page (Now, Pellets, History, Heating plan, Settings) and the classic page with charts.
- Burner health checklist, lighting time per start, pellets per day, ash plate turns, alarms with what came before.
- Who or what started and stopped the boiler.
- Heating plan that can start and stop the burner (only when remote start is on).
- "Share my burner" and "Picture for service" pictures for a post or for help.
- Settings on the page and from `.env`; first-start guide.
- Home Assistant over MQTT, phone alerts (ntfy), weather.
- Raspberry Pi: Docker, ready SD card folder, one-command install (`sudo sh pi/install.sh`), safe auto-update
  (only while the burner is off or waiting).
- Try it without a boiler: made-up data and the replay tool.
- English and Danish texts. MIT license.
