# Images

Every picture used by the README, the build report and the course report is in this folder.

## Photos still to add

These two would still be useful. Drop one in with the file name below (JPEG, about 1600 px on the long side), then add it where the last column says.

| File name | What to shoot | Where it would go |
|---|---|---|
| `electronics-bay.jpg` | Under the platform: Jetson, Mega with the shield, the fan, cable routing | Section 5 of `docs/BUILD_REPORT.md` |
| `scan-sample.jpg` | A page from a session PDF, showing the page label and footer | Section 8.2 of `docs/BUILD_REPORT.md` |

After changing `docs/BUILD_REPORT.md`, rebuild the PDF:

```bash
cd report/build-report && python3 md2tex.py && latexmk -pdf BuildReport.tex && latexmk -c
```

## What is here now

| File | What it is |
|---|---|
| `hero.jpg` | The machine partway through a turn (a frame from `docs/videos/session-front.mp4`) |
| `page-turn.gif` | One turn, sped up 2.5 times, from the same video |
| `turn-sequence.jpg` | Four frames of one turn: touch, lift, sweep, release |
| `machine-front.jpg`, `machine-top.jpg` | The finished machine from the front, and the arm from above |
| `grabber-closeup.jpg`, `grabber-front.jpg` | The final grabber on the machine |
| `camera-mast.jpg` | The camera on its mast |
| `keypad-panel.jpg`, `panel-switch-test.jpg`, `panel-camera-view.jpg` | The number pad and HDMI panel: the menu, the switch test and the Camera view |
| `render-assembly.jpg`, `render-arm.jpg`, `render-grabber.jpg` | Fusion 360 renders (full-size PNGs in `archive/photos-full-res`) |
| `machine-build.jpg` | The machine during the build |
| `machine-early-with-book.jpg` | An earlier build with a book in the cradle |
| `grabber-roller.jpg`, `grabber-bulge.jpg` | The grabber, and a page bulged up under the cup |
| `pcb-assembled.jpg`, `pcb-installed.jpg` | The milled shield, and the shield on the Mega beside the Jetson |
| `pcb-3d.png`, `pcb-layout.png` | KiCad 3D render and copper layout |
| `switch-filter.png`, `system-architecture.png` | Diagrams (LaTeX sources in `report/figures-src`) |
| `cad-*.png` | Views from the Fusion 360 drawings in `hardware/cad` |
| `ui-arm.jpg`, `ui-turn.jpg`, `ui-console.jpg` | Screenshots of the interface |
