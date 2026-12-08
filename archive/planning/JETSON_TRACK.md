# Jetson track: smooth motion from the Jetson

> **History.** This is the record of the breadboard build. The sketches it names are now in `archive/breadboard/` and use the breadboard pins. The firmware in use is `firmware/j_mega`, on the Mega Shield: see `docs/ARCHITECTURE.md`.

Started 2026-10-27 on branch `jetson-motion`. This replaces steps 12 to 15 and 17 of `BUILD_PLAN.md` for now. Steps 8 to 11 (switches, homing) wait until the limit switches are installed.

## Starting point

- Both axes are tuned (theta 65.10 steps/deg at 1/16, r 200 steps/mm at 1/8). Accuracy is assumed; precision gets checked as we test.
- No limit switches yet. Both axes are placed by hand before the motors are powered, and that pose is (0 deg, 0 mm).
- Electronics on a breadboard for now; perfboard or PCB later. All pins stay in one block at the top of the sketch, so moving boards only means editing pin numbers.
- The rod nut to rail bearing coupling is temporary and gets reprinted; it doesn't change the code.
- The Jetson is connected to the Mega over USB and works.

## How motion works (the decision)

The Mega plans the motion, the way most hobby CNC and 3D printer firmware does (GRBL, Marlin):

1. The Jetson sends points in step 7's syntax: `T 45 R 10`, optionally with a speed, `F 50` (percent of the tuned maximum).
2. The Mega puts each point in a queue (31 moves) and answers `ok` as soon as it is queued, not when it is reached. When the queue is full it holds the `ok` until there is room, so the Jetson can't overrun it.
3. A timer interrupt steps both motors. The axis with more steps sets the pace and the other follows along a straight line in (theta, r), so they start and finish together.
4. A planner looks over everything in the queue: it only slows down where it has to (sharp direction changes, a slower point, the end of the queue) and keeps moving through gentle bends. No stop at every point.
5. The Mega says `done` when the queue is empty and the motors have stopped.

This is a departure from `SYSTEM_PLAN.md`'s "plan B" (the Jetson planning timed waypoints). Plan B stays possible later for the page turn, where pump and valve events have to happen at exact points on the path.

## The sketches

All in `Testing/jetson_track/`, each built on the one before and on `step07_serial` (same TUNE block, calibration, pins, `T`/`R` syntax and replies). You only need to flash `j_mega`; the others show each feature on its own and are there to fall back on if something misbehaves.

| Sketch | Adds | Test, done when |
|---|---|---|
| `j1_timer` | Steps come from a Timer1 interrupt, `loop()` stays free. One axis per line. | It prints the position while moving and the LED blinks; step count exact |
| `j2_two_axes` | Both axes in one move, starting and finishing together | `T 60 R 40`: both stop at the same moment; repeat and the end point repeats |
| `j3_queue` | Move queue, `ok` = queued, `done` = finished, `?` status | Paste 50 points quickly: none lost, final position exact (still stops at each point) |
| `j4_smooth` | Planning over the queue, speed per move (`F`) | A circle and a square of short segments run smoothly, slowing only at the square's corners |
| `j_mega` | `!` stop, `I` config line, limit switch alarm (off until switches are fitted), `CLEAR` | The one to flash |

## Protocol (j_mega)

Host to Mega, one line each, wait for `ok` or `err ...` before the next:

| Line | Meaning |
|---|---|
| `T <deg> R <mm> F <pct>` | queue a move; any of the three can be left out (missing axis stays, F stays until changed, default 100) |
| `P` | position: `theta 12.345 deg (803 steps), r 4.000 mm (800 steps)` |
| `I` | config line (limits, speeds, steps per unit) |
| `CLEAR` | clear an alarm |
| `HOME`, `HOME_T`, `HOME_R` | home both axes or one (`ok` when finished) |
| `MEASURE_T` | with theta homed, sweep right to the `theta_max` switch and save the point 2 deg short of it as the theta maximum (EEPROM) |
| `TMAX <deg>` / `TMAX` | set the theta maximum by hand (saved) / go back to `TEMP_THETA_MAX_DEG` |
| `SET_HOMED T <deg> R <mm>` | manual override: the arm was placed by hand at this pose; the axes named are homed there, nothing moves |
| `TUNE THETA_ACCEL 60` / `TUNE RESET` | change a speed limit while running, saved in EEPROM: `THETA_` or `R_` with `SPEED`, `ACCEL`, `START` or `JUMP` (corner jump) / back to the code's values. The page's Tuning panel sends these |
| `SWITCHES OFF` / `SWITCHES ON` | ignore the limit switches (unplugged) until the next reset / use them again. While off, `HOME` and `HOME_T` are refused |

Single characters, handled at once (no newline needed): `?` status line, `!` stop now and empty the queue.

Mega to host: `ready`, `microstepping: ...`, `config ...` at startup; `ok`; `err <reason>`; `done`; `stopped`; `ALARM limit <switch>`; `S state=... theta=... r=... queue=... feed=... speed=... alarm=... limits=...` for `?`.

The host reads the `config` line, so limits and speeds are no longer copied by hand.

## Jetson host

`host/arm_host/arm_host.py` (Python 3.6, standard library only) with a web page, built from `host/step07_host`:
- Modes: `shell` (type commands), `run path.csv`, `ui` (web page at http://192.168.55.1:8000), `--fake` for a simulated Mega.
- Streams paths by sending the next point as soon as the last `ok` arrives, which keeps the Mega's queue full.
- Stop sends `!`, which stops immediately (step 7's stop could only wait for the current point).
- Status of both devices: Mega (state, position, queue fill, speed, feed, alarm, switches, config, firmware line) and Jetson (CPU temperature, load, memory, disk, uptime, link traffic and reply times).
- Jog buttons, feed slider, command line, path drawing and shapes, log.

## Limit switches and homing

Fitted 2026-10-28: both theta switches, normally closed: `theta_min` on the left end of the sweep (pin 8) and `theta_max` on the right end (pin 9), equidistant from the machine's center line. Positive theta moves the arm from the left side to the right side (seen from above, as the reader sees the book). r has no switch yet (`-1`).

r is the distance from the center (the pivot axis): `HOME_R` is sent with the carriage at the center, and the furthest r is 144.59 mm (`TEMP_R_MAX_MM`, measured 2026-10-28). The page's R0 is 0 for the same reason.

Homing (`j_mega`):
- After power-up nothing is homed; the startup output says so and moves of an unhomed axis get `err theta not homed` / `err r not homed`.
- `HOME` homes both (r first, then theta); `HOME_T` and `HOME_R` home one. The answer `ok` comes when homing is finished; progress lines start with `#`.
- theta: fast toward the left switch (`HOME_SEEK_SPEED`, 15 deg/s), back off 3 deg, slowly touch it again (2 deg/s), call that point 0 deg (`THETA_HOME_DEG`), pull off 2 deg. The theta soft minimum is 2 deg, so normal moves never press the switch. If the arm starts on the switch it moves off it first.
- r: no switch yet, so `HOME_R` makes the carriage's current position r = 0. Place it by hand first.
- `!` during homing stops it (that axis stays unhomed). A limit switch alarm un-homes its axis: `CLEAR`, then home it again.

During every move each axis watches both of its switches: the one ahead gives `ALARM limit <switch>`, the one behind (or one it moves away from that doesn't open within 4 deg) gives `ALARM wrong_switch <switch>`, meaning swapped pins.

The theta maximum: after homing, press "Sweep max" on the page (or send `MEASURE_T`). The arm sweeps right until `theta_max` trips, and the Mega reports where it tripped, how far apart the switches are, the middle of the sweep, and the new theta maximum (2 deg short of the switch). That value is saved in the Mega's EEPROM, so it survives resets, and the page shows the `#define TEMP_THETA_MAX_DEG ...` line to put in the code if you want it as the default. The θ max box and "Set" change it by hand (`TMAX <deg>`, refused at or past the switch); "Code value" forgets the saved one (`TMAX`). Since the switches are equidistant from the center line, the middle of the sweep is the center line.

An unfitted switch pin must stay `-1`: an unconnected normally closed input reads as pressed. When r gets switches, fill in `LIMIT_R_*_PIN` and `HOME_R` becomes a real seek toward `r_max` (`R_HOME_DIR`, `R_HOME_MM`).

Before relying on it:
1. `step08_switches`: press the switch by hand, check `theta_min` prints, wiggle the wire, run moves and check no blips.
2. The first few `HOME`s: keep a hand near the power, and check the arm moves left toward the switch. If it moves right, flip `THETA_DIR_INVERT` (then positive theta must still go left to right).
3. Leave at least 5 deg of free travel past each switch before anything hits a hard stop.
4. After homing, "Sweep max" once, and check the reported span against the arm.

## Order of work

1. Write `j1` to `j4` and `j_mega`, compile all, test the motion in a simulation of the Mega (exact counts, both axes finish together, no stops between points, corners slow down).
2. Host plus web page, tested against a fake Mega and against the real firmware running in the simulation.
3. You flash `j_mega` and copy `host/arm_host` to the Jetson, then run the tests in the table above on the real arm.

## Status (2026-10-27)

Built and tested in simulation, not yet on the arm:
- All five sketches compile for the Mega with no warnings (`j_mega`: 14 KB flash, 2.4 KB RAM). The step interrupt's worst case is about 500 of the 640 cycles in a tick.
- In a simulation running the sketches' real interrupt and `loop()` (loop only every 1 to 2 ms): exact step counts, both axes start and finish within 5 ms of each other, 50 streamed points all queued (queue full at 31), F50 takes twice as long as F100.
- Smoothness: a 180-segment circle never drops below 55% speed with `j_mega` and takes 35 s; `j3_queue` (stop at every point) drops to 6% at every point and takes 63 s. A 160-segment square runs at full speed along the sides and slows to 13% only at its corners.
- Each axis' step rate never changes by more than its start-speed jump plus its acceleration.
- `!` empties the queue and stops at once; the limit switch alarm (with pins filled in) stops at the switch, refuses moves until `CLEAR`.
- The host, against the real firmware behind a pseudo-terminal: a 182-point circle from rest, STOP mid-path, jog, status, all from the web page. On the Jetson's Python 3.6.9: runs with `--fake`.

Next, on the real arm: flash `j_mega`, copy `host/arm_host` to the Jetson, place the arm at the start pose, connect, and work through the "Test, done when" column above with the web page.

## Tuning (2026-10-28)

- r top speed 40 mm/s (8000 steps/s at 1/8), r acceleration 150 mm/s^2 (was 10 and 50).
- Corner jump per axis (`THETA_CORNER_JUMP_DEG_S` 10, `R_CORNER_JUMP_MM_S` 8): the largest sudden speed change allowed where two moves meet. It used to be the start speed (5 deg/s, 2 mm/s), which made the arm slow down at every point of a curve drawn with many short moves. In simulation an X/Y circle of 1 mm pieces went from 22 slowdowns below 60% speed (average 52%) to none (average 93%). If an axis loses steps at sharp corners, lower its corner jump.
- Targets within 0.01 deg/mm of a soft limit are clamped instead of refused (homing leaves theta at 1.997 deg, a hair under the 2 deg minimum, because of whole steps).
- Web page: "θ only (arc)", "r only (radial)" and "Axis snap" drawing tools make moves that turn one axis only; X/Y lines are split only as much as needed to stay within 0.2 mm of the line (a drawn circle is 73 points instead of 145), and freehand strokes are simplified to within 0.3 mm.

## Theta range (2026-10-28)

Sweep max on the real arm: `theta_max` trips at 153.880 deg, so the switches are 153.88 deg apart and the machine's center line is at 76.940 deg. The theta maximum is 151.88 deg (2 deg short of the switch), saved in the Mega's EEPROM and now also the code's default (`TEMP_THETA_MAX_DEG` in `j_mega`). r runs 0 to 144.59 mm from the center.

Later the same day: moving left from the right end made the theta gears click and skip (r at 0, motor holding fine, left end fine), and the arm fell onto `theta_max`. 140 deg is the highest angle that lifts reliably, so the theta maximum is 140 (`TMAX 140` on the Mega, and the code's default) until the gear mesh and motor mount are checked. If a new Sweep max reports more than 140, set 140 again in the θ max box.

## Theta stalls on quick moves (2026-11-04)

With many close points where theta has to go back and forth quickly, the theta motor stalled and the arm fell. Vref was theta 0.8 V, r 1.2 V (on R100 sense resistors that is about 1.0 A and 1.5 A; the motors are rated 1.5 A). The theta defaults were lowered from 40 deg/s, 120 deg/s^2, start 5, corner jump 10 to 30, 60, 3 and 4, and every speed limit can now be changed from the page (Tuning) without flashing. Raising the theta current (Vref about 1.0 to 1.1 V on R100, with a heatsink) gives the motor more torque.
