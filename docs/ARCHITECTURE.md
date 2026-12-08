# Page turner: what runs where

Three computers and one custom board. The Mac is only a screen and a build machine. The Jetson runs the app and the camera. The Mega moves the arm. The Mega Shield carries the motor drivers, the switch ports and the power.

Last updated 2026-12-08, after the final demo.

## System diagram

```mermaid
flowchart LR
  subgraph MAC["Mac (operator)"]
    BROWSER["Browser<br/>main screen :8000<br/>console screen :8000/console"]
    BUILD["arduino-cli<br/>builds j_mega.ino.hex"]
  end

  subgraph JETSON["Jetson reComputer J1010 (Ubuntu 18.04, Python 3.6)"]
    APP["arm_host.py ui<br/>web server :8000<br/>supervisor.py: stop latch, session, arm owner<br/>page_turn.py: the staged page turn<br/>MegaLink: serial protocol, switch test counts"]
    CAM["bookcam.py serve<br/>127.0.0.1:8001<br/>book edges, page numbers, session PDF"]
    DISPLAY["display.sh<br/>Chromium, console view only"]
    FLASH["flash_mega.sh + avrdude"]
  end

  subgraph MEGA["Arduino Mega 2560"]
    FW["j_mega firmware<br/>25 kHz step timer, 31-move queue and planner<br/>homing, limit switches, switch reports<br/>TOUCH search, pump relay"]
  end

  subgraph SHIELD["Mega Shield PCB"]
    DT["A4988 U201 (theta)"]
    DR["A4988 U301 (r)"]
    SW["Switch ports<br/>J202 J203 J302 J303"]
    RELAY["Pump relay K101"]
    PWR["12 V jack to VMOT and the relay<br/>(Mega logic powered over USB)"]
  end

  WEBCAM["Arducam 16 MP (IMX298)<br/>overhead camera"]
  HDMI["HDMI display"]
  MT["theta motor<br/>13T pinion, 96T arm gear"]
  MR["r motor<br/>8 mm lead screw"]
  SWITCHES["theta min, theta max, r min,<br/>touch switch on the boom"]
  PUMP["Suction pump"]

  BROWSER -- "HTTP over USB-C network<br/>192.168.55.1" --> APP
  BUILD -- "scp .hex, ssh" --> FLASH
  APP -- "HTTP, local" --> CAM
  DISPLAY -- "HTTP 127.0.0.1:8000" --> APP
  DISPLAY --> HDMI
  WEBCAM -- "USB" --> CAM
  APP -- "USB serial 115200<br/>/dev/ttyACM*" --> FW
  FLASH -- "same USB port<br/>(app stopped while flashing)" --> FW
  FW -- "STEP DIR EN MS1-3" --> DT
  FW -- "STEP DIR EN MS1-3" --> DR
  SW -- "D9 D22 D10 D48" --> FW
  FW -- "D4" --> RELAY
  DT --> MT
  DR --> MR
  SWITCHES --> SW
  RELAY --> PUMP
```

## What runs on each device

### Mac

Nothing of the system runs here. It is used for:

| Use | How |
|---|---|
| Operating the machine | A browser on `http://192.168.55.1:8000` (main screen) or `/console` (small console screen) |
| Building firmware | `arduino-cli` (inside Arduino IDE.app) compiles `firmware/j_mega` to a `.hex` file |
| Installing code | `scp` to the Jetson, `ssh lalitha@192.168.55.1` |

The Jetson has no internet. Everything reaches it over the USB-C cable, which is also a network link (Jetson `192.168.55.1`).

### Jetson (reComputer J1010)

| Process | Source in this repository | Where on the Jetson | Job |
|---|---|---|---|
| `python3 arm_host.py ui` | `host/arm_host/arm_host.py`, `supervisor.py`, `page_turn.py`, `web/` | `~/arm/arm_host` | The app. Serves the web pages on port 8000, owns the serial port to the Mega, streams toolpaths, runs the page turn stage by stage (settings in `turn_params.json`), runs the session (turn, capture, repeat), holds the emergency stop latch, counts switch taps for the switch test. |
| `python3 bookcam.py serve` | `vision/*.py` | `~/vision` | The book camera. Finds the book, reads page numbers (Tesseract), builds the session PDF. Listens on `127.0.0.1:8001`; only the app talks to it, so a slow page read can never delay a stop. |
| `display.sh` (Chromium) | `host/arm_host/display.sh` | `~/arm/arm_host` | Shows the console, view only, on the HDMI display. It cannot control anything. |
| `flash_mega.sh` (on demand) | `host/arm_host/flash_mega.sh` | `~/arm/arm_host`, avrdude in `~/arm/avrdude` | Stops the app, writes a `.hex` to the Mega, starts the app again. |

`start.sh` starts the camera and the app. `stop.sh` stops both. Logs: `~/arm/arm_ui.log`, `~/vision/serve.log`.

### Arduino Mega 2560

One sketch: `firmware/j_mega/j_mega.ino`.

| Part | What it does |
|---|---|
| Step generator | Timer 1 interrupt at 25 kHz steps both axes together |
| Queue and planner | Holds 31 moves and plans speed across all of them, so a path of many short moves runs smoothly |
| Homing | r in to its switch first, then θ left to its switch. Each: fast touch, back off, slow touch, pull off 4 mm (r) or 2° (θ) |
| Limits | A pressed limit switch during a move stops everything and raises an alarm. Soft limits refuse out-of-range targets |
| Switch reports | Every switch input reports each press and release, and the status line lists what is pressed now |
| Touch search | `TOUCH T R F`: a move that stops within about 1 ms of the touch switch closing and reports where (`touch hit theta= r=` or `touch none`). It runs no faster than the start speed, so it stops dead |
| Pump | `PUMP ON` / `PUMP OFF` drive the relay on D4. `!` and every alarm turn it off |
| Saved settings | θ maximum and the speed tuning are kept in EEPROM |

The Mega forgets its position on every reset. Opening the serial port resets it, and so does flashing.

### Mega Shield

No code. It carries two socketed A4988 drivers, four filtered switch ports, four spare inputs, the pump relay and the power: 12 V from the barrel jack to the motor drivers and the pump relay. The Mega and the shield's logic run from 5 V over the Mega's USB link to the Jetson; the 9 V buck footprint (J110 to J113) is on the board but not fitted. The KiCad project is in `hardware/pcb/`.

## Pin map

The only place pin numbers are written in code is the PINS block at the top of `firmware/j_mega/j_mega.ino`. The app reads each switch's pin from the Mega's config line.

### Drivers

| Signal | θ (U201) | r (U301) |
|---|---|---|
| ENABLE (low = on) | D35 | D23 |
| MS1 / MS2 / MS3 | D53 / D51 / D49 | D25 / D27 / D29 |
| STEP | D47 | D31 |
| DIR | D45 | D33 |
| Microstepping set by the firmware | 1/16 | 1/8 |

### Switches

All are wired normally closed between the port's signal pin and ground. The shield pulls each port up, so pressed reads HIGH, and so does an unplugged switch or a broken wire.

| Switch | Port | Mega pin | Used for |
|---|---|---|---|
| θ min (left end) | J202 | D9 | θ home; limit |
| θ max (right end) | J203 | D22 | Limit; Sweep max |
| r min (inner end) | J302 | D10 | r home; limit |
| Touch (on the boom) | J303 (labelled r MAX on the board) | D48 | Position indicator: the touch search stops on it. Never an alarm |
| r max | none | none | Not fitted: only the soft limit stops r at its outer end |

### Other

| Item | Mega pin | Notes |
|---|---|---|
| Pump relay K101 | D4 | High = on. `PUMP ON` / `PUMP OFF`; off at reset, `!` and alarms |
| LED | D13 | Blinks while the arm moves |
| Serial to the Jetson | D0, D1 (USB) | 115200 baud |
| Spare switch inputs J114 to J117 | D36, D38, D40, D42 | Unused |

## How a command travels

1. A button on the web page sends an HTTP request to the app on the Jetson.
2. `supervisor.py` decides whether it may run: the emergency stop latch, who owns the arm, whether a session is active.
3. `MegaLink` sends one line over USB serial, for example `T 60 R 20 F 50`, and waits for `ok`.
4. The Mega queues the move and its timer interrupt steps the drivers through the shield.
5. Four times a second the app asks for status (`?`). The answer carries position, state, alarms and which switches are pressed. The page shows it.

The emergency stop sends `!`, which the Mega handles at once (it also turns the pump off). It is software only and depends on the app and the USB link.

### A page turn

`page_turn.py` runs these one at a time, waiting for `done` after each move: lift to the middle, over to the search start, `TOUCH` until the roller's switch closes, bulge (r in, θ a little left of the touch point), `PUMP ON`, sweep left to the pump-off angle, `PUMP OFF`, r out, down to rest. The bulge and sweep are placed from the real touch point. No touch, a refused move or Abort: pump off, r out where the arm is, rest. Step through waits for a press before each stage.

## Where things are in the repository

| Folder | What is in it | Runs on |
|---|---|---|
| `firmware/j_mega` | The firmware | Mega |
| `firmware/pcb_test_limit_switches` | Test sketch for a bare shield | Mega |
| `host/arm_host` | The app, its web pages, start, stop, display and flash scripts | Jetson |
| `vision` | The book camera | Jetson |
| `hardware/pcb` | KiCad project and fabrication files | none |
| `hardware/cad` | Fusion 360 and STEP models, drawings | none |
| `hardware/parts` | Parts list and the course purchasing sheet | none |
| `docs` | The guide, this file, the build report and the images | none |
| `report` | The course report and the demo plan | none |
| `archive` | Breadboard sketches, early plans, PCB autosaves, third-party references | none |

## Not built

| Item | State |
|---|---|
| Hardware emergency stop | The stop is software only. A switch that cuts 12 V needs a way to keep the arm from dropping |
| r outer limit | No switch. The soft maximum is 193.5 mm, measured from the r min switch on 2026-12-04 after the arm was extended about 50 mm |
