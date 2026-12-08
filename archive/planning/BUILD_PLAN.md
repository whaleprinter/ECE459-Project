# Polar arm: build plan

> **History.** This is the record of the breadboard build. The sketches it names are now in `archive/breadboard/` and use the breadboard pins. The firmware in use is `firmware/j_mega`, on the Mega Shield: see `docs/ARCHITECTURE.md`.

Goal: Jetson sends toolpath points, the Arduino Mega moves two steppers (theta + r) so the tool follows the path inside the book sweep.

How we work:
- One new sketch folder per step, next to this file, named `stepNN_name/`. Each copies the previous step and adds ONE thing.
- A step is finished only when its "Done when" is true on the real hardware. Tick the box, then move on.
- Write calibration numbers in the table at the bottom as you measure them. Later steps use them.
- `sketch_oct1a/` already holds a complete firmware written earlier. It has never run on hardware and still assumes a DRV8825 at 1/32 (`MICROSTEPS 32`); change that to 16 when we borrow from it. We rebuild it piece by piece and borrow from it (steps 12-16), so every piece gets tested alone.
- Drivers: A4988 at 1/16 microstepping (3200 steps per motor turn). Steps 1-7 use this.

## Step 0: bench checklist (before any code)

- [ ] 12 V supply to each A4988 VMOT/GND, with a 100 uF (or more) capacitor across VMOT/GND close to the driver.
- [ ] Mega GND connected to the driver logic GND (same ground).
- [ ] MS1, MS2, MS3 all tied HIGH (5 V) for 1/16 microstepping.
- [ ] RESET and SLEEP tied together, otherwise the driver never wakes up.
- [ ] Motor coil pairs found with a multimeter (two wires of one coil read a few ohms, wires from different coils read open). One coil on 1A/1B, the other on 2A/2B.
- [ ] Current limit set before the first run: on an A4988 the limit is Vref / (8 x Rs), where Rs is the sense resistor printed on the board (R050 = 0.05, R068 = 0.068, R100 = 0.1 ohm). For about 1 A that is Vref 0.4 V, 0.54 V or 0.8 V. Start near 1 A, below the 1.5 A motor rating; an A4988 needs a heatsink above about 1 A.
- [ ] Never plug or unplug a motor while the 12 V is on.

## The steps

### Phase A: one motor at a time

- [ ] **Step 1: move N steps.** `step01_move_steps/` (this file exists).
  Blocking `moveSteps(steps, delay)` for the theta motor on pins 2/3. Test: after reset it nudges, turns one revolution forward and one back; the tape mark on the shaft ends where it started. Done when one turn is exactly one turn and the direction is what you expect (else swap one coil's wires or flip the DIR level).
- [ ] **Step 2: second motor, reusable function.** `step02_two_motors/` (this file exists).
  `moveSteps(axis, steps, delay)` works for either motor (axis 0 = theta on pins 2/3, axis 1 = r on pins 4/5), with a direction-invert flag per axis. Test: theta does a nudge, one turn forward and one back, then r does the same, one motor at a time. Done when both motors do exactly one revolution on command. Careful: no limit switches yet, so start with the carriage away from both ends, and note one motor turn is 48.75 degrees of arm.
- [ ] **Step 3: real units.** `step03_units/` (this file exists).
  `moveDegrees()` and `moveMM()` using the 96:13 gear and the lead screw. All tuning numbers are in one `TUNE` block: design numbers (teeth, screw lead), calibration factors, optional typed-in measured steps per degree / per mm, per-axis speeds and the test distances. The sketch runs the test move, waits so you can measure, and the header explains the factor formula (new factor = old x commanded / measured). Measure 90 degrees of the arm with a protractor and about 30 mm of carriage travel with a ruler or calipers. Confirm the screw's lead (8 mm or 2 mm?). Done when both are within about 0.5 degree / 0.2 mm; record the calibrated steps per degree and per mm.
- [ ] **Step 4: speed limits.** `step04_speed/` (this file exists, replaces `max_safe_speed_testing_code`).
  Speeds are now in deg/s and mm/s, and every step is timed from `micros()` so the real speed matches the setting. The stall test repeats out-and-back moves with no ramps at `TEST_THETA_DEG_S` / `TEST_R_MM_S` and prints the speed it really ran at. Raise the test speed until it buzzes or the tape mark moves. Done when you have a safe maximum for each axis (about 70% of the stall speed) at 12 V, entered as `THETA_SPEED_DEG_S` / `R_SPEED_MM_S`.
- [ ] **Step 5: acceleration ramps (one axis).** `step05_ramps/` (this file exists, replaces the ramp in `real_units_speed`).
  Constant-acceleration trapezoid from a slow start speed (`THETA_ACCEL_DEG_S2`, `THETA_START_DEG_S`, same for r). The test runs ramped out-and-back moves and prints each move's time next to what the ramp math predicts. Test at a speed that stalled without ramps. Done when it runs faster than step 4's limit without stalling.
- [ ] **Step 6: position tracking and absolute moves.** `step06_positions/` (this file exists, replaces the loop in `real_units_speed`).
  Keeps the position in steps and adds `moveToDegrees()` / `moveToMM()`. The test goes between two positions on each axis 20 times and prints the position after each cycle. Done when the tape marks on the arm and carriage return to the same spot with no visible drift. (Axes still move one at a time; together is step 13.)

### Phase B: talk to it

- [ ] **Step 7: serial commands.** `step07_serial/` (this file exists, replaces `serial_input_movement`).
  Type `T 45`, `R 12.5` or `P` (position) in the Serial Monitor (line ending "Newline"); lowercase and `T45` also work. The Mega moves with the step 5 ramps and answers `ok` when finished; bad input gets `err ...` and nothing moves. Temporary limits (`TEMP_*`) count from the power-up position until homing exists. Done when every command works and garbage never moves anything.

### Phase C: limit switches and homing

- [ ] **Step 8: read the switches only (no motion).** `step08_switches/` (this file exists).
  Four NC switch slots (`theta_min`, `theta_max`, `r_min`, `r_max`); fitted so far: `theta_min` on pin 8 and `theta_max` on pin 9, r none (-1) with pull-ups and a 1 ms filter. Prints every press and release, `S` prints all states plus a "blip" count of too-short readings (bounce or noise). Moves don't react yet. Test: press each by hand, wiggle the wires, run moves with nothing touching the switches. Done when each switch reads correctly and there are no false triggers.
- [ ] **Step 9: move until a switch is hit.** `step09_stop_on_switch/` (this file exists).
  Every move stops on the switch it is heading for, and stops with "err wrong switch" if the switch behind it gets pressed (swapped pins or wrong DIR_INVERT). `TOUCH R+ 10` seeks a switch slowly 10 times and prints the spread. Test by hand first (press each switch mid-move), then TOUCH each switch 10 times. Done when every switch stops the right direction and the stop position repeats to within a few steps.
- [ ] **Step 10: homing sequence.** r first (out to its switch), then theta (to 0 degrees), back-off, slow touch, pull-off, then the rest position on the left. Add soft limits, `HOME` and `PARK`. Done when `HOME` from any start position ends in the same rest position every time.
- [ ] **Step 11: hard-limit alarm.** A switch hit during a normal move stops everything and refuses further moves until `HOME`. Test by pressing a switch by hand mid-move. Done when it stops at once and recovers after `HOME`.

### Phase D: both axes together

> **2026-10-27: steps 12 to 15 and 17 are being done in the Jetson track instead.** See `JETSON_TRACK.md`, the sketches in `jetson_track/` (flash `j_mega`) and the host in `../host/arm_host/`. Steps 8 to 11 wait for the limit switches.

- [ ] **Step 12: timer-driven stepping (one axis).** Steps come from a timer interrupt, so `loop()` stays free. Test: print or blink while it moves. Done when the step count is exact and the loop keeps running during the move. (Borrow the ISR from `sketch_oct1a`.)
- [ ] **Step 13: two axes together.** Coordinated straight line in (theta, r): both axes start and finish together. Test: rotate and extend at once, mark where it lands, repeat. Done when the end point repeats and the motion is smooth.
- [ ] **Step 14: move queue with flow control.** Points go into a queue, the Mega answers `ok` per point and holds the reply when the queue is full. Test: paste 50 points quickly. Done when none are lost and the final position is exact.
- [ ] **Step 15: smooth motion across points.** Speed planning over the queue (no stop at every point, slow corners, ramp down at the end). Test: a circle and a square of short segments. Done when it runs without jerks or stalls.
- [ ] **Step 16: tool-tip feed and X/Y input.** Feed in mm/s at the tool tip, plus Cartesian `G X.. Y..` points. Test: a pen draws a square and a circle on paper. Done when the drawing matches the commanded size within about 0.5 mm.

### Phase E: Jetson and the book

- [ ] **Step 17: Jetson link.** USB connection, wait for `ready`, send commands by hand, then stream points. Done when the Jetson streams a short path and the drawing comes out right. (Jetson-side code is not covered yet; you asked me to leave it out earlier.)
- [ ] **Step 18: the book.** Measure the real workspace (cover angles, reachable radius), set the soft limits and the rest position, sweep between the covers. Done when a full path over the book runs start to finish after a `HOME`.

## Calibration numbers (fill in as you measure)

| What | Value | Measured in step |
|---|---|---|
| Steps per motor revolution (200 x 16, A4988) | 3200 | 1 |
| Steps per degree of arm | 65.10 (theta at 1/16, factor 0.9917: T 90 moved 90.5 to 91 deg on 2026-10-27) | 3 |
| Steps per mm of carriage | 200 (r at 1/8; R 20 moved 20.0 mm on 2026-10-27, factor 1.0) | 3 |
| Lead screw lead (mm per revolution) | 8 mm (confirmed by the R 20 test) | 3 |
| Theta max safe speed (steps/s or deg/s) | | 4 |
| r max safe speed (steps/s or mm/s) | | 4 |
| Theta acceleration | | 5 |
| r acceleration | | 5 |
| Soft limits: theta min / max (deg) | | 18 |
| Soft limits: r min / max (mm) | | 18 |
| Rest position (theta, r) | | 18 |
