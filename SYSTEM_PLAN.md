# Page turner: system plan (Jetson + Mega)

Status: plan only, no code yet. Written 2026-10-15.

This replaces the parts of `page-turner-SPEC-v0.4.pdf` listed in section 1. Everything in the spec that this file doesn't contradict still holds (geometry, page model, turn sequence, protocol shape). When the decisions in section 10 are made, fold this file and the spec into a SPEC v0.5 so there is one source of truth again.

Priorities, from the brief:
1. Map out the path the arm takes (the planner).
2. Discretize it and send moves to the Mega in real time (streaming).
3. Later: CV with a Logitech webcam (book edges, page edges, page numbers) to steer the arm.
4. Later: save pictures of each page as scans.

This plan builds 1 and 2 fully, and leaves clean attachment points for 3 and 4.

---

## 1. Departures from SPEC v0.4

| Topic | SPEC v0.4 | Now |
|---|---|---|
| Motion architecture | Jetson plans, streams timed waypoints | **Same (plan B).** `sketch_oct1a` (the Mega-side planner) becomes a reference only. |
| Drivers | DRV8825, microstepping hard-wired | **A4988**, microstepping **set from code** (MS1/MS2/MS3 wired to Mega pins) |
| J1 gearing | 14T pinion, 90T gear (6.43:1) | **13T pinion, 96T gear (7.385:1)** |
| J1 microstepping | 1/16 | 1/16 (default, changeable in code) |
| Slide microstepping | 1/4 | **1/4** (default, changeable in code), was 1/16 on the bench |
| Homing | Break-beam flags (J1 at 90°, slide at inner end) | **Limit switches on both ends of both axes** (4 switches) |
| Sensors | MPRLS pressure, two AS5600 encoders, VL53L0X ToF | **Undecided.** First sensor: a **limit switch on the page grabber** (contact) |
| Seal / grip detection | Pressure predicates | Contact switch stops the descent; no grip confirmation until a sensor or the camera provides it |
| Jetson | Model TBD | **Seeed reComputer J10** (J1010, Jetson Nano 4 GB), **Ubuntu 18.04** |
| Camera | CSI or USB, TBD | **Logitech USB webcam** |

### Numbers that change

- J1: K_J1 = 200 x 16 x (96/13) / 360 = **65.64 microsteps per degree** (0.0152 deg per step). The spec's 180 deg/s peak becomes 11.8 k steps/s, inside the 20 k steps/s ceiling.
- Slide at 1/4: K_SL = 200 x 4 / 8 = **100 microsteps per mm**. 80 mm/s is 8 k steps/s.
- Slide at 1/16 would be 400 per mm, so 80 mm/s would be 32 k steps/s, above the ceiling. The firmware and planner must refuse a config like that (see 3.1).
- The torque budget (spec 3.9) changes with 7.385:1 (more torque at the arm, higher motor rpm for the same arm speed). Re-run it once masses are known.

---

## 2. System overview

```
 Jetson (Ubuntu 18.04, Python 3.6)                     Arduino Mega 2560
 ┌──────────────────────────────────────┐   USB    ┌──────────────────────────────┐
 │ UI / CLI                              │  serial  │ comms: parse lines, checksum │
 │ sequencer: turn sequence, retries     │ 500 kbd  │ waypoint ring buffer (64)    │
 │ planner: kinematics, page model,      │ <──────> │ step ISR: DDA, 20 kHz        │
 │          time parameterisation,       │          │ limit switches, homing       │
 │          20 ms waypoints              │          │ guards (grabber switch)      │
 │ link: reader/writer threads, credits  │          │ microstep pins, config       │
 │ book state  <── manual entry now      │          │ outputs: pump/valve/servos   │
 │             <── camera later (3)      │          │   (when fitted)              │
 │ capture / scans (4)                   │          └──────────┬───────────────────┘
 └──────────────────────────────────────┘                     │ STEP/DIR/MS1-3 x2
        │ USB                                          2 x A4988 + NEMA17
   Logitech webcam
```

Who does what:
- **Jetson plans and sequences.** It knows the geometry, the book and the page model, and turns every move into a list of 20 ms waypoints.
- **Mega executes and protects.** It plays waypoints back exactly, watches the switches, stops itself on a limit or a guard, and never waits on the Jetson for anything safety-related.

---

## 3. Mega firmware plan

### 3.1 Microstepping in code

- Wire each A4988's MS1, MS2, MS3 to Mega pins (6 pins total) instead of tying them HIGH. Proposed pins: J1 on 40/41/42, slide on 43/44/45 (check against your wiring).
- A4988 table (MS1 MS2 MS3): full = L L L, 1/2 = H L L, 1/4 = L H L, 1/8 = H H L, 1/16 = H H H.
- Config keys `MICROSTEPS_J1` (default 16) and `MICROSTEPS_SL` (default 4), applied at boot.
- Changing them is allowed only when the machine is not homed. Changing the mode changes the meaning of every step count, so the firmware clears "homed" and you home again. That avoids rescaling position counters.
- The firmware refuses a setting whose top speed would exceed the step ceiling: `axis max speed x K` must stay under 20 k steps/s. It reports `ERR BAD_ARGS` with the limit.
- The Mega reports the microstepping, gear teeth and lead in `HELLO` / `GET`. **The Jetson reads them at connect and computes K_J1 and K_SL from them**, so the two sides can never disagree.

### 3.2 Limit switches (both ends, both axes)

- Four NC switches to GND with pull-ups (broken wire reads as pressed). Pins from the earlier design: 22 to 25.
- Soft limits sit inside the switches. A switch hit during a normal move is a hard-limit alarm: stop at once, flush the buffer, clear "homed", report `EVT FAULT LIMIT <switch>`.
- Homing (from the earlier decision, confirm in 10): slide first, out to its fully extended switch (carriage clear of the book), then J1 to its 0 deg switch (arm horizontal, pointing right). Fast seek, back off, slow touch, pull off, then go to the rest pose. Homing uses the trapezoid mover on the Mega, not streamed waypoints.
- Switches are read in the ISR every few ticks with a short filter (about 1 ms), as in the earlier design.

### 3.3 Grabber contact switch

- One more switch on the page grabber that closes when it touches the page.
- Used as the **DESCEND guard**: the descent is a streamed segment flagged "stop on contact". The Mega checks the switch every 1 ms, ramps the feed to zero over a few mm, discards the rest of the segment and reports `STOPPED <sid> CONTACT <n1> <n2>`. The Jetson re-plans the rest of the turn from the real stop pose (spec 5.10, with the switch instead of pressure).
- If the descent ends without contact: `STOPPED <sid> NOCONTACT`, the turn aborts safely (no page there, or the stack height estimate was wrong).
- Limits of a contact switch: it says "touched", not "gripped". Until a sensor or the camera can confirm the page moved, a missed grab is only noticed after the fact. See 10.

### 3.4 Waypoint player (the core of plan B)

Follows spec 5.9 and 7.4 with these choices:
- Timer1 at 20 kHz. Each 20 ms waypoint is 400 ticks. Each axis adds |dn| to an accumulator every tick and steps when it reaches 400, so steps spread evenly and never exceed one per tick per axis.
- STEP pulse is set and cleared inside the same interrupt (A4988 needs 1 us high, 1 us low).
- DIR changes only at a waypoint boundary.
- Ring buffer of 64 waypoints (1.28 s of motion), 5 bytes each.
- Feed override f (0 to 1) stretches time: used for pause, guard stops and underrun, all of which stop on the planned path.
- Underrun: if the buffer runs dry mid-segment, ramp f to 0 over 40 ms, hold, report `EVT UNDERRUN`, resume when data arrives.
- Segment checks: `SEG` start counts must match the live counters; `SEGEND` end counts must match start plus the sum of deltas.
- Tags on waypoints fire outputs on the path (pump, valve, servos, MARK). Keep the tag table even before the outputs exist; unfitted outputs ignore their tags.

### 3.5 Firmware in increments (replaces BUILD_PLAN steps 12 to 16)

Steps 1 to 11 of `Testing/BUILD_PLAN.md` stay. Insert one step and replace 12 to 16:

| Step | Adds | Bench test, done when |
|---|---|---|
| 7b | Microstepping from code (3.1), plus HELLO and GET reporting it | Each mode turns one motor exactly one revolution; the slide at 1/4 moves exactly 8 mm per 800 steps |
| 8 to 11 | Limit switches, homing, alarm (as in BUILD_PLAN), with 4 switches | Unchanged |
| 11b | Grabber contact switch read only, then a slow guarded descent that stops on it | Stops within a few mm, 10 out of 10 |
| 12 | Timer ISR step generator, one axis, fixed rate | Exact step count, ISR time measured under 20 us |
| 13 | DDA across both axes from a hard-coded waypoint table | Both axes end on exact counts; motion smooth |
| 14 | Ring buffer + `W` lines typed or pasted, `SEG`/`SEGEND` checks | A pasted 50-waypoint segment runs; a wrong `SEGEND` is caught |
| 15 | Checksums, credits, heartbeat, feed override, underrun hold | A Python script streams 10 s with no underrun; stopping the script mid-run holds the motors on the path |
| 16 | Guarded segments (contact), STOPPED reports, tags | A streamed descent stops on the switch and reports the stop counts |

`sketch_oct1a` is reused only for pieces: the Timer1 setup, the port-register step pins, the limit switch filter and the homing state machine.

---

## 4. Protocol (Mega ↔ Jetson)

Take spec section 7 as the base. Changes:
- Remove pressure-specific commands and fields until a pressure sensor exists (`P` stream, `SEALWAIT`, `HOLDCHECK`, `CAL_PRESS`, `p` fields).
- `STOPPED` reasons: `CONTACT`, `NOCONTACT`, `STOP`, `LIMIT`.
- `HELLO` and `GET` carry `ms_j1`, `ms_sl`, `pinion`, `gear`, `lead`, the soft limits and the switch states.
- `SET MICROSTEPS_J1 <n>` / `SET MICROSTEPS_SL <n>` (UNHOMED only, see 3.1).
- Keep: line checksum (`*HH`), command ids with `ACK`/`DONE`/`ERR`, `SEG`/`W`/`SEGEND`, `CREDIT`, `HB` heartbeat, `TEL` telemetry, `EVT`, `PAUSE`/`RESUME`/`STOP`, `HOME`, `MOVEJ`, `JOG`.
- Transport: USB serial at 500 000 baud (exact on the Mega's 16 MHz clock). Fixed device name `/dev/pagemcu` through a udev rule. Opening the port resets the Mega; the host treats any `HELLO` it didn't ask for as a reboot and re-syncs.

Write the protocol as a short `PROTOCOL.md` before coding either side, with every line format and an example exchange. Both sides are tested against it.

---

## 5. Jetson platform

- reComputer J1010 (Jetson Nano 4 GB) on **Ubuntu 18.04 / JetPack 4.6.x**. Check with `cat /etc/nv_tegra_release` and `lsb_release -a`.
- **Python 3.6** is the system Python, and JetPack's OpenCV is built for it. Plan: all host code runs on Python 3.6.
  - Allowed: f-strings, type hints in comments or simple annotations, `threading`, `queue`, `sqlite3`.
  - Not available on 3.6: `dataclasses` (use plain classes or the `dataclasses` backport from pip), `asyncio.run`, walrus operator, `from __future__ import annotations`.
  - numpy: the newest that supports 3.6 is 1.19.5; pin it. pyserial 3.5.
- Development happens on the laptop with the simulator; the same tests run on the Jetson before anything touches hardware.
- Setup tasks: user in `dialout`, udev rule for the Mega (VID/PID from `lsusb`), max performance mode (`sudo nvpmodel -m 0`, `sudo jetson_clocks`), SSH on, the Mega and the webcam on different USB ports.

---

## 6. Host software plan (Jetson)

### 6.1 Repo layout

```
Project/
  SYSTEM_PLAN.md          this file
  PROTOCOL.md             line formats (written before code)
  Testing/                the stepNN Arduino sketches
  firmware/               the real Mega firmware (from step 12 on)
  host/
    pageturner/
      config.py           machine + book constants, loaded from a file
      protocol.py         encode/decode lines, checksums
      link.py             serial port, reader/writer threads, credits, heartbeat
      kinematics.py       FK, IK, limits, step conversion
      trajectory.py       time parameterisation, 20 ms resampling, packing
      pagemodel.py        page curve P(phi), turn key points
      planner.py          builds the turn's segments from book state
      sequencer.py        runs a turn: plan, stream, react to STOPPED/faults
      bookstate.py        the book description the planner consumes
      capture.py          still capture hook (priority 4)
      vision/             reserved for priority 3
    sim/fake_mega.py      speaks PROTOCOL.md over a pty
    tests/
    tools/                plot a plan, stream a test pattern, bench scripts
```

### 6.2 Priority 1: mapping the path

The planner is pure Python + numpy with no hardware dependency.

1. **Kinematics** (spec 5.1 to 5.4 with the new K values). FK, IK, soft-limit check, conversion to absolute microstep counts. The counts are rounded first and differences taken after, so rounding never accumulates.
2. **Moves in joint space.** A move from pose A to pose B, linear in (theta, r), so free moves arc around the pivot instead of cutting across the book.
3. **Cartesian moves.** Straight lines in (y, z) through IK, for the descent.
4. **Time parameterisation** (spec 5.8). Sample the path, limit speed by each joint's max speed and a tip speed cap, limit acceleration per joint, forward and backward passes, resample at 20 ms, verify by finite differences, derate and retry on violation.
5. **Packing.** Per waypoint: dn_J1, dn_SL (each within plus or minus 400) and a tag.
6. **Page model and turn path** (spec 5.5 to 5.7). Key points TOUCH, ABOVE, PARK, release and exit from the book state, then the segments APPROACH, DESCEND (guarded), PEEL, SWEEP, RELEASE, EXIT, RETRACT.
7. **Book state** (`bookstate.py`). Width, thickness, height, fraction read, and the measured stack top when known. Filled by hand from a config file now. Later the camera writes the same object (priority 3).

Every planner output can be plotted (path in the y-z plane, joint angles and speeds against time) and compared with `page-turner-arm.html`.

### 6.3 Priority 2: sending moves in real time

- **link.py**: one reader thread (parse, checksum, route replies and events to queues), one writer thread (commands with ids, ack timeouts, retries), a heartbeat every 250 ms, and a streaming writer that sends `W` lines only against credits.
- Keep the Mega's buffer more than half full during a run, and log the lowest fill seen (`stream_min_fill`). Call `gc.freeze()` before a run and run the stream thread above the UI.
- **sequencer.py**: plan the turn, send `SEG` headers, stream waypoints, wait for `SEGDONE`. On `STOPPED CONTACT`, re-plan PEEL to RETRACT from the stop pose and stream them within the hold window. On faults: stop, record, recover.
- **Simulator** (`fake_mega.py`): ring buffer, credits, checksum checks, feed override, underrun, guard stops at a configurable depth, fault injection (bad checksum, dropped line, reboot, limit hit, stalled host). All host tests run against it.
- Each turn produces a result record (spec 7.5, minus pressure fields) stored in SQLite.

### 6.4 Priorities 3 and 4: what to leave room for

- **Camera thread** (`capture.py`, later `vision/`): opens the Logitech through OpenCV and V4L2 (MJPEG for USB 2 bandwidth) and owns it. Motion code never waits on it.
- **Vision output** is a book-state update: book edges and page edge positions in machine coordinates (needs a one-time camera-to-machine calibration with a printed target), stack height estimate, page number. The planner consumes it the same way it consumes manual entry.
- **Turn check**: comparing a frame before and after a turn can confirm "the page moved" and "one page, not two", which the contact switch can't. This is the cheapest path to S3 without a pressure sensor.
- **Scans**: after the turn's "page settled" point, take a full-resolution still, save `scans/<book>/<turn>_<page>.jpg` plus a JSON sidecar (turn id, time, page number if read). Cropping, de-warping and OCR come later.
- Keep camera work off the motion process if timing suffers (spec 8.2): if the stream fill drops under a quarter, move vision into its own process.

### 6.5 Host software in increments

Each step is testable now, with bare motors on the bench and no arm.

| Step | Builds | Done when |
|---|---|---|
| J0 | Jetson setup (section 5) | Python 3.6, numpy 1.19.5, pyserial import; `/dev/pagemcu` exists; your user opens it without sudo |
| J1 | Script that drives the existing `step07_serial` sketch (`T 30`, wait for `ok`) | Motors move from the Jetson; replies parsed; reconnect after unplug works |
| J2 | `PROTOCOL.md`, `protocol.py`, `fake_mega.py` (commands only) | Encode/decode round-trips; bad checksums rejected; tests pass on laptop and Jetson |
| J3 | `kinematics.py` + `trajectory.py`: joint-space move to waypoints | FK(IK(p)) = p within 1 um; no waypoint over its limits; deltas sum exactly to the end counts; plots look right |
| J4 | `link.py` streaming against the simulator | A 5 s stream with no underrun; an injected stall shows the hold and recovery |
| J5 | Real streaming to firmware step 15 | Same 5 s stream on the bench motors; end counts exact; unplug mid-run recovers within 1 s |
| J6 | `pagemodel.py` + `planner.py`: the full turn from a book state | Turn plan matches the HTML visualizer's phase times within about 3%; plans in under 150 ms on the Jetson |
| J7 | `sequencer.py` with the guarded descent (firmware step 16) | Dry-run turn on bench motors; pressing the grabber switch by hand mid-descent triggers the re-plan and the turn completes |
| J8 | `capture.py`: still after each turn, scans folder, result record | Images saved with sidecars; no effect on stream fill |
| J9 | Full machine turns (when the arm is built) | Spec 1.1 targets, starting with 20 turns on one book |
| J10+ | Vision: calibration, edge detection, page number, turn check | Defined when 1 and 2 work |

---

## 7. How the two tracks meet

| Firmware step | Host step it unlocks |
|---|---|
| step07_serial (exists) | J1 |
| 7b microstepping + HELLO/GET | J2 reads machine constants from the Mega |
| 15 streaming with credits | J5 |
| 16 guarded segments | J7 |
| 8 to 11 limit switches + homing | Anything that moves the real arm |

J2 to J4 and J6 need no hardware at all, so they can run in parallel with waiting for parts.

---

## 8. Testing strategy

- **Unit tests** (laptop and Jetson): kinematics, limit checks, time parameterisation limits, exact packing sums, protocol encode/decode.
- **Golden plans**: save a few turn plans as CSV once they look right; future planner changes must reproduce them or explain the difference.
- **Simulator tests**: every link and sequencer behaviour, including injected faults, before any hardware run.
- **Bench (hardware-in-the-loop) tests**: scripted runs over the real link with bare motors. Each logs the end counts, the lowest buffer fill and every event. Tape marks on shafts as the physical check.
- **Machine tests**: after the arm is built, the spec's validation campaign (section 1.1 targets).

---

## 9. Risks

- **No grip confirmation.** The contact switch only proves touch. A failed grab or a double page goes unnoticed until the camera check (6.4) or a sensor exists.
- **Python 3.6 lock-in.** Newer libraries (especially CV) may need a newer Python. Keeping vision separate from motion lets it move to another interpreter or process later.
- **Mega timing.** The ISR, serial at 500 kbaud and switch polling must fit together. Measure the ISR time at step 12 (target under 20 us). Spec 11.3's ESP32 fallback still applies.
- **Back-driving.** The arm falls when the motors are off (spec 3.2). Homing and fault handling must keep the drivers enabled unless it is safe.
- **Spec drift.** Two documents describing one machine will diverge. Fold this into SPEC v0.5 soon.

---

## 10. Decisions still needed

1. **Homing direction and rest pose.** Earlier: slide homes to fully extended, J1 to 0 deg (horizontal right), rest on the left. The spec's park is just past the right page's fore edge. Which one is the turn's start and end pose?
2. **Grabber.** Is it still a suction cup with pump and valve? Where does the contact switch sit, and how far does it travel before the grabber is fully pressed (that sets the guard's overtravel)?
3. **Outputs.** Which of pump, valve, hold-down servo and separator servo exist now? (Their tags stay in the protocol either way.)
4. **Pins.** The MS1-3 pins (proposed 40 to 45), the four limit switches (22 to 25) and the grabber switch.
5. **Sensors.** Whether a pressure sensor or encoders will be added. Without encoders, jam detection relies on the limit switches only.
6. **Where the firmware lives.** Keep using Arduino IDE sketches, or move to PlatformIO (spec 4.1) when the real firmware starts at step 12.
7. **SPEC v0.5.** Who updates it and when.
