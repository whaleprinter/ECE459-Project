# Images

Every picture used by the README, the build report and the course report is in this folder.

## Photos still to add

Drop a photo here with the exact file name below, then make the change in the last column. Use JPEG, about 1600 px on the long side (keep full-resolution originals in `archive/photos-full-res`).

| File name | What to shoot | Then |
|---|---|---|
| `hero.jpg` | The finished machine with a book loaded, three-quarter view from the front, clean background, wiring tidied | In `README.md`, replace `docs/images/machine-build.jpg` under the title with `docs/images/hero.jpg` and delete the `PHOTO` comment |
| `page-turn.gif` | One full page turn (a short clip turned into a GIF, under 10 MB), or a sequence of 4 stills `turn-1.jpg` to `turn-4.jpg`: touch, bulge, sweep, release | Add `![A page turn](docs/images/page-turn.gif)` under "How it works" in `README.md` |
| `machine-top.jpg` | Straight down from above, showing the arm's sweep over the open book | Optional: add to section 4 of `docs/BUILD_REPORT.md` |
| `grabber-closeup.jpg` | The final grabber up close from the side: roller, swing arm, spring, touch switch, cup | Optional: section 4.5 of `docs/BUILD_REPORT.md` |
| `electronics-bay.jpg` | Under the platform: Jetson, Mega with the shield, the fan, cable routing | Optional: section 5 of `docs/BUILD_REPORT.md` |
| `keypad-panel.jpg` | The HDMI panel and the labelled number pad | Optional: section 7.3 of `docs/BUILD_REPORT.md` |
| `ui-camera.jpg` | Screenshot of the Camera view with a book loaded and the overlay on | Optional: section 8 of `docs/BUILD_REPORT.md` |
| `scan-sample.jpg` | A page from a session PDF, showing the page label and footer | Optional: section 8.2 of `docs/BUILD_REPORT.md` |

For the demo video, put the link in `README.md` where the `VIDEO` comment is.

After changing `docs/BUILD_REPORT.md`, rebuild the PDF:

```bash
cd report/build-report && python3 md2tex.py && latexmk -pdf BuildReport.tex && latexmk -c
```

## What is here now

| File | What it is |
|---|---|
| `machine-build.jpg` | The machine during the build |
| `machine-early-with-book.jpg` | An earlier build with a book in the cradle |
| `grabber-roller.jpg`, `grabber-bulge.jpg` | The grabber, and a page bulged up under the cup |
| `pcb-assembled.jpg`, `pcb-installed.jpg` | The milled shield, and the shield on the Mega beside the Jetson |
| `pcb-3d.png`, `pcb-layout.png` | KiCad 3D render and copper layout |
| `switch-filter.png`, `system-architecture.png` | Diagrams (LaTeX sources in `report/figures-src`) |
| `cad-*.png` | Views from the Fusion 360 drawings in `hardware/cad` |
| `ui-arm.jpg`, `ui-turn.jpg`, `ui-console.jpg` | Screenshots of the interface |
