# arm_host: the Jetson side of the Jetson track

To install, start and run the whole machine, see [docs/GUIDE.md](../../docs/GUIDE.md). Start it with `~/arm/arm_host/start.sh` on the Jetson. This file is the reference for the arm host itself.

Drives the `j_mega` sketch (`firmware/j_mega`) over USB serial. Python 3.6, standard library only, so nothing to install on the Jetson.

## Setup (once)

- Flash `firmware/j_mega/j_mega.ino` onto the Mega (Arduino IDE, board "Arduino Mega or Mega 2560").
- Plug the Mega into the Jetson. It shows up as `/dev/ttyACM0`; your user is already in `dialout`.
- Copy this folder to the Jetson from the Mac (repo root):
  `scp -r host/arm_host lalitha@192.168.55.1:~/arm/`

## Flashing the Mega from the Jetson

The Mega can stay plugged into the Jetson. avrdude (the Arduino project's build for 64-bit ARM, version 8.0, the same one the Arduino IDE uses) is installed in `~/arm/avrdude`, no sudo or internet needed. Build the `.hex` on the Mac, copy it over, and flash it with `flash_mega.sh`, which stops the web page (it holds the port), flashes and verifies, and starts the page again:

```
CLI="/Applications/Arduino IDE.app/Contents/Resources/app/lib/backend/resources/arduino-cli"
"$CLI" compile --fqbn arduino:avr:mega --output-dir /tmp/j_mega_hex firmware/j_mega
scp /tmp/j_mega_hex/j_mega.ino.hex lalitha@192.168.55.1:~/arm/arm_host/
ssh lalitha@192.168.55.1 'cd ~/arm/arm_host && ./flash_mega.sh j_mega.ino.hex'
```

A new flash resets the Mega: home again (or switches off and Set as homed) afterwards. To reinstall avrdude: download `avrdude_8.0-arduino.1_Linux_ARM64.tar.gz` from downloads.arduino.cc on the Mac, unpack it and `scp -r` its contents to `~/arm/avrdude/` on the Jetson.

## Before moving: home

Opening the serial port resets the Mega, which then knows no positions: every move is refused until its axis is homed. Press Home "Both" on the page (or send `HOME`). r goes in to its switch first, then theta goes left to its switch; each backs off, touches it again slowly and ends 4 mm or 2 deg off it. `HOME_T` / `HOME_R` (or the θ and r buttons) home one axis. STOP aborts homing.

**Without the limit switches** (taken out, for example): unplugged normally closed switches read as pressed, so homing and every θ move would stop with an alarm (the Mega's startup says when both θ switches read pressed). On the page:
1. "Switches off" (two clicks): the Mega ignores the switches until it resets. Home θ is refused while they are off.
2. Place the arm by hand, type where it is in the Override θ and r boxes, and "Set as homed" (two clicks). Nothing moves; both axes count as homed at that pose.
Nothing stops θ or r at their ends while the switches are off: the soft limits (θ 2 to the θ max, r 4 to 193.5) are all that's left, and they are only right if the pose you typed is. "Switches on" (one click), or a reset, turns them back on.

r is measured from where the r min switch trips (the inner end of the slide). It has no switch at the outer end: only the soft maximum, 193.5 mm, stops it there. It was measured from the r min switch on 2026-12-04, after the arm was extended about 50 mm.

**Switch test** (Arm view): tap each switch by hand. The table shows what each input reads now and counts the taps; a switch passes once it has been seen pressed and released. Nothing moves, and it works with the switches off. The touch switch on the boom is listed too; the firmware only reports it for now.

Once after homing (and again whenever the switches move): press "Sweep max". The arm goes right until the θ_max switch trips; the page shows where it tripped, how far apart the switches are, the middle of the sweep and the new θ maximum (2° short of the switch), saved on the Mega. It also shows the `#define TEMP_THETA_MAX_DEG` line to copy into `j_mega` if you want that value as the code's default. The θ max box with "Set" changes it by hand; "Code value" goes back to the value in the code.

## Run it

Web page (from the Mac, over the USB-C cable):

```
ssh lalitha@192.168.55.1 'cd ~/arm/arm_host && (setsid nohup python3 -u arm_host.py ui > ~/arm/arm_ui.log 2>&1 < /dev/null &)'
```

then open http://192.168.55.1:8000 on the Mac. Stop it with:

```
ssh lalitha@192.168.55.1 'pkill -f "[a]rm_host.py ui"'
```

(`setsid nohup ... < /dev/null` keeps ssh from hanging; `-u` makes the log appear live; the `[a]` keeps pkill from matching its own ssh shell.)

From a terminal on the Jetson:

| Command | What it does |
|---|---|
| `python3 -u arm_host.py ui` | the web page (served on 192.168.55.1:8000, the USB link only) |
| `python3 -u arm_host.py shell` | type commands; `?` = status, `!` = stop |
| `python3 -u arm_host.py run path.csv` | stream a toolpath file, Ctrl-C stops the arm |
| `python3 -u arm_host.py status` | the state of the Mega and the Jetson as JSON |
| add `--fake` | a simulated Mega, no hardware |
| add `--port /dev/ttyACM0` | pick the port (default: the first one found) |

Toolpath files: one point per line, `theta,r` or `theta,r,feed` (degrees, mm, percent), or a command like `T 30 R 5 F 50`. Lines starting with `#` are skipped.

## The app

`arm_host.py ui` serves one app for the arm and the book camera, at http://192.168.55.1:8000 (the main screen) and http://192.168.55.1:8000/console (the small console screen, 800 x 480, also opened by "Pop out console"). `bookcam.py serve` must be running too: it stays a separate process so a slow page read can never delay the stop, and this app reaches it at `--cam` (default http://192.168.55.1:8001). The pages are in `web/`.

Views: Run (session, timer, live view), Arm (below), Turn (the page turn: drawing, parameters, step through, pump), Camera (calibration, setup check, reading numbers), Results (scans, corrections, PDFs), System (connection, Jetson, link, log, raw commands).

**The emergency stop is software.** It sends `!` over USB, so it needs the Jetson, the host and the USB link all working, and it does not cut power. When the link is lost the console says the stop cannot reach the arm. The Mega has no enable pin, so the motors stay powered and hold weakly; cutting 12 V would let the arm drop.

- It stays on until released (two presses, on either screen). The Mega itself does not latch `!`; `supervisor.py` does.
- If the arm was moving, the position is in doubt: the session will not resume until "The position is right" is pressed.

**One owner.** `supervisor.py` is in front of every motion and setup request. While the stop is on, a session runs, a path runs or the Mega is moving, those requests get HTTP 409. The console screen may only use named actions (`CONSOLE_POSTS` in `arm_host.py`); everything else gets 403. Nothing is authenticated: the address it binds to is the only protection, so do not serve it on 0.0.0.0 casually.

**The session.** Cycle: turn, settle, capture, read, wait for the timer. The timer starts when the page has landed. Pause takes effect between turns, because the Mega has no feed hold. To stop mid-turn, use the emergency stop. Events a person must answer hold the session: no book, no turn, extra sheets, wrong position, a failed turn, three unsure readings in a row, a Mega restart, a lost link. If no screen polls for 6 s the session pauses, or the arm stops if it is mid-turn.

**The page turn** is `page_turn.py`: lift, over to the search start, a touch search (`TOUCH`, stops on the roller's switch), bulge, pump on, sweep left, pump off below the pump-off angle, r out, rest. The Jetson runs it a stage at a time, and every number is in `turn_params.json` next to `arm_host.py`, set from the Turn view (drag the points or type them; Step through runs one stage per press). No touch, a refused move or Abort: pump off, r out where the arm is, then straight to rest. Until "Use for session turns" is ticked, the session runs by hand: Next page means "I turned it, capture now". `SETTLE_S` in `supervisor.py` (2 s) is a guess, not a measurement. With **Sweep on a circle around the spine** on, the sweep is planned in the page angle around the spine S (`arc_points`): waypoints every `arc_step` degrees at the bulge point's distance from S minus `arc_slack`, streamed to the Mega as one joined move. It needs `tool_r0` (pivot to roller at r = 0) measured. The spine is found by Find spine (`/api/turn/find_spine`): two `TOUCH` searches on the right page (the only one the roller reaches) at `probe_r1` and `probe_r2`, a line through them, and S on that line at the measured `spine_x` (`spine_from_touches`); `spine_y` is saved to the parameters.

**Park** (`/api/park`, in `page_turn.py`): pump off, r to the turn's out r (no further), θ to θ max, then r out to r max and `MOTORS OFF`. θ never swings with r far out: at r max it needs more torque than the motor has.

**θ slows down far out on r** (`far_r_feed_cap` in `page_turn.py`, applied in `MegaLink.move` and `touch_search`): a move that changes θ while r is beyond 100 mm anywhere along it gets its F capped, falling in a straight line to 40% at r max (was 145 mm / 50%). The Mega also lowers θ's acceleration the same way (`THETA_FAR_ACCEL_FROM_MM` 100, `THETA_FAR_ACCEL_PCT` 40, in the config line). Moves that change r alone are not capped. Each move line now carries its own F; the F asked for is kept for the next move. It runs in the turn runner's thread, so it owns the arm and the stop halts it. Parked, the button becomes Wake and home (`/api/wake`: `MOTORS ON`, then `HOME`); the Mega's homing moves θ off the θ max switch first (`HOME_UNPARK`).

**The pump** (`PUMP ON|OFF`, relay on D4): `/api/pump`. Off always goes through; on is refused while the stop is on or a turn or session runs. `!` and every alarm turn it off on the Mega.

A session does not survive restarting `arm_host.py`, though what was scanned stays under Results.

Try it with no hardware (`fake_cam.py` stands in for the camera; `--script no_book,extra` makes it report problems):

```
python3 fake_cam.py --port 8011 &
python3 -u arm_host.py --fake ui --host 127.0.0.1 --cam http://127.0.0.1:8011
python3 test_supervisor.py
```

### The Arm view

- Drawing: click points or freehand, shapes, real-shape view (seen from above as the reader sees the book: theta 0 on the left) or joint view, "straight lines in X/Y" splits segments into 1 mm pieces (the Mega plans across them, so they no longer cause stop-and-go). R0 is the pivot-to-tool distance at r = 0: 0, since r is measured from the center; it only affects drawing.
- Move: Home (both, θ, r), θ max (Sweep max, set by hand, back to the code's value), feed slider (percent of top speed, used by Run and the jog buttons), jog theta and r, go to a point, "To start" (just off the theta switch, r 0), clear an alarm, send any command.
- Mega panel: which axes are homed, state (idle, run, homing, alarm, or "no status" if the Mega stops answering), live position (also the red ring on the drawing), queue fill, speed, alarm, switches, last event, limits and speeds read from the Mega, microstepping.
- Jetson panel: temperature, CPU, memory, free disk, uptime, addresses.
- Link panel: port, lines sent and received, ok and err counts, reply times (a long maximum is normal: when the queue is full the Mega holds its "ok" until there is room), status age, how many times the Mega restarted.

## How the streaming works

The host sends one point and waits for `ok`. `j_mega` answers `ok` as soon as the point is queued (31 moves of room), so the host keeps the queue topped up and the arm never waits for the Jetson. When the queue is full the `ok` waits until a move finishes; the host keeps waiting as long as the Mega's status says it is moving. `done` arrives when the queue is empty and the arm has stopped.

## Tested (2026-10-27)

Against the real `j_mega` firmware compiled for the laptop and running in real time behind a pseudo-terminal: status, config, a 182-point circle from rest (finishes exactly at its end point), STOP mid-path (queue emptied, arm stops and stays), jog, errors. On the Jetson's Python 3.6.9 with `--fake`: status (real Jetson temperature, memory, disk) and a full path run. Not yet tested with the real Mega and arm.
