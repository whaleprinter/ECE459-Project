# Page turner guide

How to install, start, set up, calibrate and run the page turner, and how to define the arm's page-turn toolpath.

Two programs run on the Jetson:

| Program | Job | Address |
|---|---|---|
| `host/arm_host/arm_host.py ui` | Owns the serial port to the Mega, runs the session, serves the app | http://192.168.55.1:8000 |
| `Testing/jetson_vision/bookcam.py serve` | Camera, page reading, PDFs | http://127.0.0.1:8001, on the Jetson only (the app talks to it; you don't need to open it) |

They stay separate so a slow page read can never delay the stop.

| Screen | Address |
|---|---|
| Main screen | http://192.168.55.1:8000 |
| Console screen | http://192.168.55.1:8000/console, or **Pop out console** on the main screen |
| The machine's own display | The console, view only, on the Jetson's HDMI screen (below) |

More detail lives in `host/arm_host/README.md` (arm host) and `Testing/jetson_vision/README.md` (how the page reading works).

**Not built yet.** Read this before relying on the machine:

- There is no page-turn motion until you write one (section 8). Until then a session runs by hand.
- The firmware has no pump, valve or contact-switch support, so the arm cannot grip a page yet.
- The emergency stop is software only (section 7).

---

## 1. Start it

Everything below assumes the Jetson is on and connected to the Mac by the USB-C cable.

From the Mac:

```bash
ssh lalitha@192.168.55.1 '~/arm/arm_host/start.sh'
```

Then open http://192.168.55.1:8000.

`start.sh` is safe to run again: it leaves anything already running alone. If it has to start the app, the Mega resets and the arm needs setting up again (section 3).

To stop both programs:

```bash
ssh lalitha@192.168.55.1 '~/arm/arm_host/stop.sh'
```

`stop.sh` does not stop the arm. Moves already queued on the Mega keep running after the app exits, so use the emergency stop first if the arm is moving.

To read the logs:

```bash
ssh lalitha@192.168.55.1 'tail -n 40 ~/arm/arm_ui.log; tail -n 20 ~/vision/serve.log'
```

### The display on the machine

The HDMI screen on the Jetson shows the console in view-only mode (http://127.0.0.1:8000/console?display): status, pages, countdown, the cycle step, and whether the stop is on. It is not a touchscreen, so it has no buttons, and its stop block says to stop from the main screen. The app refuses every command from it.

It doesn't count as a screen that's watching. If the main screen goes away during a session, the session still pauses, even with the display up.

To start it (it waits for the app) or take it off the screen:

```bash
ssh lalitha@192.168.55.1 '~/arm/arm_host/display.sh'
```

```bash
ssh lalitha@192.168.55.1 '~/arm/arm_host/display.sh stop'
```

It does not start by itself after a reboot unless you choose to make it, by adding it to the desktop's startup programs:

```bash
ssh lalitha@192.168.55.1 'mkdir -p ~/.config/autostart && cp ~/arm/arm_host/page-turner-display.desktop ~/.config/autostart/'
```

To undo that:

```bash
ssh lalitha@192.168.55.1 'rm ~/.config/autostart/page-turner-display.desktop'
```

- **The screen lock:** while the display runs, it keeps the screen from blanking and locking. It can't unlock a screen that is already locked: use a keyboard at the Jetson.
- **Size:** it is scaled for the 1024 x 768 screen. Change it with `PAGE_TURNER_DISPLAY_SCALE` (default 1.25).
- **Logs:** `~/arm/display.log`.

### Addresses

The app listens on `192.168.55.1` (the USB link to the Mac) and `127.0.0.1` (the display on the Jetson). If one isn't there when it starts, for example with the Mac unplugged, it skips it and keeps the other. The camera listens on `127.0.0.1` only. `PAGE_TURNER_HOST` replaces the app's list:

```bash
ssh lalitha@192.168.55.1 'PAGE_TURNER_HOST=127.0.0.1 ~/arm/arm_host/start.sh'
```

There is no password on the app, so the addresses it listens on are its only protection. Don't use `0.0.0.0` on a shared network.

---

## 2. Install or update the code

The Jetson has Python 3.6 and needs nothing installed. Run these on the Mac, from the repository root.

```bash
scp Testing/jetson_vision/*.py lalitha@192.168.55.1:vision/
```

```bash
scp -r host/arm_host/*.py host/arm_host/*.sh host/arm_host/*.desktop host/arm_host/README.md host/arm_host/web lalitha@192.168.55.1:arm/arm_host/
```

Copying changes nothing until the programs restart:

```bash
ssh lalitha@192.168.55.1 '~/arm/arm_host/stop.sh'
```

```bash
ssh lalitha@192.168.55.1 '~/arm/arm_host/start.sh'
```

### Flashing the Mega

Build on the Mac, then flash from the Jetson. `flash_mega.sh` stops the app, flashes, and starts the app again. It does not restart the book camera, which keeps running.

```bash
"/Applications/Arduino IDE.app/Contents/Resources/app/lib/backend/resources/arduino-cli" compile --fqbn arduino:avr:mega --output-dir /tmp/j_mega_hex firmware/j_mega
```

```bash
scp /tmp/j_mega_hex/j_mega.ino.hex lalitha@192.168.55.1:arm/arm_host/
```

```bash
ssh lalitha@192.168.55.1 'cd ~/arm/arm_host && ./flash_mega.sh j_mega.ino.hex'
```

### Try it with no hardware

From `host/arm_host` on the Mac. `fake_cam.py` stands in for the camera and `--fake` for the Mega.

```bash
python3 fake_cam.py --port 8011 --script no_book,extra &
```

```bash
python3 -u arm_host.py --fake ui --host 127.0.0.1 --http-port 8010 --cam http://127.0.0.1:8011
```

Open http://127.0.0.1:8010. The rules for the stop and the session have their own tests:

```bash
python3 test_supervisor.py
```

---

## 3. Set up the arm

Do this whenever the Mega has reset: after a power cycle, a flash, or a restart of the app. The Mega forgets where it is every time, and refuses to move an unhomed axis. All of this is on the **Arm** view.

### With the limit switches fitted (the current state)

The switches plug into the Mega Shield: θ min J202, θ max J203, r min J302, and the touch switch on the boom J303. [ARCHITECTURE.md](ARCHITECTURE.md) has the pin map.

1. Under **Switch test**, tap each switch by hand and check that it shows Pressed, then passes. Nothing moves. Do this after any rewiring.
2. Press **Both** under **Home**. r goes in to its switch first, then θ goes to its left switch. Each backs off, touches again slowly and ends 4 mm or 2° off its switch.
3. Once after homing, and whenever the switches move, press **Sweep max**. If it reports more than 140°, set **θ maximum** back to 140: that is the highest angle that lifts reliably.

r has no switch at its outer end. Only the soft limit (r max in the Mega's config) stops it there.

### With switches unplugged

An unplugged switch reads as pressed, so homing can't work.

1. Press **Switches off** twice. The Mega ignores the limit switches until it resets.
2. Move the arm by hand to a pose you can measure. r is the distance from where the r min switch trips.
3. Under **By hand**, type where θ and r are now.
4. Press **Set as homed** twice. Nothing moves.

With the switches off, only the soft limits protect θ and r, and they are only right if the pose you typed is right.

### Tuning

Current limits: θ 2 to 140°, r 0 to 144.59 mm. Top speeds: 30°/s and 40 mm/s. If θ stalls, lower its accel and corner values under **Tuning** and press **Save**. Values are saved on the Mega. **Code values** goes back to the defaults.

---

## 4. Calibrate the camera and book

Do this on the **Camera** view. Pause or finish any session first: calibration is refused while one runs.

**Calibrate again** whenever the camera, the cradle, the book or the light changes. Locked settings belong to the light they were tuned under. If a lamp goes off, frames go dark and the book is not found.

**The order matters.** Calibrating resets the exposure to auto, so run the setup check after it, never before.

1. **Set the scene.** Lamp on, book open and flat, whole spread in view, arm parked clear. A dim room gives a bad calibration. Even light from both sides on a matte dark background works best.
2. **Aim and focus.** Use the live view with **Show overlay** on. Green marks the page block and red the gutter and corners. The C260 has fixed focus. The book should fill as much of the frame as it can, because page numbers are only about 7 px tall.
3. **Press Calibrate book.** Leave **Orientation** on Auto unless the book really is upside down in the frame. Fill in **Spread width, mm** if you want PDF pages at true size. The camera settles on auto exposure and locks it, and the book's size, shape and search area are learned. A later frame that differs by more than 30%, such as with the arm in view, is rejected.
4. **Press Run test exposures.** Keep **Use the best settings** ticked. Add a note such as "black felt, two lamps" so runs can be told apart. It takes about a minute and the live view pauses. This replaces auto's exposure with the clearest one that doesn't clip the paper.
5. **Read the report** (**Last report**). Each check says pass, warn or fail and what to do. The ones that matter most:

   | Check | Wants | If it fails |
   |---|---|---|
   | Book fills the frame | at least 50% | Move the camera closer |
   | Text size | at least 12 px | Camera closer, or a higher-resolution camera |
   | Focus | at most 0.7 px blur | Refocus or steady the mount |
   | Light, left vs right | at least 85% | Light both sides evenly |
   | Light colour | under 6 | Avoid mixing daylight and lamp light |
   | Glare | under 0.2% | Move or diffuse the light |

6. **Retake the background (optional).** Take the book out of view and press **Background, no book**. It is only used when taken at the same exposure as the book, so changing the exposure in step 4 turns the old one off.
7. **Check it.** Put the book back, type the left page showing into **Expected left p.**, and press **Read page numbers**.

The first session on a new setup also spends about 25 s building the digit reader's font set, once.

---

## 5. Run a session

On the **Run** view, or from the console.

1. Open the book. Type the **Name**, **Starting p.** and, if you know it, **Last p.** The starting page anchors the whole count: with numbers this small, a wrong start is rarely corrected on its own. On the console, set it with the −10 to +10 buttons.
2. Set **Seconds a page** and **Sheets** (per turn). Untick **Timer on** to turn only with **Next page**.
3. Press **Start**. The first capture records the starting spread.

Each cycle is turn, settle, capture, read, then wait. The timer starts once the page has landed, so you can begin reading during the capture.

**By hand or by arm.** With no `turn_path.csv`, the Run view shows "By hand": turn the page yourself and press **Next page**, which means "I turned it, capture now". The timer only reminds you. With a `turn_path.csv`, the arm turns the page when the timer ends or when you press **Next page**.

**Pause** takes effect after the current turn and capture, because the Mega cannot pause a move. If you turn pages by hand while paused, type how many into **Sheets turned by hand** before **Resume**, so the count stays right.

**Finish** ends the session. A session does not survive restarting the app, but everything scanned stays under Results.

**If no screen is watching** for 6 s, the session pauses. If the arm is mid-turn, it stops.

### When it needs you

The session holds, and both screens ask the same question:

| It says | What happened | What to do |
|---|---|---|
| The camera cannot find the book | Nothing was saved | Clear the view or fix the light, then **Capture again**. If the light changed, recalibrate |
| The page did not turn | Same page showing; not added twice | **Try the turn again**, or turn it and press **I turned it by hand** |
| The turn did not finish | The toolpath failed or stopped; no capture was taken | Check the page and that nothing is caught, then retry |
| Extra sheets turned | Pages were skipped, and it names them | **Leave the gap**, or **Hold here** and turn back by hand |
| The book is not where it should be | It went back, or turned too few | **Carry on**, or hold and fix it |
| Page numbers are not being read | Three unsure readings in a row | Check the number on the book, and correct it later under Results |
| The Mega restarted | It no longer knows where the arm is | Set the arm up again (section 3), then confirm the position |
| Lost contact with the arm | The stop cannot reach it | Keep clear. Up to 31 queued moves may still run |

---

## 6. See and correct results

On the **Results** view, pick a session and a page. A question mark means the number was assumed, not read.

- **Save correction** records the printed page number. It goes in `corrections.json`, keyed by PDF page.
- **Rescan this page** takes a new picture. Open the book at that page first.
- **Rebuild corrected PDF** writes a new `session_corrected.pdf`. The running `session.pdf` is never rewritten.
- **Make searchable PDF** runs OCR over every page, which takes a few seconds a page.

Sessions are in `~/vision/sessions/<name>/` on the Jetson. To copy one to the Mac:

```bash
scp -r lalitha@192.168.55.1:vision/sessions/NAME .
```

Disk is limited: about 1.2 GB free at last check, at about 0.4 MB a capture. The Jetson's clock is also wrong (it reads March 2023), so log and PDF times are off until it is set.

---

## 7. The emergency stop

It sits in the same place on every view, and fills the console's right side.

**What it does.** It sends `!` to the Mega, which cuts step pulses at once and empties its queue. The app then refuses every move until the stop is released.

**What it does not do.** It does not cut power. It needs the Jetson, the app and the USB link all working. The Mega has no enable pin, so the motors stay powered and hold weakly: the arm has been back-driven before. Cutting 12 V would let the arm drop. A hardware stop needs its own design for that.

**To recover:**

1. Check that nothing is caught.
2. Press **Release stop** twice, on either screen.
3. If the arm was moving, the position is in doubt, because a hard stop can lose steps. Compare the arm with its readout under **Arm**. If it is off, set it again (section 3).
4. Press **The position is right** on the Run view, then **Resume**.

---

## 8. Define a toolpath

A page turn is the toolpath in `turn_path.csv`, next to `arm_host.py` on the Jetson (`~/arm/arm_host/turn_path.csv`). If the file exists, the arm turns pages. If it doesn't, the session runs by hand.

### How the arm moves

The arm rotates about the book's spine line and swings up and over the book, so θ and r together set both where the tool is across the book and how high it is. r moves the carriage along the arm.

| Coordinate | Meaning | Limits |
|---|---|---|
| θ | Degrees from the left switch. Positive sweeps left to right | 2 to 140 |
| r | Millimetres along the arm, from the center of the carriage's travel | 0 to 144.59 |
| feed | Percent of top speed for this move, optional | 1 to 100 |

θ = 0 is the left switch, not horizontal. Sweep max put the machine's center line at θ = 76.94, so straight up is near there, if the switches really are symmetric. Don't calculate heights from these numbers: teach the poses instead.

### File format

One point per line. Blank lines are skipped and `#` starts a comment.

```text
# theta_deg, r_mm, feed_percent (feed is optional)
100,  20,  40
100,  60,  20
```

`T 100 R 60 F 20` works as a line too, and any part left out keeps the previous point's value.

The arm goes from point to point moving θ and r together at steady rates (a straight line in θ and r, which curves in space). It does not move in a straight line between two points unless you add points along the way.

### Teach the poses

The safe way is to find each pose with the arm itself, with no book in the machine at first.

1. Set the arm up (section 3). Finish any session.
2. On the **Arm** view, set **Feed** low and jog to the first pose with the θ and r buttons. Write down θ and r from the **Mega** panel.
3. Repeat for each pose. A turn will need at least:

   | Pose | What it is |
   |---|---|
   | PARK | Where the arm waits. It must be fully out of the camera's view |
   | ABOVE | Over the right page, clear of it |
   | TOUCH | Tool on the top right page, about 60% of the way from spine to edge |
   | RELEASE | Page carried over past vertical, about 105° of its swing, where it lets go |
   | EXIT | Tool pulled out past the page's free edge so the page falls left |

4. Write them in order into `turn_path.csv`. **Start and end at PARK.**

An example of the shape only. These numbers are made up, so **do not run them**:

```text
# Page turn. Start and end at PARK.
# PARK
130,  10,  50
# ABOVE
120,  70,  50
# TOUCH, slowly
126,  70,  10
# carry the page over to RELEASE
60,   70,  30
# EXIT: pull the tool past the page's edge
60,   10,  30
# back to PARK
130,  10,  50
```

Put a feed on every line, so a path never inherits a speed from whatever ran before it. A move takes at least the larger of Δθ / 30 and Δr / 40 seconds at 100%. Use as few points as you can: θ has stalled on dense paths.

### Test it

1. In the **Points** box on the Arm view, paste the points as `theta,r` (no feed column, and no comments after the numbers), and press **Apply text**. Anything out of reach is refused, and the drawing shows the path.
2. Untick **Straight lines in X/Y**, so what you see is what the file will do. With it ticked, Run path adds points to straighten each line, and the file does not.
3. Set **Feed** to 20% or lower, keep a hand on the emergency stop, and press **Run path**. Do this with no book first.
4. Check that the arm ends at PARK, clear of the view on the Camera view.

The drawing can also make a path for you: draw it, then **Download .csv**. That file holds the straightened points, so it does what Run path did, except that it has no feed column.

### Install it

```bash
scp turn_path.csv lalitha@192.168.55.1:arm/arm_host/turn_path.csv
```

No restart is needed. The file is checked when a session starts and read again for every turn, so a change takes effect on the next turn. Don't add or remove the file during a session, because that switches between arm and hand mode. To go back to turning by hand:

```bash
ssh lalitha@192.168.55.1 'mv ~/arm/arm_host/turn_path.csv ~/arm/arm_host/turn_path.off'
```

The Run view's **Turns** line shows which mode is active. The arm must be homed before a session can start in arm mode.

### What a toolpath can't do yet

- **It cannot grip.** The firmware has no output for a pump or valve, so a path can move the tool but not lift a page.
- **It cannot sense the page.** TOUCH is a fixed pose, and the app doesn't know whether the tool arrived.
- **It cannot follow the book.** As pages turn, the right stack gets lower and the left stack higher, so a fixed TOUCH drifts. Section 9 is the plan for that.
- **It does not check a turn itself.** Only the camera does, afterwards, and a missed over-turn is possible.

---

## 9. Adaptive book height (planned)

None of this is built. This section records the design so it can be added without reworking the app.

**The idea.** A limit switch on the suction arm closes when the tool touches the page. Instead of going to a fixed TOUCH pose, the arm descends slowly until the switch trips. The pose where it tripped is the current height of the page stack.

**Why it's needed.** A fixed path only suits one stack height. The spec's books are 0.5 to 2 in thick, and the height of the top right page changes with every turn.

### What has to change

1. **Wiring.** A spare Mega input, normally closed to ground with the pull-up on, like the θ switches, so a broken wire reads as pressed. It is fitted: the touch switch on the boom, on the shield's J303 port (D48). The firmware reports it but does not act on it yet. Measure how far the switch travels before the tool is fully pressed, because that sets the allowed overtravel.

2. **Firmware (`j_mega`).** Add a guarded move: run toward a target, and stop if the switch trips.
   - Report `contact theta=<deg> r=<mm>` on a trip, or `nocontact` if the target is reached first.
   - Descend at or below the start speed (`theta_start`, 3°/s), so the arm can stop at once without losing steps.
   - Check the switch often, about every 1 ms. `SYSTEM_PLAN.md` section 3.3 describes the same guard for the older protocol.
   - Empty the queue on a trip, so nothing queued after the descent runs.

3. **Host (`arm_host.py`).** Add `MegaLink.guarded_move()`, which waits for the new reply. Parse the `contact` lines in `_read_loop`.

4. **Toolpath format.** Split the path around the descent, so what follows can be placed relative to where the tool actually touched. One possible form:

   ```text
   # before the page is touched: fixed points
   130, 10, 50
   120, 70, 50
   GUARD 135, 70, 5          # descend to here at most
   @ 0, 0, 10                # after contact: offsets from the touch pose
   @ -66, 0, 30
   ```

   `read_path_file()` rejects unknown lines today, so an old app refuses a new file rather than misreading it.

5. **Turn logic (`supervisor.py`).** `Supervisor._turn()` is the one place a turn runs. It would run the part before the descent, the guarded move, and then the rest from the touch pose. Add a `no_contact` case to `attention()`, with the message that the tool reached its limit without touching a page, so no page was gripped and nothing was captured.

6. **Use the measurement.** Keep the last touch pose in the session state and start each descent just above where the next one is expected. That keeps the slow part short. A sudden jump in touch height is also a useful warning that the book moved or two sheets turned. Show the height on the Run view and record it in each capture's log.

### Limits to keep in mind

- The switch proves touch, not grip. A failed grab still only shows up afterwards.
- The switch gives the height at one point only. Page curl near the gutter differs.
- On this arm, descending moves the tool sideways as well, because θ swings an arc. The touch point shifts slightly across the page as the stack changes, so check that it stays on the page for thin and thick books.
- Add a hard limit below the expected stack, so a missed switch can't drive the tool into the book.

---

## 10. Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| The page won't open | Check the cable and `ping 192.168.55.1`, then run `start.sh` |
| The HDMI screen shows the login screen | The desktop locked before the display started. Unlock it with a keyboard at the Jetson |
| The HDMI screen shows the desktop | The app isn't running (the display waits for it), or the display is off: run `display.sh` |
| "The camera is not answering" | It takes several seconds after starting. If it stays, read `~/vision/serve.log`. Only one program can hold the camera |
| Live view is black or very dark | The light changed since calibrating, so recalibrate (section 4) |
| Every capture says the book isn't found | The book moved, or the arm is in view. Check the overlay, then recalibrate |
| Numbers are mostly unread | They are only about 7 px tall. Give the right starting page, improve the light, or move the camera closer |
| A move is refused with "the session owns the arm" | Pause the session first |
| A move is refused with "another request just took the arm" | Two presses landed within 0.4 s. Press again |
| Every move is refused with "not homed" | The Mega reset. Set it up again (section 3) |
| "Busy" port on connect | The port is briefly busy after plugging in, so wait a few seconds. It can move between `/dev/ttyACM0` and `/dev/ttyACM1` |
| θ clicks or stalls | Lower θ accel and corner under Tuning, and use fewer points. Then check the position, because steps may be lost |
| Flashing fails on a busy port | `flash_mega.sh` looks for `arm_host.py ui`. Don't rename that process |

---

## 11. Versions and rolling back

| Name | What it is |
|---|---|
| `separate-pages-final` (tag) | The last version with two separate pages, exactly as it ran on the Jetson on 2026-11-04 |
| `separate-pages` (branch) | The same version, to continue from if you ever want to |
| `jetson-motion` (branch) | The unified app |

The Jetson also keeps the old code in `~/backup_pre_console`.

To see what changed:

```bash
git diff separate-pages-final jetson-motion --stat
```

### Go back to the separate pages

Run these on the Mac, from the repository root. Your other work stays safe in git as long as it is committed.

```bash
ssh lalitha@192.168.55.1 '~/arm/arm_host/stop.sh'
```

```bash
git switch separate-pages
```

```bash
scp Testing/jetson_vision/*.py lalitha@192.168.55.1:vision/
```

```bash
scp host/arm_host/arm_host.py host/arm_host/index.html host/arm_host/README.md host/arm_host/flash_mega.sh lalitha@192.168.55.1:arm/arm_host/
```

```bash
ssh lalitha@192.168.55.1 'cd ~/vision && (setsid nohup python3 -u bookcam.py serve > ~/vision/serve.log 2>&1 < /dev/null &)'
```

```bash
ssh lalitha@192.168.55.1 'cd ~/arm/arm_host && (setsid nohup python3 -u arm_host.py ui > ~/arm/arm_ui.log 2>&1 < /dev/null &)'
```

The arm page is then at http://192.168.55.1:8000 and the camera page at http://192.168.55.1:8001. `start.sh` and `stop.sh` stay on the Jetson. `stop.sh` still works, but don't use `start.sh` with the old version: it starts the old camera page on 127.0.0.1 only, where the Mac can't reach it. Use the two start commands above. Take the display off first (`display.sh stop`), because the old version has no view-only mode. The new files left there are simply unused.

### Come back to the unified app

```bash
git switch jetson-motion
```

Then follow section 2.

Instrument Serif, in `host/arm_host/web/`, is under the SIL Open Font License.
