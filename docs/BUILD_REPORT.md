# Automated Book Page Turner: Build Report

**Roshan Sundaram, Lalitha Pingali, Amrita Ganeriwalla**
ECE 459, Duke University, Fall 2026

This report explains every part of the page turner (the mechanism, the custom PCB, the firmware, the Jetson software and the book camera) in enough detail to build another one. It also records every significant problem we ran into and how we solved it. The shorter course report is in [`report/course`](../report/course). Day-to-day operation is in [GUIDE.md](GUIDE.md), and the pin map and process layout are in [ARCHITECTURE.md](ARCHITECTURE.md).

A LaTeX/PDF version of this report is in [`report/build-report`](../report/build-report).

## Contents

1. [What it does](#1-what-it-does)
2. [How a page turn works](#2-how-a-page-turn-works)
3. [System architecture](#3-system-architecture)
4. [Mechanical design](#4-mechanical-design)
5. [Electronics and the Mega Shield PCB](#5-electronics-and-the-mega-shield-pcb)
6. [Firmware (Arduino Mega)](#6-firmware-arduino-mega)
7. [Host software (Jetson)](#7-host-software-jetson)
8. [The book camera](#8-the-book-camera)
9. [Building one from scratch](#9-building-one-from-scratch)
10. [Testing and results](#10-testing-and-results)
11. [Problems we hit and how we solved them](#11-problems-we-hit-and-how-we-solved-them)
12. [Future improvements](#12-future-improvements)
13. [Repository map](#13-repository-map)
14. [Acknowledgments and references](#14-acknowledgments-and-references)

---

## 1. What it does

Turning the pages of a heavy textbook is a real barrier for someone with limited hand mobility, and it is the slowest part of scanning a physical book. The page turner turns the pages of a hardcover book automatically, one page at a time, and scans each spread into a PDF as it goes.

The book lies open in a V-shaped acrylic cradle. A polar arm pivots about an axis parallel to the book's spine. A lead-screw slide runs along the arm and carries a page grabber on a boom. For each turn the arm lowers onto the right-hand page until a switch on the grabber trips, rolls the top page into a hump, picks up only that hump with a small suction cup, sweeps it over the spine and lets go of it on the left. An overhead camera reads the printed page numbers to check that exactly one sheet turned, and adds each spread to the session's PDF.

![The page turner partway through a turn. The arm pivots behind the book, the book sits in the V cradle on the acrylic platform, and the HDMI panel in front shows the session.](images/hero.jpg)

Videos of the machine running are in [`docs/videos`](videos): a session turning pages on its own, a longer session with the camera, a turn stepped through from the keypad, the switch test, the camera and the diagnostics screen.

**Final results** (Section 10): the grabber picked up exactly one page almost every time, and a full turn takes about 20 s from rest to rest. The time is set by software speed limits that can be tuned.

| # | Specification (from the proposal) | Target | Result |
|---|---|---|---|
| S1 | Turn time | under 10 s, command to page settled | About 20 s rest to rest; tunable in software |
| S2 | Book range | Hardcover, 9–11 in tall, 7–8.5 in wide, 0.5–2 in thick | [TBD] |
| S3 | Reliability | Exactly one page on at least 90% of attempts | Almost 100% single-page pickup |
| S4 | Damage | No tears; at most 10% of turns leave a mark | [TBD] |
| S5 | Validation | 20 pages from each of 5 books | [TBD] |
| S6 | Fault handling | Detect a jam or failed grab and stop safely | Demonstrated: stop, limit alarms, stall restart, missed-turn detection |

---

## 2. How a page turn works

The key idea came from testing (Section 11.1). A 20 mm suction cup placed on a flat page lifts 15 to 20 pages at once, because paper is porous and the pages pack tightly together. If the top page is first pushed into a hump, the same cup lifts exactly one page. So the grabber has a sprung rubber roller next to the cup: the roller presses on the page and drags it toward the spine, the top sheet buckles upward, and only that buckle reaches the cup.

![One turn, from the front: (a) the grabber lands on the right-hand page, (b) the page is lifted by the cup, (c) the arm sweeps it over the spine, (d) the page lies on the left and the camera has read the new page numbers (410, 411) on the panel.](images/turn-sequence.jpg)

The Jetson runs a turn as nine stages, waiting for the Mega to finish each move before starting the next (`host/arm_host/page_turn.py`):

| # | Stage | What happens |
|---|---|---|
| | Rest | The arm waits at a rest pose clear of the camera (left rest θ 10°, r 120 mm, or right rest θ 130°, r 153.5 mm) |
| 1 | Lift | Up to the middle of the sweep (θ 90°), slide pulled in (r 40 mm) |
| 2 | Approach | Over to just above the right page (θ 100°, r 60 mm) |
| 3 | Search | A fast move to a few degrees short of the last page contact, then a slow `TOUCH` move down onto the page that stops within about 1 ms of the roller's switch closing. The switch closes when the roller lands on the page, so this finds the height of the page stack wherever it is |
| 4 | Bulge | From the touch point: r in 5 mm and θ 2° to the left, slowly, so the page buckles up into the cup |
| 5 | Pump on | Wait 0.5 s for the suction to hold |
| 6 | Sweep | Slowly left, with suction, to the release angle (θ 85°, past the spine) |
| 7 | Pump off | Wait 0.3 s. The pump has no valve; when it stops, the cup vents back through it and drops the page |
| 8 | Out | Slide out to r 120 mm with θ held, so the grabber clears the page |
| 9 | Rest | Back to the rest pose |

Stages 4 and 6 are placed from where the roller actually touched, so the turn follows the stack as the right side gets thinner. If the roller touches nothing by the give-up angle (θ 135°), a move is refused, or the operator presses Abort, the turn ends the same way every time: pump off, slide out where the arm is, then back to rest. The arm never drags a page it is not sure it holds.

Every number above is a default. All of them can be changed on the Turn screen (drag the points or type them), stepped through one stage at a time, and saved as named profiles.

---

## 3. System architecture

![System architecture](images/system-architecture.png)

Two computers share the work:

- **Arduino Mega 2560** owns everything that has to happen on a fixed time base: step pulses for both motors, limit switches, homing, the touch search and the pump relay. Linux cannot produce clean, evenly timed step pulses, so this stays on a microcontroller.
- **Seeed reComputer J1010** (a Jetson Nano 4 GB in a case) owns everything that needs an operating system: the page-turn sequence, the operator interface, the session logic, the camera and the PDF. The Mega has no room for any of that.

They talk over USB serial at 115 200 baud with a line protocol (Section 6.2). The same USB cable powers the Mega's logic from the Jetson.

The operator reaches the Jetson from a laptop over the USB-C cable, which the Jetson also presents as a network link (the Jetson is `192.168.55.1`). The machine can also run with no laptop: a USB number pad drives a panel on an HDMI screen plugged into the Jetson.

| Device | Runs | Talks to |
|---|---|---|
| Laptop | A browser only (main screen on port 8000, small console at `/console`). Also builds the firmware | Jetson, over USB-C networking |
| Jetson | `arm_host.py ui` (the app, web server on :8000), `bookcam.py serve` (the camera, :8001 on localhost only), `keypad.py` (number pad reader), `display.sh` (Chromium on the HDMI screen) | Mega over USB serial; camera and keypad over USB |
| Mega 2560 | `j_mega` firmware | Drivers, switches and relay through the Mega Shield |
| Mega Shield | No code: 2 A4988 drivers, 4 filtered switch ports, 4 spare inputs, the pump relay, 12 V input | Motors, switches, pump |

The camera runs in its own process so that a slow page read (Tesseract takes about a second a call) can never delay an emergency stop.

**How a command travels.** A button press sends an HTTP request to the app. `supervisor.py` decides whether it may run (the stop latch, who owns the arm, whether a session is active). `MegaLink` sends one line, for example `T 60 R 20 F 50`, and waits for `ok`. The Mega queues the move and its timer interrupt steps the drivers. Four times a second the app polls `?`, whose answer carries the position, state, alarms and which switches are pressed.

---

## 4. Mechanical design

The whole machine was modeled in Fusion 360 before anything was built, including the bought parts (goBILDA hubs and channel, the MGN12H rail, the steppers, the Jetson and the Mega), so fits, clearances and the arm's full sweep over the book were checked first. The machine was built almost exactly as modeled.

The models are in [`hardware/cad`](../hardware/cad): `page-turner-assembly.f3z` (the whole machine), `arm.f3z` (the arm alone), STEP exports of both (zipped) and two drawing sets (`page-turner-assembly-drawing.pdf`, 16 sheets; `arm-drawing.pdf`, 9 sheets). All dimensions below are from those drawings.

![Fusion 360 render of the whole machine: the plywood base, the printed cradle mounts (light blue), the limit-switch posts (red), the V-shaped acrylic platform, and the arm with the grabber at its end](images/render-assembly.jpg)

![The machine during the build, before the grabber and wiring were finished](images/machine-build.jpg)

![Exploded assembly with its parts list (assembly drawing, sheet 1)](images/cad-assembly-exploded.png)

### 4.1 Coordinates

- **θ** is the arm angle in degrees, measured from the left limit switch (θ min) and positive to the right, as a reader sees the book from above. 90° is close to straight up.
- **r** is the slide position in mm, measured along the arm from where the r min switch trips (the inner end of the slide).

Soft limits after homing: θ 2° to 140°, r 4 mm to 193.5 mm.

### 4.2 Base, cradle and camera mast

- **Baseplate:** plywood, 609.6 × 609.6 × 19.05 mm (24 × 24 × ¾ in). Everything mounts to it. The machine's overall envelope is about 691 × 635 × 364 mm (assembly drawing, sheet 2).
- **Book platform:** clear acrylic, 581.9 × 350 mm flat, bent into a shallow V so the book opens to a fixed spine line. It sits on 3D-printed cradle mounts (the blue parts in the photos), with a row of 5.5 mm holes along each edge for the mounting screws (sheet 5).
- **Under the platform:** the Jetson and the Mega with its shield, which keeps the cables short and out of the arm's path.
- **Camera mast:** a wooden upright behind the arm with a printed arm reaching over the book. The camera is mounted upside down (the software turns the image).
- **Measured cradle geometry:** the two cradle plates meet about 25 mm (1 in) below the pivot axis, directly beneath it.

![The camera at the top of the wooden mast, looking down on the book](images/camera-mast.jpg)

### 4.3 Pivot and θ drive

![Render of the pivot: the θ motor in its printed mount drives the 96-tooth gear through a 13-tooth pinion; the arm, slide and grabber run up to the left](images/render-arm.jpg)

![Arm assembly, exploded (arm drawing, sheet 1)](images/cad-arm-exploded.png)

- **Axle:** an 8 mm REX steel axle, 168 mm long, runs in flanged REX bearings (8 mm × 14 mm) set in two goBILDA low-side U-channel uprights (144 mm). The uprights bolt through goBILDA quad-block pattern mounts to a plate on the baseplate (sheet 7 of the assembly drawing).
- **Arm clamp:** goBILDA Hyper Hubs clamp the arm to the axle. Set-screw collars stop it sliding.
- **Gearing:** a 96-tooth MOD 0.8 aluminium gear on its own hub outside the uprights, driven by a 13-tooth steel pinion on the θ motor. Ratio 96/13 = 7.385:1.
- **Motor:** a StepperOnline 17HE15-1504S NEMA 17 (1.5 A rated) in a printed polar motor mount beside the gear (sheet 3).
- **Resolution:** at 1/16 microstepping, 200 × 16 × 96/13 / 360 = 65.64 microsteps per degree. A measured calibration factor of 0.9917 (commanded 90°, measured 90.75°) gives 65.10 steps per degree in use.
- **Limit switches:** lever microswitches on two printed posts (257.9 mm tall, 457.25 mm apart, sheets 9 and 12), struck by printed taps on the arm at each end of the sweep. The posts also act as arm rests.

### 4.4 Arm and slide (r axis)

- **Arm:** two laser-cut acrylic plates (436 mm long) held apart by standoffs, with the r motor between them (arm drawing, sheets 2 and 4).
- **Slide:** an MGN12H linear rail and carriage (300 mm rail). We chose a lead screw over a belt because it fits inside the arm and resists being back-driven.
- **r motor:** a Prusa i3 Z-axis NEMA 17 with an integrated Tr8x8 lead screw (8 mm per revolution; 260 mm long in the model). The far end runs in an 8 mm flanged bearing.
- **Resolution:** at 1/8 microstepping, 200 × 8 / 8 = 200 microsteps per mm. Measured exactly (commanded 20 mm, moved 20 mm).
- **Travel:** 4 to 193.5 mm. There is a switch only at the inner end. After the arm was lengthened by about 50 mm, the outer soft limit was measured by jogging out to a safe stop at 193.97 mm and taking 0.5 mm off.
- **Boom:** the carriage carries a printed boom that hangs about 252 mm below the slide (arm drawing, sheet 2). Its end face has threaded inserts, so the grabber's tool plate can be swapped without taking the arm apart.

![The arm from above, reaching over the open book; the lead screw and the red bearing hub are at the near end](images/machine-top.jpg)

### 4.5 Page grabber

![Render of the final grabber: the roller on its swing arm, the touch switch behind it, and the spring-buffered suction cup](images/render-grabber.jpg)

![The final grabber on the machine: the swing arm and spring, the roller, the cup on its threaded stem, and the vacuum tube](images/grabber-closeup.jpg)

![An earlier grabber, with the roller and the touch switch](images/grabber-roller.jpg)

The grabber is a 3D-printed tool plate that bolts to the end of the boom (arm drawing, sheets 8 and 9):

- **Roller:** a 38 mm printer paper-pickup roller (HP RM1-4426 / RM1-4425) on a printed swing arm with a spring. The spring lets the roller ride over the page without crushing it.
- **Touch switch:** a lever microswitch on the tool plate. When the roller lands on the page the swing arm pivots up and closes it. This switch tells the arm where the top of the page stack is, so no separate distance sensor is needed. It is a position indicator, never an alarm.
- **Suction cup:** a 20 mm silicone cup with a threaded stem and spring buffer, just inboard of the roller. When the arm pulls the roller toward the spine, the page bulges up into it.
- **Pump:** a 12 V D2028B diaphragm pump, connected to the cup by one silicone tube with no valve. When the pump stops, the cup vents back through the pump, which is enough to drop the page.

Measured from the finished arm: the roller's contact point is about 114 mm from the pivot axis at r = 0, about 95 mm of that along the arm, and the roller sits about 63.5 mm to the side of the arm's centre line. The roller can only reach the right-hand page; it cannot reach the spine.

![The page bulged up under the cup just before pickup](images/grabber-bulge.jpg)

### 4.6 Printed parts and materials

Printed in PETG (Polymaker) on a Bambu Lab X1C: the cradle mounts, the polar motor mount, the limit-switch posts and taps, the carriage and boom parts, the camera arm and the whole grabber. Laser-cut acrylic: the arm plates and the book platform. Wood: the baseplate and the camera mast. Printing in-house made the grabber cheap to change: a part could be edited in Fusion, printed and tested on a real book the same day.

The design rule was to use bought parts for everything that carries the arm's load (axle, bearings, hubs, rail, gear) and print everything else. That kept the pivot stiff and left the parts still being changed easy to remake.

### 4.7 Assembly order

1. Cut the baseplate and fix the pivot plate, the quad blocks and the two U-channel uprights to it. Check that the uprights are square to the base: the axle must turn freely in its bearings.
2. Slide the axle through the bearings with the Hyper Hubs and collars, then fit the 96T gear on its hub outside the uprights.
3. Mount the θ motor with its 13T pinion in the polar motor mount and set the gear mesh: snug, with a little backlash, never binding.
4. Build the arm: the acrylic plates, standoffs, the MGN12H rail, the r motor with its lead screw and nut, and the far-end bearing. Fix the carriage and boom to the nut and rail.
5. Clamp the arm to the axle through the hubs.
6. Fit the cradle mounts and the acrylic platform, then the two switch posts so that each switch trips before the arm reaches a hard stop, with at least 5° of free travel past each switch.
7. Fit the r min switch at the inner end of the slide.
8. Bolt the grabber's tool plate to the boom, then the roller swing arm, its spring, the touch switch and the cup. Run the tube from the cup to the pump.
9. Mount the camera mast and the camera, roughly centred over the spread and high enough that the open book fills as much of the frame as possible.
10. Put the Jetson and the Mega (with the shield) under the platform and route the motor and switch cables away from each other.

---

## 5. Electronics and the Mega Shield PCB

![The shield installed on the Mega under the platform, beside the Jetson](images/pcb-installed.jpg)

### 5.1 Power

One 12 V, 3 A centre-positive supply feeds the shield's barrel jack. The 12 V goes straight to both drivers' VMOT pins and to the pump relay's contact. The Mega and all of the shield's logic (driver logic, pull-ups, the relay coil) run from 5 V over the Mega's USB link to the Jetson. The Jetson has its own supply, so motor current never returns through the USB cable.

The board also carries footprints (J110 to J113) for a D-SUN buck converter that would run the Mega from the 12 V supply through VIN at 9 V. We designed it in but did not fit it: USB power was enough and kept the design simpler.

### 5.2 Why a custom shield

On the breadboard, jumper wires came loose more than once, and an A4988 can be destroyed if its motor disconnects while it is powered. So we designed an Arduino Mega shield in KiCad: two layers, all through-hole, 151.4 × 58.3 mm, plugging straight onto the Mega. Once everything was placed it did not fit over the Mega, so the board extends past the Mega's double-row header and the drivers, motor connectors and power input sit on the extension.

![The shield in 3D (KiCad render)](images/pcb-3d.png)

![Copper and silkscreen: front copper in red, bottom ground pour in blue](images/pcb-layout.png)

The KiCad project is [`hardware/pcb`](../hardware/pcb). The full schematic is `Mega_Shield-schematic.pdf` there, and `Mega-Shield-design-notes.pdf` is the design document we wrote before layout.

### 5.3 Stepper channels

One hierarchical sheet (`stepper_channel.kicad_sch`) holds one driver with its capacitors, motor connector and two switch inputs. It is used twice: θ (parts numbered 200s) and r (300s).

- **Driver:** a Pololu A4988 carrier in female headers (U201, U301), so a driver can be replaced without soldering.
- **Control lines:** STEP, DIR, ENABLE and MS1 to MS3 of each driver go to Mega pins, so the firmware sets the microstepping. No jumpers to match.
- **ENABLE pull-up:** 10 kΩ to 5 V (R201, R301). It holds the driver off while the Mega's pins float during reset and programming. The firmware pulls ENABLE low to turn the driver on.
- **VMOT decoupling:** 100 µF 50 V electrolytic plus 100 nF ceramic within 1 cm of each driver's VMOT pin (C201/C202, C301/C302). They supply the chopper's current spikes and damp ringing when the supply is plugged in. Pololu asks for at least 47 µF.
- **RESET tied to SLEEP:** on the carrier, SLEEP has a 10 k pull-up, so the jumper keeps both high.
- **Motor connector:** a 4-pin JST-XH (J201, J301) in the driver's order 2B, 2A, 1A, 1B. Each motor's own quirks are fixed in its adapter cable, not on the board. The StepperOnline cable swaps positions 2 and 3 (its Dupont lead runs A+, B+, A−, B−). Meter each motor's coil pairs before making its cable.

**Setting the current.** On the Pololu A4988 carrier with 0.1 Ω (R100) sense resistors, `I_max = 1.25 × V_ref`. The θ driver was set to a V_ref of 0.8 V, about 1.0 A per coil. Turn the trimpot with the motor connected and powered, measuring between the pot's wiper and ground. Power off before plugging or unplugging a motor.

### 5.4 Switch inputs

![Switch input: 10 k pull-up, 1 k series, 100 nF to ground](images/switch-filter.png)

Every limit switch is wired **normally closed between the signal pin and ground**. Each of the four filtered ports (J202, J203, J302, J303) has:

- a 10 kΩ pull-up to 5 V at the connector, so an open switch reads high, and a closed switch draws only 0.5 mA;
- a 1 kΩ series resistor, which also limits current into the Mega pin if a spike goes past the rails;
- a 100 nF capacitor to ground on the Mega side.

The filter's time constant is τ = RC = 1 kΩ × 100 nF = 100 µs: fast enough to catch a switch at our step rates, slow enough to reject noise coupled from the motor cables.

**Pressed reads HIGH, and so does an unplugged connector or a broken wire.** All three stop the axis. That is the point of normally closed wiring: every wiring fault fails safe.

Four more 2-pin JST-XH ports (J114 to J117, on D36, D38, D40, D42) are spares with no filter, for sensors we might add later; the firmware would read them with `INPUT_PULLUP`.

### 5.5 Pump relay

- **Relay:** a Songle SRD-05VDC-SL-C (5 V coil, SPDT, K101) switches the pump from the 12 V rail. Contact rating 7 A resistive and 3 A inductive at 28 V DC; the pump is a motor, so the 3 A inductive rating applies.
- **Coil driver:** the coil draws 5 V / 70 Ω = 71 mA, more than a Mega pin should supply. A 2N2222A (Q101) switches it. The base resistor R101 (1 kΩ) gives (5 − 0.7) V / 1 kΩ = 4.3 mA of base current. At 71 to 89 mA of coil current that is a forced gain of about 17 to 21, well under the transistor's minimum current gain (hFE) of about 100, so Q101 saturates.
- **Base pull-down:** R102 (10 kΩ) holds Q101 off while D4 floats during reset, so the pump never twitches on at power-up.
- **Flyback diodes:** 1N4001 across the coil (D102) and across the pump output (D101). They give the inductive current a path when the transistor or the relay opens.
- **Firmware:** D4 high = pump on. The relay takes up to 10 ms to close and 5 ms to release.

### 5.6 Grounding and layout

Motor and logic ground are one net: STEP, DIR and EN only have a defined voltage if the Mega and the driver share a reference, and the carrier already joins its two grounds. One unbroken ground pour covers the bottom layer. On 1 oz copper (about 0.5 mΩ per square), 2 A across 5 squares of plane is a 5 mV shift, about 300 times smaller than the A4988's 1.5 V input noise margin. What matters is the chopping current's fast edges, so the loop is kept small:

- the barrel jack, drivers and motor connectors are grouped in one corner, so motor current never runs under the Mega or the switch traces;
- the decoupling capacitors sit against each driver's VMOT pins;
- power traces are 1.0 to 1.5 mm wide, sized with IPC-2221 for about 3 A at a 10 °C rise (`I = 0.048 × ΔT^0.44 × A^0.725` gives a cross-section of about 74 mil², or 1.4 mm on 1 oz copper).

### 5.7 Pin map

The only place pin numbers appear in code is the `PINS` block at the top of `firmware/j_mega/j_mega.ino`. The app reads each switch's pin from the Mega's config line.

| Signal | θ driver (U201) | r driver (U301) |
|---|---|---|
| ENABLE (low = on) | D35 | D23 |
| MS1 / MS2 / MS3 | D53 / D51 / D49 | D25 / D27 / D29 |
| STEP | D47 | D31 |
| DIR | D45 | D33 |
| Microstepping (set in firmware) | 1/16 | 1/8 |

| Switch or output | Port | Mega pin | Use |
|---|---|---|---|
| θ min (left end) | J202 | D9 | θ home; limit |
| θ max (right end) | J203 | D22 | Limit; Sweep max |
| r min (inner end) | J302 | D10 | r home; limit |
| Touch switch on the grabber | J303 (labelled r MAX on the board) | D48 | Touch search only; never an alarm |
| r max | none | none | Not fitted: only the soft limit stops r |
| Pump relay K101 | J109 | D4 | High = on |
| LED | | D13 | Blinks while moving |
| Spare inputs | J114–J117 | D36, D38, D40, D42 | Unused |

D53 and D51 (MS1 and MS2 of θ) are also the Mega's SPI SS and MOSI, so hardware SPI is not available with this wiring. Nothing on the machine uses SPI. Keep D0/D1 (serial), D11/D12 (Timer 1) and D20/D21 (I2C) free.

### 5.8 Fabricating and assembling the board

We milled the board in-house on the lab's LPKF circuit-board plotter rather than ordering it. If you can order the board from a fab house with plated holes and a solder mask, do that: most of the trouble in Section 11.6 came from milling. If you mill it:

1. **Plate the holes.** A milled board has no plated through-holes, so a part soldered only on the bottom never connects to its top-side traces. That matters most for parts that sit flat on the board (driver sockets, JST connectors, the relay). We used LPKF EasyContac rivets: copper tubes pressed into each hole and flared on both sides. Use 1.0 mm rivets for header and connector pins (the 0.64 mm square pins fit across their 0.91 mm diagonal) and enlarge the drills and pads to suit.
2. **Leave room around the pads.** The board is bare copper with no solder mask, so anything that bridges the gap between a pad and the ground pour shorts it. Use a pour clearance of at least 0.8 mm (ours was 0.2 mm, and it caused a day of shorts).
3. **Watch the special parts.** The barrel jack's slotted pads cannot take rivets, so solder it from the bottom. The transistor needs a wide-pitch TO-92 footprint so its pads fit. Check the transistor's pin order against the footprint before soldering: our stockroom part was a 2N2222A, not the PN2222 in the schematic.
4. **Test it bare.** Before fitting the drivers, flash `firmware/pcb_test_limit_switches` and check every switch port, every driver control line and the relay. Then meter every switch and spare net against ground: each should be open with its switch open.
5. **Fit the drivers** only after that, with the power off, and set their current (Section 5.3).

The fabrication files (Gerbers and drills, as sent on 3 November 2026) are in `hardware/pcb/fabrication`.

![The assembled shield before the drivers went in](images/pcb-assembled.jpg)

### 5.9 Cabling

- Motors: JST-XH 4-pin on the board, Dupont or XH adapter cables to each motor, coil order checked with a meter.
- Switches: JST-XH 2-pin, wired between the switch's C and NC terminals. Keep switch cables away from motor cables.
- Pump: JST-XH 2-pin from J109.
- Mega to Jetson: USB-A to USB-B. The Mega appears as `/dev/ttyACM0` or `/dev/ttyACM1`.
- Camera and keypad: USB to the Jetson. HDMI display to the Jetson.
- Laptop to Jetson: USB-C (power for the Jetson comes from its own supply).

A small fan blows over the θ driver (Section 11.3).

---

## 6. Firmware (Arduino Mega)

One sketch, [`firmware/j_mega/j_mega.ino`](../firmware/j_mega/j_mega.ino) (about 1 700 lines), runs the arm. The full protocol is in the comment at the top of the file.

### 6.1 How it moves the motors

- **Step generator.** A Timer 1 interrupt at 25 kHz steps both axes together. Each axis can take up to 12 500 steps/s. Each move is a straight line in (θ, r) space: the axis with more steps leads, and the other steps in proportion (Bresenham-style), so both start and finish together.
- **Queue.** A ring buffer of 32 moves (one slot always free, so 31 queued). `ok` means a move was queued, not finished, so the Jetson keeps the queue topped up and the arm never waits on the USB link. When the queue is full the `ok` waits until there is room. `done` comes when the queue is empty and the arm has stopped.
- **Planner.** Speeds are planned across the whole queue with constant-acceleration (trapezoidal) ramps. The arm only slows where it has to: at a sharp corner, before a slower move, or at the end of the queue. A per-axis "corner jump" sets how fast it may take a corner, so a path made of many 1 mm pieces runs as one smooth motion (a simulated circle of 1 mm pieces went from 22 dips below 60% speed to none).
- **Starting.** Moving starts once 4 moves are queued, or 20 ms after the last one arrived.
- **θ far out on r.** The arm is heavier on the θ motor when the slide is far out. Beyond r = 100 mm, θ's acceleration is reduced in a straight line down to 40% at r max (`thetaAccelShare`). The host caps θ's speed the same way.

### 6.2 Protocol

One line per command, 115 200 baud. Each gets `ok` or `err <reason>`.

| Command | Does |
|---|---|
| `T <deg> R <mm> F <pct>` | Queue a move. Either axis can be left out; F (percent of top speed) stays until changed |
| `HOME`, `HOME_T`, `HOME_R` | Home both axes (r first, so the carriage is in before θ sweeps), or one |
| `TOUCH T <deg> R <mm> F <pct>` | The touch search: a move that stops the moment the grabber's touch switch closes, then reports `touch hit theta= r=` or `touch none`. Runs at no more than 10°/s or 10 mm/s so it stops dead without losing steps |
| `PUMP ON`, `PUMP OFF` | The pump relay. Works at any time |
| `MOTORS ON`, `MOTORS OFF`, `MOTORS OFF T`, `MOTORS OFF R` | Turn the drivers on or off. An axis turned off is no longer homed |
| `MEASURE_T` | Sweep right to the θ max switch and save θ max (2° short of it) in EEPROM |
| `TMAX <deg>` | Set θ max by hand (saved); `TMAX` alone restores the code's value |
| `TUNE THETA_ACCEL 60` | Change a speed limit while running: `THETA_` or `R_` with `SPEED`, `ACCEL`, `START` or `JUMP`. Saved in EEPROM. `TUNE RESET` restores the code's values |
| `SET_HOMED T <deg> R <mm>` | Manual override: the arm was placed by hand at this pose |
| `SWITCHES OFF`, `SWITCHES ON` | Ignore the limit switches (if unplugged) until reset |
| `CLEAR` | Clear a limit alarm |
| `P`, `I` | Position; config line (limits, speeds, steps per unit, pins) |
| `?` (single character) | Status: state, θ, r, queue fill, feed, speed, alarm, homed axes, motors, pump, pressed inputs |
| `!` (single character) | Stop now and empty the queue. Also turns the pump off |

Unprompted lines from the Mega: `ready` and `config ...` at startup, `# ...` information (homing progress, `# switch <name> pressed/released`), `ALARM limit <switch>`, `ALARM wrong_switch <switch>`.

### 6.3 Homing and limits

- Nothing moves after power-up until its axis is homed; a move of an unhomed axis gets `err theta not homed`. The Mega forgets its position on every reset, and opening the serial port resets it.
- **Homing** each axis: fast toward its min switch, back off, touch it again slowly, call that point 0, then pull off 2° (θ) or 4 mm (r). r homes first so the carriage is in before θ sweeps.
- **Starting parked** on the θ max switch (motors off, the arm leans on it): homing first moves θ 15° toward home with that switch allowed to stay pressed, checks it let go, then homes as usual.
- **Limit alarm.** If the switch an axis is heading for closes during a move, everything stops, the queue is emptied, the pump turns off and that axis is un-homed. Moves are refused until `CLEAR` and a new `HOME`.
- **Wrong-switch alarm.** If the switch *behind* a moving axis closes, or a switch it is moving away from does not open within 4° or 4 mm, the Mega raises `ALARM wrong_switch`. It means swapped switch ports or a motor turning the wrong way, and it caught both during the build.
- **Sampling.** One axis's switches are read every 8th tick (each axis at about 1.5 kHz). Three readings in a row (about 2 ms) count as a hit. Reports of switch changes are debounced 5 ms.

### 6.4 Key constants

| Constant | Value | Notes |
|---|---|---|
| `THETA_MICROSTEPS`, `R_MICROSTEPS` | 16, 8 | Set through MS1–MS3 at startup |
| `THETA_MOTOR_TEETH`, `THETA_ARM_TEETH` | 13, 96 | |
| `LEAD_SCREW_LEAD_MM` | 8.0 | |
| `THETA_CAL_FACTOR`, `R_CAL_FACTOR` | 0.9917, 1.0 | Measured |
| θ speed, accel, start, corner, touch | 30 °/s, 60 °/s², 3 °/s, 4 °/s, 10 °/s | Tunable with `TUNE` |
| r speed, accel, start, corner, touch | 40 mm/s, 150 mm/s², 2 mm/s, 8 mm/s, 10 mm/s | Tunable with `TUNE` |
| `TEMP_THETA_MIN_DEG`, `TEMP_THETA_MAX_DEG` | 2, 140 | θ max can be measured with `MEASURE_T` |
| `TEMP_R_MIN_MM`, `TEMP_R_MAX_MM` | 4, 193.5 | |
| `THETA_DIR_INVERT`, `R_DIR_INVERT` | 1, 1 | Match the shield's wiring |
| `THETA_FAR_ACCEL_FROM_MM`, `THETA_FAR_ACCEL_PCT` | 100, 40 | θ accel reduced far out on r |
| `STEP_TICK_HZ`, `QUEUE_SIZE` | 25 000, 32 | |
| `THETA_DRIVER`, `R_DRIVER` | A4988 | Set to `DRIVER_DRV8825` to use a DRV8825 in that socket; its microstep table differs |

### 6.5 Building and flashing

Build with the Arduino CLI (also bundled inside the Arduino IDE), board `arduino:avr:mega`:

```bash
arduino-cli compile --fqbn arduino:avr:mega --output-dir /tmp/j_mega_hex firmware/j_mega
```

Then either upload directly from a computer with the Arduino IDE, or flash from the Jetson so the Mega's cable never moves: copy the `.hex` over and run `flash_mega.sh`, which stops the app (it holds the serial port), flashes and verifies with avrdude (the Arduino project's ARM64 build, installed in `~/arm/avrdude`) and starts the app again. Details are in [GUIDE.md](GUIDE.md), section 2.

---

## 7. Host software (Jetson)

[`host/arm_host`](../host/arm_host) is the app: about 5 000 lines of Python plus the web pages.

### 7.1 Platform

The Jetson runs the stock image: Ubuntu 18.04, Python 3.6.9, OpenCV 4.1.1 and Tesseract 4.0-beta. It has no internet connection. So everything is written for Python 3.6 using **only the standard library** (plus OpenCV and numpy, already installed for the camera). Nothing needs to be installed with pip.

### 7.2 Files

| File | Does |
|---|---|
| `arm_host.py` | The app. Web server on port 8000, `MegaLink` (the serial protocol, streaming, status polling, reconnecting), the stall restart, the API routes. Also `shell`, `run path.csv` and `status` modes, and `--fake` for a simulated Mega |
| `supervisor.py` | Sits in front of every motion request: the stop latch, one owner for the arm, the session cycle, pausing between turns, and the questions a session asks the operator |
| `page_turn.py` | The nine-stage page turn, its parameters (`turn_params.json`) and profiles, the spine arc, Find spine, Park |
| `keypad.py` | Reads the USB number pad (grabs it so its keys never reach the desktop) and posts each key to the app |
| `keypad_ui.py` | What each key does and the state of the HDMI panel |
| `web/` | The pages: main screen (`index.html`, `app.js`, `turn.js`), console (`console.html`) and the HDMI panel (`panel.html`) |
| `start.sh`, `stop.sh`, `autostart.sh`, `page-turner.desktop` | Start everything (safe to run twice), stop it, and start it at boot |
| `display.sh` | Chromium full-screen on the HDMI display; keeps the desktop from locking |
| `flash_mega.sh` | Stop the app, flash the Mega, start the app |
| `99-page-turner-keypad.rules` | udev rule giving the reader access to this keypad only |
| `fake_cam.py`, `test_supervisor.py`, `test_keypad.py` | A simulated camera and the test suites |

### 7.3 The screens

The main screen has six views (Run, Arm, Turn, Camera, Results, System) with the emergency stop in the same corner on every one.

- **Run:** start a reading session on a timer or page by page, with the live camera view.
- **Arm:** bring-up and maintenance. The Mega's live status, homing, jogging, motors on/off, pump, park, the switch test (counts presses with nothing moving), tuning, the stall restart, and a polar pad for drawing test paths.
- **Turn:** the nine-stage turn drawn on a polar plot. Points can be dragged or typed, the turn can be stepped through one stage at a time, and settings can be saved as profiles.
- **Camera and Results:** the overhead view with the detected pages, gutter and corners; calibration and the setup check; reading page numbers on demand; reviewing and correcting the scans and the PDF.
- **Console:** an 800 × 480 screen with a large stop button.
- **HDMI panel and number pad:** run the machine without a laptop. 0 is STOP from every screen; hold `.` to release; Enter starts and pauses; `+` turns one page; `*` (held) finishes; the arrows, 5 (OK), 7 (back) and 9 (menu) navigate. The menu can home the arm, run the switch test, step through a turn and show diagnostics.

![The Turn view](images/ui-turn.jpg)

![The number pad and the HDMI panel, showing the menu](images/keypad-panel.jpg)

![The switch test on the panel: each switch's port, state and press count](images/panel-switch-test.jpg)

### 7.4 A session

A session cycles: **turn, settle (2 s), capture, read, wait**. The timer starts once the page has landed. When the camera reports something a person must decide (no book, no turn, extra sheets turned, the book out of place, a failed turn, three unsure readings in a row, a Mega restart, a lost link), the session holds and both screens ask the same question. Pause takes effect between turns, because the Mega cannot pause mid-move. Finish saves the PDF to `~/Documents/Scans/<name>.pdf`, never overwriting.

### 7.5 Safety logic

The guiding rule: if the system is not sure of something, it stops and waits for the operator.

- **Stop latch.** The stop sends `!`, which the Mega handles at once (and turns the pump off). The app then latches the stop: nothing moves until someone releases it with two presses. If the arm was moving, the position is in doubt, and the session will not resume until the operator confirms it.
- **One owner.** Only one screen controls the arm at a time; competing requests get HTTP 409. The console may only use a named set of actions. The HDMI panel is view-only except through the keypad.
- **Watchdog.** If no screen (or keypad) has been heard from for 6 s, a session pauses, and a turn in progress stops.
- **Restart on stall** (optional). If θ stalls and the arm drops onto the θ min switch, the app turns the pump off, cancels the turn, clears the alarm, pulls r in to 40 mm (far out, the θ motor cannot lift the arm off the switch), re-homes θ alone and returns to rest. It gives up after 3 stalls in 10 minutes.
- **Park.** Before power-off: pump off, r in to 120 mm, θ to its max, then r out to its max and both motors off. θ never swings with r far out, because at r max it needs more torque than the motor has.
- **Known limit:** the stop is software only. It needs the Jetson, the app and the USB link working, and it does not cut power (cutting the 12 V would let the arm drop).

### 7.6 Testing without hardware

`arm_host.py --fake` simulates the Mega (homing, moves, switches, touch search); `fake_cam.py` simulates the camera, and `--script no_book,extra` makes it report problems. `test_supervisor.py` and `test_keypad.py` cover the stop, the session, the stall restart and the keypad. Run them from `host/arm_host`:

```bash
python3 test_supervisor.py
python3 test_keypad.py
```

---

## 8. The book camera

[`vision/`](../vision) runs on the Jetson as its own process (`bookcam.py serve`, on 127.0.0.1:8001). Only the app talks to it.

### 8.1 Camera

An **Arducam 16 MP** USB camera (Sony IMX298, UVC, USB 2.0). It streams MJPEG at 4656 × 3496, 10 fps. Frames stay as JPEG and are decoded only when used (about 0.3 s each). Detection runs on a 1280 × 960 copy; page crops and page numbers use the full frame (three frames averaged, about 2 s).

- Open it with OpenCV's `CAP_V4L2` backend; the GStreamer backend breaks on the Jetson.
- Autofocus hunts and settles badly on a page, so focus is manual. **Calibrate book** sweeps the focus and locks it, aiming at the bands along the top and bottom of each page where the numbers are, because a curved spread puts its edges at a different depth than its middle.
- Exposure, gain and white balance are locked at calibration through V4L2 controls. Left on auto, the camera darkens the whole scene as soon as the white book is in view.
- The camera is mounted upside down; the live view is turned 180° in software.

![The Camera view on the HDMI panel, with the detected pages outlined](images/panel-camera-view.jpg)

### 8.2 Pipeline

1. **Find the book.** Paper is bright and unsaturated, so an Otsu threshold on V − S (HSV) finds it. The blobs are merged, the outline cut to four corners and each side refit with a robust line fit.
2. **Fit each page.** Letters are found as small dark blobs, each page's text block is its densest span of ink, and the gutter is a robust line through the darkest column of many row bands. From the text block outward, each row is scanned until the clean margin stops (a step in brightness, the stack's stripes or the background). Both pages are the same width, so if they disagree by more than 2% the narrower one is used: a missed edge always lands too far out. The scan steps over thin printed rules when clean paper continues past them.
3. **Read the page numbers.** Candidates are the top three and bottom three text lines of each page; side-margin numbers, numbers in parentheses and list numbers ("21.") are rejected. All candidates from both pages go into one stacked image for a single Tesseract call. A small HOG + kNN digit reader (`digits.py`) reads the same lines, deslanting italic numbers first, and learns the book's own digits as the session confirms them. The spread is decoded jointly: right = left + 1, left even, near the expected page.
4. **Tiny numbers.** At about 7 px tall, blur fuses the digits. `wholenum.py` never splits them: it renders candidate numbers in book-like fonts at the ink's size and blur and correlates the whole picture, scoring left L and right L + 1 together.
5. **Track the turn.** `PageTracker` turns each spread into an event: ok, extra sheets, no turn, backward, unread. Anything other than the expected turn needs a strong reading; a weak contradiction is logged as `suspect` and the expected number kept. An unchanged page image means the page did not turn.
6. **Write the PDF.** Each page is appended to `session.pdf` as an incremental update, so the file is valid after every capture and never rewritten. Each page gets a PDF page label set to its printed number and a footer with the turn and event; problems get red footers. Corrections are stored separately and a corrected PDF is rebuilt from them.

### 8.3 Setup and calibration

The order matters, because calibrating resets the exposure to auto:

1. Light the book evenly from both sides (no window light), on a matte dark background, with the arm clear.
2. **Calibrate book:** learns the book's size, shape and gutter, sweeps the focus and locks the exposure.
3. **Run test exposures** (the setup check, `tune.py`): tries white balances and exposures, keeps the clearest one whose paper does not clip, and writes a pass/warn/fail report on framing, text size (at least 12 px), focus (at most 0.7 px of blur), even light, colour, glare and background.
4. Type the left page showing and press **Read page numbers** to check.

Cold reads (no expected page) are not reliable at this text size, so a session is anchored on the starting page the operator types, or the camera reads it once with the book held still and asks to confirm if unsure.

`python3 bookcam.py selftest` runs five synthetic books (30 captures, including an over-turn, a missed turn and an upside-down book). On the last run it got the position right on 30/30 captures and the event on 29/30 (the miss was flagged `suspect` with the position kept), with corners within 3.2 px.

---

## 9. Building one from scratch

1. **Order and gather the parts** in [`hardware/parts/PARTS_LIST.md`](../hardware/parts/PARTS_LIST.md). We spent $342.42 on purchases; the controllers, drivers, motors and passives came from the course kit and the stockroom.
2. **Print and cut** the parts from [`hardware/cad`](../hardware/cad): print the brackets, mounts, posts, carriage, boom and grabber in PETG; laser-cut the arm plates and the book platform; cut the baseplate.
3. **Assemble the mechanism** (Section 4.7).
4. **Make the shield** from [`hardware/pcb`](../hardware/pcb): order it with plated holes, or mill it and plate the holes (Section 5.8). Test it bare with `firmware/pcb_test_limit_switches`, then fit the drivers and set their current.
5. **Wire it** (Section 5.9). All switches normally closed. Meter every motor's coil pairs.
6. **Set up the Jetson.** Copy the code to it (from the repository root):

   ```bash
   scp -r host/arm_host <user>@192.168.55.1:arm/
   scp vision/*.py <user>@192.168.55.1:vision/
   ```

   Install the keypad's udev rule and the autostart entry ([GUIDE.md](GUIDE.md), section 1), and copy avrdude for flashing from the Jetson (`host/arm_host/README.md`).
7. **Flash the firmware** (Section 6.5). If an axis turns the wrong way, flip `THETA_DIR_INVERT` or `R_DIR_INVERT`; do not swap motor wires.
8. **Start it:** `~/arm/arm_host/start.sh` on the Jetson, then open `http://192.168.55.1:8000`.
9. **Bring up the arm** on the Arm view: run the switch test (tap every switch; each should read pressed, then pass); home both axes; run **Sweep max** and keep θ max at or below the angle where the arm still lifts reliably (140° on ours). Measure your own r max by jogging out from home, then set `TEMP_R_MAX_MM`.
10. **Calibrate the steps** if your gearing differs: command `T 90` and `R 20`, measure the real travel, and set the factors to commanded ÷ measured.
11. **Calibrate the camera** on a real book (Section 8.3).
12. **Tune the turn** on the Turn view with no book, then with a book, using **Step through**. Tick **Use for session turns** when it is reliable, and start a session.

The operating details for each step are in [GUIDE.md](GUIDE.md).

---

## 10. Testing and results

**Bring-up was incremental.** The firmware was built up one step at a time on a breadboard: one motor, two motors, units and calibration, speed, ramps, absolute positions, serial commands, switches and stop-on-switch, then a timer-driven step generator, two axes in one move, the queue and the planner. Each step was checked on the bench before the next (the sketches are in [`archive/breadboard`](../archive/breadboard)). The host was tested against the real firmware compiled for a laptop and run behind a pseudo-terminal before it ever drove the arm.

**On the machine:**

- **Single-page pickup:** almost 100%. With the roller bulging the page first, the cup lifted exactly one sheet in nearly every turn.
- **Turn time:** about 20 s from rest to rest with the demo profile. Most of that is the slow, careful search and sweep and the conservative θ speeds that keep the arm from stalling. All of it is set in software.
- **Positioning:** θ calibrated to 0.9917 of the design value; r matched the design value exactly. Homing on both axes is repeatable, and every switch port passes the switch test.
- **Page reading:** on the self-test, position correct 30/30 and events 29/30. On real frames with about 7 px numbers, told the starting page, the reader confirmed the page 5/5.
- **Fault tests demonstrated:** emergency stop mid-turn (arm stops, pump off, stop stays latched); a limit switch pressed by hand or unplugged mid-move (stops, un-homes, refuses moves); a stall onto the home switch (pump off, turn cancelled, r in, θ re-homed, back to rest); the book moved out of reach (search gives up, pump off, back to rest); extra or missed turns (the camera flags them and the session asks); a Mega reset (it refuses every move until homed).

The videos in [`docs/videos`](videos) show these runs.

[TBD: per-book results (S2), damage counts (S4) and the number of validation turns (S5).]

---

## 11. Problems we hit and how we solved them

Roughly in the order they happened.

### 11.1 Picking up one page

**Problem.** Our first idea was a suction cup on a flat page. A 20 mm cup lifted 15 to 20 pages at once: paper is porous, so the vacuum pulls through the top sheet into the ones below, and the pages of a hardcover book pack tightly.

**Fix.** Bulge the top page first. When the top page was pushed into a hump, the same cup lifted exactly one page. This became the design: a roller presses the page and drags it toward the spine, the top sheet buckles up, and only the buckle reaches the cup.

### 11.2 Grabber iterations

- The first cup was a household suction cup with a hole drilled through it. It worked but was hard to mount, so we moved to threaded-stem silicone cups with spring buffers (15 mm and 20 mm tested; 20 mm used).
- The first roller mount let the roller float on two vertical rods. It bound up. We replaced it with a sprung swing arm, which is simpler and gave an easy place for the touch switch.
- Finding the page by touch rather than by a distance sensor came out of the swing arm: the arm lifting off its stop *is* the contact signal.

### 11.3 The θ motor did not have enough torque

This was the longest-running problem.

**Symptoms.** The arm is heaviest on the θ motor at full reach and close to level. Moving left from the far right end, the motor skipped steps and the arm fell onto the switch. Quick back-and-forth moves between close points also stalled it. The gears stayed meshed, and the arm could back-drive the powered motor, so the torque was simply short.

**What we did, in steps:**

1. **Limited the sweep to 140°.** The switch is at about 154°, but past 140° the motor could not lift the arm reliably.
2. **Gentler defaults, tunable live.** θ top speed 40 → 30 °/s, acceleration 120 → 60 °/s², start speed 5 → 3 °/s, corner speed 10 → 4 °/s. Added the `TUNE` command and a Tuning panel, saved in EEPROM, so limits can change without reflashing.
3. **Slower far out on r.** A θ move with r beyond 145 mm was capped to 50% speed at r max. It still stalled at r 160 mm on the left, so this was tightened to start at 100 mm and fall to 40%, and the firmware now reduces θ's *acceleration* the same way.
4. **A right-hand rest.** θ stalls on the left side, where the arm hangs toward the θ min switch; on the right it holds. So the turn can rest on the right (θ 130°, r 153.5 mm).
5. **Restart on stall.** If the arm drops onto θ min, the app recovers on its own (Section 7.5). The first version re-homed θ with r still far out, and homing failed twice ("switch still pressed after backing off") until r was pulled in first, because far out the motor cannot lift the arm off its switch.
6. **Park** brings r in before swinging θ, then puts r out and turns the motors off.
7. **A fan on the driver.** The θ driver ran hot. We added a fan, then realised the A4988 cannot deliver enough current for this motor and load: the motor is rated 1.5 A, while the A4988 carrier manages only about 1 A per coil without heavy cooling (we ran it at about 1.0 A, a V_ref of 0.8 V). We did not raise the current, and we did not add a counterweight.

**Next time:** a higher-current driver and a larger motor (Section 12), a counterweight on the arm, or a larger gear reduction.

### 11.4 θ moving the wrong way: a bad socket joint

**Symptoms** (30 November to 3 December). After the new grabber was mounted, θ buzzed, failed to home, and sometimes moved opposite to its command, with more + moves to the right than − moves. The `wrong_switch` alarm caught it each time before anything was damaged.

**Diagnosis.** The driver module's DIR pin read 1.31 V, floating, while the Mega's D45 and the socket pad switched cleanly between 0 and 5 V. We first blamed the A4988, swapped drivers and ordered new ones. A known-good driver in the θ socket showed the same faults: power dropping out, working only while pushed into the socket, DIR correct only when a probe was pressed into the socket. Flipping `THETA_DIR_INVERT` changed nothing, because the signal was never reaching the driver.

**Cause and fix.** A broken solder joint on the θ driver socket of the shield. Reflowing it fixed the problem. The lesson: on a socketed driver, check the socket's joints and contact before replacing the driver, and never unplug a driver with the power on (hot-unplugging can destroy an A4988).

### 11.5 The pump relay sometimes stayed on

**Symptoms.** The relay clicked on when the pump was turned on but sometimes did not click off, even though a test script that switched it on and off repeatedly worked. We suspected the firmware's off command not running, or noise from the pump motor resetting the Mega so it held D4 high.

**Cause and fix.** A bad solder joint on the relay circuit. Reflowing it fixed it.

### 11.6 Milling the PCB

We planned to order the shield from a fab house but milled it in-house on the lab's LPKF instead.

- **No plated holes.** Parts soldered only on the bottom never connected to their top-side traces: the driver sockets, JST connectors and relay. We plated the holes with LPKF EasyContac rivets, which needed bigger drills and pads (1.0 mm rivets for header pins). That left **47 traces and vias too close to the new pads**, which had to be rerouted. The transistor moved to a wide-pitch TO-92 footprint, and the barrel jack's slotted pads could not take rivets, so it is soldered from the bottom.
- **No solder mask, 0.2 mm pour clearance.** After assembly, several switch and spare-input nets read as shorted to ground. Solder fillets, rivet flanges and component leads lying on the copper bridged the 0.2 mm gap. We confirmed the netlist was right, then cleared each net one at a time with a meter: wicked oversized joints, scribed out the isolation gaps, lifted leads off the copper, and reflowed joints that looked fine but were not making contact. **Use at least 0.8 mm of pour clearance on an unmasked board.**
- **Wrong transistor.** The stockroom's transistor was a 2N2222A, not the PN2222 in the schematic, so its pin order had to be checked before soldering.
- **Board too big.** Once placed, the parts did not fit over the Mega, so the board was extended past the Mega's double-row header.
- **Bad joints later.** Both the relay fault (11.5) and the θ direction fault (11.4) turned out to be solder joints. Hand-soldered joints on a milled board with rivets are the weakest part of the build: reflow anything suspicious early.

### 11.7 Parts availability and platform constraints

- The stockroom did not have enough DRV8825 drivers, so we switched to A4988s, which limited the θ current (11.3, and Section 12.1). The firmware still supports a DRV8825 in either socket.
- The 9 V buck converter (to run the Mega from 12 V) was designed onto the board but never fitted; the Mega runs from the Jetson's USB.
- Most parts came from the ECE stockroom, and we kept outside orders to a minimum ($342.42).
- The Jetson's old software image meant writing everything in Python 3.6 with only the standard library: no pip, no internet.

### 11.8 Switches and homing

- **Swapped ports and reversed motors.** When moving from the breadboard to the shield both motors turned the wrong way; we inverted both directions in firmware. The `wrong_switch` alarm, added early on, caught swapped switch ports and reversed motors instead of letting the arm drive into a hard stop.
- **Unplugged switches read as pressed**, by design. To run with switches out, we added `SWITCHES OFF` and `SET_HOMED` (place the arm by hand and type its pose).
- **r min took a little over 4 mm to let go** on the pull-off, which tripped the switch-behind check. Moves that leave a pressed switch on purpose (back-off, pull-off, unpark) now skip that check, and the next stage checks the switch let go.
- **Park ended in an alarm.** Parking drives θ to its soft maximum, and on our arm the θ max switch trips first. Parking now treats that switch as the end of the sweep: it clears the alarm and turns the motors off.
- **Homing from park.** With θ resting on the θ max switch, homing raised `wrong_switch` (a switch behind the move must let go within 4°). Homing now first moves 15° toward home with that switch allowed to stay pressed.
- **Lengthened arm.** The arm was extended by about 50 mm late in the build; r max went from 144.6 to 193.5 mm, measured from the new home.

### 11.9 The page search was slow

The touch search originally ran the whole way at the θ start speed (3 °/s) so it could stop dead. We added a fast plain move to a few degrees short of the last touch (kept across restarts) and raised the touch speed cap to 10 °/s and 10 mm/s, which still stops without losing steps.

### 11.10 The camera

- **Resolution.** The first camera, a Logitech C260 at 1280 × 960, gave page numbers about 7 px tall: italic, blurry (fixed focus) and at the edge of what anything can read. We wrote a small digit reader and a whole-number template matcher to read them, then replaced the camera with the 16 MP Arducam.
- **Light.** Window daylight from one side made the left page blue and the right page dim; auto exposure darkened the scene whenever the book was in view. Exposure and white balance are now locked at calibration, and the setup check measures the light and says what to fix.
- **Focus.** The Arducam's autofocus hunts on a page, so focus is manual, swept and locked at calibration on the top and bottom bands, where the numbers are.
- **Page edges.** One textbook's printed side-column rule stopped the edge scan inside the page and cut the page number off the crop. The scan now steps over thin rules when clean paper continues past them, and numbers are read from padded crops.
- **False numbers.** Textbook margins are full of numbers (problem references, "(38)", "21."). Only the top and bottom text lines are read now.
- **Cold reads** are unreliable at this size, so sessions anchor on the starting page.
- **Jetson quirks.** OpenCV's GStreamer backend breaks with this camera (use `CAP_V4L2`); Tesseract 4.0-beta ignores character whitelists and can read upside-down text; a module named `numbers.py` shadows the standard library.

### 11.11 Running on the Jetson

- **Its clock is wrong** (it reads March 2023 and restarts from the same moment at every boot). After a deploy, the HDMI display kept showing old pages, because a file from an earlier boot looked newer than one just copied. The app now fingerprints the web files by name, size and time, and the screens reload when the fingerprint changes.
- **The desktop locks itself** right after auto-login, and the machine has no keyboard. `display.sh` turns the lock off and unlocks the session when it starts and every 50 s.
- **Starting over ssh never returned.** `start.sh` hung, because the launching subshell kept the script's output open. The subshell now `exec`s the program.
- **The serial port** is briefly busy after plugging in, can move between `/dev/ttyACM0` and `ttyACM1`, and opening it resets the Mega. The app reconnects on its own and treats a reset as "not homed".
- **Stopping by name killed the wrong process:** `pkill -f` matched its own ssh shell. Use patterns like `[a]rm_host.py`.
- **The camera's calibration was overwritten** by a test run once; calibration now refuses outlines that run off the frame or are far from a rectangle, and is redone from the Camera view.

### 11.12 The book itself

We expected to need something to hold the page stacks down, because pages near the middle of a book tend to fall over on their own. In practice the stacks stayed down in the V cradle, and no hold-down was needed.

### 11.13 Spine geometry (left experimental)

A page is a flap hinged at the spine, so ideally the grip should travel on a circle around the spine, not around the arm's pivot. We built an optional "sweep around the spine" mode and a **Find spine** routine (two touch searches give a line along the page). A geometry model using the measured roller offset fit three logged touches to 0.1 mm, but it was reverted when a homing fault was blamed on it (that fault was really the socket in 11.4). The plain θ sweep turned pages reliably, so the arc mode stays off by default.

---

## 12. Future improvements

### 12.1 How we ended up on the A4988

The shield was designed around the **DRV8825**: it handles more current than the A4988 (about 1.5 A per coil without a heatsink and up to 2.2 A with good cooling) and goes to 1/32 microstepping. When we came to assemble the board, the stockroom did not have enough DRV8825s, so we fitted **A4988s**, which use the same socket. The firmware sets the microstep pins for either part (`THETA_DRIVER`, `R_DRIVER`), so the switch cost nothing in software.

It cost us in torque. The A4988 carrier manages about 1 A per coil before it needs heavy cooling. We ran θ at about 1.0 A (V_ref 0.8 V), two thirds of the 17HE15-1504S's rated 1.5 A, so the motor gave roughly two thirds of its rated 0.42 N·m holding torque. Most of the problems in Section 11.3 come from that: steps skipped near full reach, the 140° sweep limit, the gentle speed and acceleration, the speed cap far out on r, and the stall recovery. The fan we added kept the driver cool, but by then it was clear that the driver could not give the motor more current, and that more torque needed different parts. The socket fault in Section 11.4 also looked like a driver failure at first, and we swapped A4988s before finding the bad joint.

### 12.2 TMC drivers and no limit switches

Next time we would use Trinamic drivers, such as the **TMC2209** (about 2 A RMS) for r, and the **TMC5160** for a larger θ motor, which drives external MOSFETs and can supply several amps. They would bring four things:

- **Current set in software.** Over UART or SPI, the Mega (or the Tuning panel) could set run and hold current, instead of turning a V_ref pot with a meter. Hold current could drop when the arm rests, and rise only for the hard part of the sweep.
- **Sensorless homing (StallGuard).** The driver measures the motor's back-EMF and flags a stall. Homing becomes "drive slowly into the end stop until the driver reports a stall", so the **θ min, θ max and r min switches, their wiring and their printed posts can go.** That also removes a whole class of faults we spent time on: swapped switch ports, unplugged switches reading as pressed, the `wrong_switch` and pull-off checks, and parking on the θ max switch (Section 11.8).
- **Stall detection while moving.** Today the app only learns that θ stalled when the arm falls onto a switch. With StallGuard the firmware would know the instant a step was lost, stop, and recover before the arm drops.
- **Quieter, smoother motion** (StealthChop and fine microstepping), and CoolStep, which lowers current when the load is light so the motors and driver run cooler.

StallGuard needs tuning: it works best in a band of speeds, and the threshold depends on the load, which on θ changes with r. We would tune it per axis and keep the touch switch on the grabber, which senses the page and is not a limit switch. A board revision is needed: the TMC modules use different configuration pins, and the UART or SPI lines and the DIAG (stall) outputs need routing to the Mega.

### 12.3 A NEMA 23 motor for θ

The θ joint carries the whole arm at up to 193.5 mm reach. The NEMA 17 we used holds 0.42 N·m at 1.5 A. A **NEMA 23** of similar length gives about 1 to 2 N·m, three to five times more, at 2.8 to 4 A per coil. Through the 13:96 gears that margin would let θ use its full sweep to the switch at about 154°, run faster, and accelerate harder, which is where most of the 20 s turn goes. It needs:

- A driver that can supply that current: a TMC5160 (above), or an external driver such as a DM542.
- A 24 V supply for faster stepping (the motor's inductance limits speed at 12 V), with the Mega and logic still powered separately.
- A new motor mount and a check of the 13T pinion's bore (NEMA 23 shafts are 6.35 or 8 mm, not 5 mm).

A **closed-loop stepper** (a NEMA 23 with a built-in encoder) or an encoder on the θ pivot would go further: the controller corrects lost steps itself, and the app always knows the true angle.

### 12.4 Other improvements

- **A hardware emergency stop** that cuts motor power, with a brake or counterweight (or a gas spring) so the arm cannot drop when it does. Today the stop is software only.
- **A fabbed board** with plated holes and a solder mask. Most of our electrical faults (Sections 11.4 to 11.6) were joints on the milled board.
- **Run the Mega from the 12 V supply** through the buck converter already on the board, so it no longer depends on the Jetson's USB for power.
- **A faster turn.** Most of the 20 s is the page search and the conservative θ limits. With more torque the search could start just above the last touch and run at full speed.
- **Grip confirmation.** The touch switch proves contact, not grip. A pressure sensor on the vacuum line would catch a missed grab before the sweep, not after.
- **Store the touch height with each capture**, and treat a sudden jump as a warning that two pages, or none, were turned.
- **The spine arc mode** (Section 11.13), finished and tested, so the grip follows the page's own hinge and pulls less on the binding.
- **An updated Jetson image** with a current Python, so the host could use pip packages (pyserial, a web framework, a test runner) instead of only the standard library.
- **An enclosure and cable management** for the electronics bay, with strain relief on the motor and switch cables.

---

## 13. Repository map

| Path | What is in it |
|---|---|
| `firmware/j_mega` | The Mega firmware |
| `firmware/pcb_test_limit_switches` | Test sketch for a bare shield |
| `host/arm_host` | The Jetson app, web pages, scripts and tests |
| `vision` | The book camera |
| `hardware/cad` | Fusion 360 and STEP models, drawings |
| `hardware/pcb` | KiCad project, schematic PDF, fabrication files, design notes |
| `hardware/parts` | Parts list and the course purchasing sheet |
| `docs` | This report, the operating guide, the architecture, keypad labels, images |
| `report` | The course report and the demo plan |
| `archive` | Breadboard sketches, early plans, PCB autosaves, third-party references |

---

## 14. Acknowledgments and references

We thank Professor Miroslav Pajic and our TAs, Jiwoo Kim and Visrut Sudhakar, for their guidance and feedback throughout the project, and Chris Bingham in the Duke ECE stockroom, who supplied most of our parts.

- Arduino, *Arduino Mega 2560 Rev3*. https://docs.arduino.cc/hardware/mega-2560/
- Seeed Studio, *Getting started with reComputer J1010*. https://wiki.seeedstudio.com/reComputer_J1010_with_Jetson_getting_start/
- Allegro MicroSystems, *A4988 DMOS Microstepping Driver with Translator and Overcurrent Protection*, datasheet.
- Pololu, *A4988 Stepper Motor Driver Carrier*. https://www.pololu.com/product/1182
- goBILDA. https://www.gobilda.com
- KiCad EDA. https://www.kicad.org
- OpenCV. https://opencv.org
- Tesseract OCR. https://github.com/tesseract-ocr/tesseract
- A. Zingl, *A Rasterizing Algorithm for Drawing Curves*, Technikum-Wien, 2016.
