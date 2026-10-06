# Polar arm: build plan

Goal: Jetson sends toolpath points, the Arduino Mega moves two steppers (theta + r) so the tool follows the path inside the book sweep.

How we work:
- One new sketch folder per step, next to this file, named `stepNN_name/`. Each copies the previous step and adds ONE thing.
- A step is finished only when its "Done when" is true on the real hardware. Tick the box, then move on.
- Write calibration numbers in the table at the bottom as you measure them. Later steps use them.
- `sketch_oct1a/` already holds a complete firmware written earlier. It has never run on hardware. We rebuild it piece by piece and borrow from it (steps 12-16), so every piece gets tested alone.

## Step 0: bench checklist (before any code)

- [ ] 12 V supply to each DRV8825 VMOT/GND, with a 100 uF (or more) capacitor across VMOT/GND close to the driver.
- [ ] Mega GND connected to the driver logic GND (same ground).
- [ ] M0, M1, M2 all tied HIGH (5 V) for 1/32 microstepping.
- [ ] RESET and SLEEP tied together (or both HIGH), otherwise the driver never wakes up.
- [ ] Motor coil pairs found with a multimeter (two wires of one coil read a few ohms, wires from different coils read open). One coil on A1/A2, the other on B1/B2.
- [ ] Current limit set before the first run: on the usual 0.1 ohm modules the limit is 2 x Vref, so start near 1 A (Vref about 0.5 V), below the 1.5 A motor rating. Heatsink on the driver.
- [ ] Never plug or unplug a motor while the 12 V is on.

## The steps

### Phase A: one motor at a time

- [ ] **Step 1: move N steps.** `step01_move_steps/` (this file exists).
  Blocking `moveSteps(steps, delay)` for the theta motor on pins 2/3. Test: after reset it nudges, turns one revolution forward and one back; the tape mark on the shaft ends where it started. Done when one turn is exactly one turn and the direction is what you expect (else swap one coil's wires or flip the DIR level).
- [ ] **Step 2: second motor, reusable function.** `step02_two_motors/` (this file exists).
  `moveSteps(axis, steps, delay)` works for either motor (axis 0 = theta on pins 2/3, axis 1 = r on pins 4/5), with a direction-invert flag per axis. Test: theta does a nudge, one turn forward and one back, then r does the same, one motor at a time. Done when both motors do exactly one revolution on command. Careful: no limit switches yet, so start with the carriage away from both ends, and note one motor turn is 60 degrees of arm.
- [ ] **Step 3: real units.** `step03_units/` (this file exists).
  `moveDegrees()` and `moveMM()` using the 6:1 gear and the lead screw. All tuning numbers are in one `TUNE` block: design numbers (teeth, screw lead), calibration factors, optional typed-in measured steps per degree / per mm, per-axis speeds and the test distances. The sketch runs the test move, waits so you can measure, and the header explains the factor formula (new factor = old x commanded / measured). Measure 90 degrees of the arm with a protractor and about 30 mm of carriage travel with a ruler or calipers. Confirm the screw's lead (8 mm or 2 mm?). Done when both are within about 0.5 degree / 0.2 mm; record the calibrated steps per degree and per mm.
- [ ] **Step 4: speed limits.** Repeat a fixed move at shorter and shorter step delays until each axis stalls (loses steps or just buzzes). Done when you have a safe maximum for each axis (about 70% of the stall speed) at 12 V.
- [ ] **Step 5: acceleration ramps (one axis).** Trapezoid speed profile: ramp up, cruise, ramp down. Test at a speed that stalled without ramps. Done when it runs faster than step 4's limit without stalling.
- [ ] **Step 6: position tracking and absolute moves.** Keep the position in steps, add `moveTo(deg)` / `moveTo(mm)`. Test: go out and back 20 times; the tape mark and the carriage must return to the same spot. Done when there is no visible drift.

### Phase B: talk to it

- [ ] **Step 7: serial commands.** Type `T 90`, `R 20` in the Serial Monitor; the Mega moves and answers `ok`, bad input gets `err ...`. Done when every command works and garbage never moves anything.

### Phase C: limit switches and homing

- [ ] **Step 8: read the switches only (no motion).** Print the state of all four switches. Test: press each by hand, wiggle the wires, run a motor next to them. Done when each switch reads correctly and there are no false triggers.
- [ ] **Step 9: move until a switch is hit.** One axis at a time, slow, stop on the switch. Test: touch the same switch 10 times. Done when the stop position repeats to within a few steps.
- [ ] **Step 10: homing sequence.** r first (out to its switch), then theta (to 0 degrees), back-off, slow touch, pull-off, then the rest position on the left. Add soft limits, `HOME` and `PARK`. Done when `HOME` from any start position ends in the same rest position every time.
- [ ] **Step 11: hard-limit alarm.** A switch hit during a normal move stops everything and refuses further moves until `HOME`. Test by pressing a switch by hand mid-move. Done when it stops at once and recovers after `HOME`.

### Phase D: both axes together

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
| Steps per motor revolution (200 x 32) | 6400 | 1 |
| Steps per degree of arm | | 3 |
| Steps per mm of carriage | | 3 |
| Lead screw lead (mm per revolution) | | 3 |
| Theta max safe speed (steps/s or deg/s) | | 4 |
| r max safe speed (steps/s or mm/s) | | 4 |
| Theta acceleration | | 5 |
| r acceleration | | 5 |
| Soft limits: theta min / max (deg) | | 18 |
| Soft limits: r min / max (mm) | | 18 |
| Rest position (theta, r) | | 18 |
