# Step J1 status (Jetson drives step07_serial)

Last session: 2026-10-25. On hold; Jetson and Mega disconnected.

## Setup that is done
- Jetson: reComputer J1010 (Nano), JetPack R32.7.6, Ubuntu 18.04.6, Python 3.6.9, hostname `ubuntujetson`.
- Reached from the Mac over the USB-C cable: `ssh lalitha@192.168.55.1` (key login set up). The Mac is 192.168.55.100.
- `lalitha` is in `dialout`; the Mega shows up as `/dev/ttyACM0` (USB 2341:0042).
- This folder is copied to `~/arm/step07_host` on the Jetson. Re-copy after edits:
  `scp -r host/step07_host lalitha@192.168.55.1:~/arm/`
- Start the page: `ssh lalitha@192.168.55.1 'cd ~/arm/step07_host && (setsid nohup python3 step07_host.py ui > ~/arm/ui.log 2>&1 < /dev/null &)'`,
  then open http://192.168.55.1:8000 on the Mac. Stop it with `pkill -f "[s]tep07_host.py ui"`.

## Tested on the real Mega
- `T 5`, `R 2`, `T 0 R 0`, `P` all answered correctly; `X 5`, `T abc`, `T 500`, `R -1` were refused and nothing moved.
- Not tested yet: a full toolpath on real motors.

## To iron out
1. **Flash the current sketch.** r is now 1/8 microstepping (`R_MICROSTEPS 8`, 200 steps/mm; `R 20` measured exactly 20 mm, so `R_CAL_FACTOR` stays 1.0) and the r limit is 0-190 mm (`TEMP_R_MAX_MM 190.0f`, mirrored as `R_MAX_MM` here and deployed to the Jetson 2026-10-27). The Mega has not been reflashed with the 190 limit yet. After flashing, check the startup line says `r 1/8 (200.00 steps/mm)` and `R 2` reads 400 steps. (The `--fake` Mega still prints the old `r 1/2` startup line; cosmetic.)
1a. **Point-by-point motion is jerky, slow, and theta slips** (seen on real motors). Every point is its own ramped move that stops before the next; the X/Y split (≤1 mm pieces) and freehand (1.5 mm) make many tiny moves that never leave the start speed. Theta slips during the repeated accel/decel of the arm (accel 120 deg/s² untuned for the arm's load; check the theta current limit too). The first long move back to the start is smooth. Options: fewer/longer segments and lower `THETA_ACCEL_DEG_S2` now; a "keep moving" flag in step 7 next; the queue/planner (steps 14-15) or 20 ms waypoint streaming as the real fix.
2. **Host speeds/limits are copied by hand** from the sketch (`THETA_*`, `R_*` in the TUNE block of `step07_host.py`). Keep them in sync, or later read them from the Mega (system plan: `HELLO`/`GET`).
3. **R0_MM = 60 is a placeholder** (pivot to tool at r = 0). Measure it; the real-shape view and the X/Y shapes depend on it.
4. **Calibration is still unmeasured** (step 3 table in BUILD_PLAN.md): steps/deg, steps/mm, screw lead.
5. **Power-up pose.** Connecting resets the Mega and the position restarts at (0, 0), so the arm must sit at the power-up pose every connect, until homing (step 10).
6. **Stop is soft.** Step 7 can't abort a move; Stop takes effect after the current point. Keep a hand on the power until limit switches/alarm (steps 9-11).
7. **Every point stops and restarts its ramp** (step 7 behaviour), so dense paths are slow and jerky until the queue/planner steps (14-15).
8. **Nothing in host/ is committed yet.**
9. Minor: the UI log on the Jetson (`~/arm/ui.log`) is buffered; run with `python3 -u` to see lines live.
