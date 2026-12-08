# Breadboard-era sketches (archive)

Kept for reference. None of these run on the Mega Shield: they use the breadboard pins (θ DIR D2, STEP D3; r DIR D4, STEP D5; θ switches D8 and D9) and do not drive the drivers' ENABLE or microstep pins, which the shield wires to the Mega. D4 is the pump relay on the shield, so do not flash these with the shield fitted.

| Folder | What it was |
|---|---|
| `step01_move_steps` to `step09_stop_on_switch` | The build plan's steps, one sketch each (`archive/planning/BUILD_PLAN.md`) |
| `jetson_track/j1_timer` to `j4_smooth` | The steps that led to `j_mega` (`archive/planning/JETSON_TRACK.md`) |
| `step07_host` | The first Jetson host, for `step07_serial` |
| the rest | Early motor experiments |

The firmware in use is `firmware/j_mega`.
