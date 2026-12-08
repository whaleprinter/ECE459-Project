# Automated Book Page Turner

A machine that turns the pages of a hardcover book one page at a time and scans each spread into a PDF. It was built for ECE 459 at Duke University (Fall 2026) by **Roshan Sundaram, Lalitha Pingali and Amrita Ganeriwalla**.

![The page turner partway through a turn](docs/images/hero.jpg)

**Videos:** [a session turning pages on its own](docs/videos/session-front.mp4) · [a longer session with the camera](docs/videos/session-with-camera.mp4) · [all videos](docs/videos)

## How it works

A polar arm pivots about an axis parallel to the book's spine, and a lead-screw slide moves a page grabber along it. For each turn the arm lowers onto the right-hand page until a switch on the grabber trips. A sprung roller then pushes the top page into a hump, and a small suction cup picks up only that hump. The arm sweeps the page over the spine and lets go of it. A suction cup on a flat page lifts 15 to 20 sheets at once; bulging the page first makes it lift exactly one.

An overhead camera reads the printed page numbers to check that exactly one sheet turned, and appends each spread to a PDF.

<p align="center">
  <img src="docs/images/page-turn.gif" width="70%" alt="One page turn, sped up 2.5 times">
</p>

<p>
  <img src="docs/images/grabber-closeup.jpg" width="49%" alt="The grabber: sprung roller, touch switch and suction cup">
  <img src="docs/images/grabber-bulge.jpg" width="49%" alt="The page bulged up under the suction cup">
</p>

**Results:** the grabber picked up exactly one page almost every time, and a full turn takes about 20 s. The turn time is set by software speed limits.

## The parts of the project

| Part | What it is | Where |
|---|---|---|
| **Mechanism** | goBILDA pivot with a 13:96 gear drive, acrylic arm with an MGN12H rail and 8 mm lead screw, 3D-printed grabber (roller, touch switch, suction cup), V-shaped acrylic book cradle. Designed in Fusion 360 | [`hardware/cad`](hardware/cad) |
| **Mega Shield PCB** | A custom two-layer Arduino Mega shield: two socketed A4988 stepper drivers, RC-filtered limit-switch inputs, a transistor-driven pump relay. Designed in KiCad, milled in-house | [`hardware/pcb`](hardware/pcb) |
| **Firmware** | Arduino Mega: a 25 kHz timer step generator, a 31-move queue with look-ahead speed planning, homing, limit and wrong-switch alarms, the touch search and the pump | [`firmware`](firmware) |
| **Host app** | Python on a Jetson Nano (reComputer J1010): the nine-stage page-turn sequencer, a supervisor with a latched emergency stop, a web interface, and a USB keypad and HDMI panel for running it without a laptop | [`host/arm_host`](host/arm_host) |
| **Book camera** | OpenCV and Tesseract on a 16 MP camera: finds the book and its pages, reads page numbers as small as 7 px, detects missed and extra turns, writes the scan PDF | [`vision`](vision) |
| **Parts list** | Every part, its source and its cost ($342.42 spent) | [`hardware/parts`](hardware/parts/PARTS_LIST.md) |

<p>
  <img src="docs/images/render-assembly.jpg" width="49%" alt="Fusion 360 render of the whole machine">
  <img src="docs/images/render-grabber.jpg" width="49%" alt="Fusion 360 render of the grabber">
</p>
<p>
  <img src="docs/images/pcb-3d.png" width="49%" alt="The Mega Shield in KiCad">
  <img src="docs/images/keypad-panel.jpg" width="49%" alt="The keypad and HDMI panel used to run the machine">
</p>

## Documentation

- **[Build report](docs/BUILD_REPORT.md)** ([PDF](report/build-report/BuildReport.pdf)): everything needed to build one: the mechanism, the circuits and their maths, the firmware, the software, step-by-step bring-up, test results, every problem we hit and how we solved it, and what we would improve (TMC drivers without limit switches, a NEMA 23 for θ).
- **[Course report](report/course/FinalProject.pdf)**: the five-page technical report submitted for ECE 459.
- **[Operating guide](docs/GUIDE.md)**: installing, starting, calibrating and running the machine.
- **[Architecture](docs/ARCHITECTURE.md)**: what runs on which device, the pin map and how a command travels.

## Repository layout

```
firmware/          Arduino Mega firmware (j_mega) and a test sketch for the bare shield
host/arm_host/     The Jetson app: web pages, supervisor, page turn, keypad, tests
vision/            The book camera: page detection, page numbers, PDF
hardware/cad/      Fusion 360 and STEP models, drawings
hardware/pcb/      KiCad project, schematic PDF, Gerbers, design notes
hardware/parts/    Parts list and the course purchasing sheet
docs/              Build report, operating guide, architecture, images, videos
report/            Course report, demo plan, LaTeX source of the build report
archive/           Breadboard-era sketches, early plans, PCB autosaves, third-party references
```

## Try the software without the hardware

The host app runs on any machine with Python 3.6 or newer, with a simulated Mega and camera:

```bash
cd host/arm_host
python3 fake_cam.py --port 8011 &
python3 -u arm_host.py --fake ui --host 127.0.0.1 --http-port 8010 --cam http://127.0.0.1:8011
```

Then open http://127.0.0.1:8010. The tests: `python3 test_supervisor.py` and `python3 test_keypad.py`.

## Acknowledgments

We thank Professor Miroslav Pajic and our TAs, Jiwoo Kim and Visrut Sudhakar, for their guidance, and Chris Bingham in the Duke ECE stockroom, who supplied most of our parts.

## License

MIT, see [LICENSE](LICENSE). Files in `archive/third-party` belong to their authors.
