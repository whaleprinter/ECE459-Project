# arm_host: the Jetson side of the Jetson track

Drives the `j_mega` sketch (`Testing/jetson_track/j_mega`) over USB serial. Python 3.6, standard library only, so nothing to install on the Jetson.

## Setup (once)

- Flash `Testing/jetson_track/j_mega/j_mega.ino` onto the Mega (Arduino IDE, board "Arduino Mega or Mega 2560").
- Plug the Mega into the Jetson. It shows up as `/dev/ttyACM0`; your user is already in `dialout`.
- Copy this folder to the Jetson from the Mac (repo root):
  `scp -r host/arm_host lalitha@192.168.55.1:~/arm/`

## Flashing the Mega from the Jetson

The Mega can stay plugged into the Jetson. avrdude (the Arduino project's build for 64-bit ARM, version 8.0, the same one the Arduino IDE uses) is installed in `~/arm/avrdude`, no sudo or internet needed. Build the `.hex` on the Mac, copy it over, and flash it with `flash_mega.sh`, which stops the web page (it holds the port), flashes and verifies, and starts the page again:

```
CLI="/Applications/Arduino IDE.app/Contents/Resources/app/lib/backend/resources/arduino-cli"
"$CLI" compile --fqbn arduino:avr:mega --output-dir /tmp/j_mega_hex Testing/jetson_track/j_mega
scp /tmp/j_mega_hex/j_mega.ino.hex lalitha@192.168.55.1:~/arm/arm_host/
ssh lalitha@192.168.55.1 'cd ~/arm/arm_host && ./flash_mega.sh j_mega.ino.hex'
```

A new flash resets the Mega: home again (or switches off and Set as homed) afterwards. To reinstall avrdude: download `avrdude_8.0-arduino.1_Linux_ARM64.tar.gz` from downloads.arduino.cc on the Mac, unpack it and `scp -r` its contents to `~/arm/avrdude/` on the Jetson.

## Before moving: home

Opening the serial port resets the Mega, which then knows no positions: every move is refused until its axis is homed. Place the carriage at r = 0 by hand (r has no switch yet), then press Home "Both" on the page (or send `HOME`). theta goes left to its switch, backs off, touches it again slowly and ends 2 deg off it; r takes its current position as 0. `HOME_T` / `HOME_R` (or the θ and r buttons) home one axis. STOP aborts homing.

**Without the limit switches** (taken out, for example): unplugged normally closed switches read as pressed, so homing and every θ move would stop with an alarm (the Mega's startup says when both θ switches read pressed). On the page:
1. "Switches off" (two clicks): the Mega ignores the switches until it resets. Home θ is refused while they are off.
2. Place the arm by hand, type where it is in the Override θ and r boxes, and "Set as homed" (two clicks). Nothing moves; both axes count as homed at that pose.
Nothing stops θ at its ends while the switches are off: the soft limits (θ 2 to the θ max, r 0 to 144.59) are all that's left, and they are only right if the pose you typed is. "Switches on" (one click), or a reset, turns them back on.

r is measured from the center: place the carriage at the center before homing r. Its maximum is 144.59 mm.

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

## The web page

- STOP (top right): stops the arm at once and empties the Mega's queue (sends `!`). Works during a path.
- Drawing: click points or freehand, shapes, real-shape view (seen from above as the reader sees the book: theta 0 on the left) or joint view, "straight lines in X/Y" splits segments into 1 mm pieces (the Mega plans across them, so they no longer cause stop-and-go). R0 is the pivot-to-tool distance at r = 0: 0, since r is measured from the center; it only affects drawing.
- Move: Home (both, θ, r), θ max (Sweep max, set by hand, back to the code's value), feed slider (percent of top speed, used by Run and the jog buttons), jog theta and r, go to a point, "To start" (just off the theta switch, r 0), clear an alarm, send any command.
- Mega panel: which axes are homed, state (idle, run, homing, alarm, or "no status" if the Mega stops answering), live position (also the red ring on the drawing), queue fill, speed, alarm, switches, last event, limits and speeds read from the Mega, microstepping.
- Jetson panel: temperature, CPU, memory, free disk, uptime, addresses.
- Link panel: port, lines sent and received, ok and err counts, reply times (a long maximum is normal: when the queue is full the Mega holds its "ok" until there is room), status age, how many times the Mega restarted.

## How the streaming works

The host sends one point and waits for `ok`. `j_mega` answers `ok` as soon as the point is queued (31 moves of room), so the host keeps the queue topped up and the arm never waits for the Jetson. When the queue is full the `ok` waits until a move finishes; the host keeps waiting as long as the Mega's status says it is moving. `done` arrives when the queue is empty and the arm has stopped.

## Tested (2026-10-27)

Against the real `j_mega` firmware compiled for the laptop and running in real time behind a pseudo-terminal: status, config, a 182-point circle from rest (finishes exactly at its end point), STOP mid-path (queue emptied, arm stops and stays), jog, errors. On the Jetson's Python 3.6.9 with `--fake`: status (real Jetson temperature, memory, disk) and a full path run. Not yet tested with the real Mega and arm.
