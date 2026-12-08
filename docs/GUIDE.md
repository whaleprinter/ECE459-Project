# Page turner guide

How to install, start, set up, calibrate and run the page turner, and how to define the arm's page-turn toolpath.

Two programs run on the Jetson:

| Program | Job | Address |
|---|---|---|
| `host/arm_host/arm_host.py ui` | Owns the serial port to the Mega, runs the session, serves the app | http://192.168.55.1:8000 |
| `vision/bookcam.py serve` | Camera, page reading, PDFs | http://127.0.0.1:8001, on the Jetson only (the app talks to it; you don't need to open it) |

They stay separate so a slow page read can never delay the stop.

| Screen | Address |
|---|---|
| Main screen | http://192.168.55.1:8000 |
| Console screen | http://192.168.55.1:8000/console, or **Pop out console** on the main screen |
| The machine's own display | The console, view only, on the Jetson's HDMI screen (below) |

More detail lives in `host/arm_host/README.md` (arm host) and `vision/README.md` (how the page reading works).

**Read this before relying on the machine:**

- Until you tick **Use for session turns** (section 8), a session runs by hand.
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

### At boot

The page turner starts by itself when the Jetson boots: the camera, the app, the keypad reader and the display. The Jetson logs `lalitha` in automatically at power-on, and a desktop startup entry (`page-turner.desktop`, in `~/.config/autostart`) then runs `autostart.sh`, which runs `start.sh`. Each boot is logged in `~/arm/autostart.log`. After a boot, the arm still needs homing (section 3); the keypad's Machine screen can do it.

To install the entry again, for example on a new Jetson:

```bash
ssh lalitha@192.168.55.1 'mkdir -p ~/.config/autostart && cp ~/arm/arm_host/page-turner.desktop ~/.config/autostart/'
```

To stop it starting at boot:

```bash
ssh lalitha@192.168.55.1 'rm ~/.config/autostart/page-turner.desktop'
```

It needs the automatic login (already on in `/etc/gdm3/custom.conf`). Without it, nothing starts until someone logs in at the screen.

To stop both programs:

```bash
ssh lalitha@192.168.55.1 '~/arm/arm_host/stop.sh'
```

`stop.sh` does not stop the arm. Moves already queued on the Mega keep running after the app exits, so use the emergency stop first if the arm is moving.

To read the logs:

```bash
ssh lalitha@192.168.55.1 'tail -n 40 ~/arm/arm_ui.log; tail -n 20 ~/vision/serve.log'
```

### The display and the number pad on the machine

The HDMI screen on the Jetson shows the keypad panel (http://127.0.0.1:8000/panel), and the USB number pad drives it. Together they run the machine without the Mac: home it, check its switches and its health, then run a session (start, pause, next page, finish, answer the questions a session asks), with the emergency stop on key 0 throughout. Tuning, the page-turn settings, the camera calibration and raw commands stay on the main screen.

**The keys.** Print the labels in `docs/keypad-labels.html` (open it in a browser, pick the size of your key tops, print at 100%):

| Key | Label | Does |
|---|---|---|
| 0 (wide) | STOP | Emergency stop, one press, from any screen |
| . | RELEASE | Hold 2 s to release the stop |
| Enter (tall) | START / PAUSE | Start (opens the session settings first, press it again to start), pause, resume |
| + (tall) | NEXT PAGE | Turn the page now. In a session it follows the session's Turns setting; with no session the arm turns one page (nothing is captured) |
| − | TIMER | Timer on or off |
| * | FINISH | Hold 2 s to finish the session |
| / | HELP | The key map, on screen |
| 8 2 4 6 | arrows | Move, change values. Holding left or right on a page number moves it by 10 |
| 5 | OK | Select, confirm |
| 7 / 9 | BACK / MENU | |
| 1 / 3 | CAMERA / TURNS | Live camera view, recent turns |

The bar along the bottom of the screen always shows the keys that do something right now. Num Lock is ignored: both kinds of code a keypad can send work.

**Typing a number.** On any number setting (starting page, last page, seconds a page, sheets, sheets turned by hand, and the page-turn settings), press Enter (or OK). The keypad becomes a plain number pad: the digit keys type, `.` adds a decimal point, `−` a minus sign where one is allowed, `/` deletes the last digit and `*` cancels. Enter again saves it and the keys go back to their usual jobs. A value out of range is refused and you type it again. After the starting page, the cursor moves to Start the session, so starting is Enter, Enter, the page, Enter, Enter. Type 0 to let the camera read the starting page. Holding FINISH shows where the PDF was saved.

**While typing, 0 is a digit, not STOP.** So typing is refused while anything moves, and it ends by itself the moment the arm starts moving (a timed turn, say), making 0 STOP again. The STOP block on the screen says when 0 is a digit.

**The screens.** Status (the home screen) and, from MENU (9):

- **Session settings:** starting page, last page, seconds a page, sheets each turn, timer; while paused also sheets turned by hand.
- **Machine:** home both axes, r only or θ only (the motors are switched on first), go to rest, park then motors off, motors on or off, clear the alarm. Anything that moves the arm, or turns the motors off (the arm may drop), takes OK twice: the first OK says what will happen, the second within 4 s does it, and any other key cancels. A move runs in the background with a line saying so; STOP (0) stops it. Each action goes through the same check as the main screen's buttons, so it is refused while the stop is on, a session runs or the arm is moving.
- **Page turn, step by step:** before a turn, start one that waits before each of its nine stages (lift, over to the search start, search down for the page, bulge, pump on, sweep, pump off, r out, down to rest), or turn without stopping; both take OK twice. Below them is every page-turn setting, grouped by stage: left and right change it (holding moves faster), OK flips an on/off one, and each change saves at once, as on the main screen's Turn page. During a turn: the stages, marked done, running or next, and three actions: run the next stage, run the rest without stopping, or abort (pump off, r out, back to rest). STOP (0) stops it at once.
- **Switch test:** each switch's connector and pin, whether it is pressed now, and how many times it was tapped; a switch passes once it has been pressed and released. Nothing moves. OK clears the counts.
- **Diagnostics:** the link to the Mega (port, state, position, motors, pump, alarm, switches, replies, firmware, last event), the session, the camera, the keypad, the Jetson's health and the last log lines. Up and down scroll.
- **Camera, Recent turns, Display** (light or dark, camera on the status screen) and **Key test** (press a key to see its name and job; BACK leaves, STOP still stops). Three things cover the screen when they happen, in this order: the stop, the position check after a stop mid-move (press OK if the readout matches the arm), and a question from the session (up and down to choose, OK to answer).

**How it works.** `keypad.py` reads the keypad, takes it for itself so its keys never type into the desktop, and sends each key to the app. The app (`keypad_ui.py`) decides what each key does and keeps the screen's state; the panel only draws it. A working keypad counts as a way to stop the arm, so while it is connected a session runs without the Mac. If it is unplugged, the session pauses as it would with no screen watching. The panel itself sends nothing.

**Once: let the reader use the keypad.** Reading a keyboard needs permission. This rule gives it for this keypad only (USB `1c4f:0002`), not for every keyboard. On the Jetson, with your password:

```bash
ssh -t lalitha@192.168.55.1 'sudo cp ~/arm/arm_host/99-page-turner-keypad.rules /etc/udev/rules.d/ && sudo udevadm control --reload-rules && sudo udevadm trigger --subsystem-match=input'
```

`start.sh` starts the reader with the app; its log is `~/arm/keypad.log`. To see what the Jetson finds:

```bash
ssh lalitha@192.168.55.1 'python3 ~/arm/arm_host/keypad.py --list'
```

A different keypad needs its own vendor and product in the rule and `--match` (or `--device /dev/input/eventN`).

**The stop on the keypad is software**, like the stop on the screens: it needs the Jetson, the app and the USB link working.

`start.sh` starts the display with everything else. To start it alone (it waits for the app) or take it off the screen:

```bash
ssh lalitha@192.168.55.1 '~/arm/arm_host/display.sh'
```

```bash
ssh lalitha@192.168.55.1 '~/arm/arm_host/display.sh stop'
```

At boot, the whole page turner starts by itself, the display included (section 1).

- **The screen lock:** the machine has no keyboard, so the desktop's lock screen is off for `lalitha` (`org.gnome.desktop.lockdown disable-lock-screen` true, `lock-enabled` false), as are blanking and suspending when idle. The Jetson logs in by itself at power-on and then locks at once, so `display.sh` also turns the lock off and unlocks the screen when it starts and every 50 s while it runs. `start.sh` starts the display too. To have a lock screen again, set `disable-lock-screen` back to false and `lock-enabled` to true, and stop the display.
- **Size:** it is scaled for the 1024 x 768 screen. Change it with `PAGE_TURNER_DISPLAY_SCALE` (default 1.25).
- **Logs:** `~/arm/display.log`.
- **The old view-only console** is still at `/console?display`, for a screen with no keypad.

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
scp vision/*.py lalitha@192.168.55.1:vision/
```

```bash
scp -r host/arm_host/*.py host/arm_host/*.sh host/arm_host/*.desktop host/arm_host/*.rules host/arm_host/README.md host/arm_host/web lalitha@192.168.55.1:arm/arm_host/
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

Current limits: θ 2 to 140°, r 4 to 193.5 mm. A move that swings θ while r is past 100 mm is slowed, down to 40% speed at r max, and the Mega lowers θ's acceleration the same way (to 40% at r max), because the longer arm is heavier on the θ motor. (Before 2026-12-07 this started at 145 mm and only slowed the speed; θ still stalled at r 160 on the left.) Top speeds: 30°/s and 40 mm/s. If θ stalls, lower its accel and corner values under **Tuning** and press **Save**. Values are saved on the Mega. **Code values** goes back to the defaults.

---

## 4. Calibrate the camera and book

Do this on the **Camera** view. Pause or finish any session first: calibration is refused while one runs.

**Calibrate again** whenever the camera, the cradle, the book or the light changes. Locked settings belong to the light they were tuned under. If a lamp goes off, frames go dark and the book is not found.

**The order matters.** Calibrating resets the exposure to auto, so run the setup check after it, never before.

1. **Set the scene.** Lamp on, book open and flat, whole spread in view, arm parked clear. A dim room gives a bad calibration. Even light from both sides on a matte dark background works best.
2. **Aim and focus.** Use the live view with **Show overlay** on. Green marks the page block and red the gutter and corners. Focus is manual and is swept and locked by **Calibrate book** (step 3). The book should fill as much of the frame as it can, because page numbers are only about 7 px tall.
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

   **Or let the camera read it.** Leave **Starting p.** blank (0 on the keypad and the console, shown as "Read by the camera"). Start then reads the page number first, in 5 to 15 s; hold the book still. The session starts on its own only when the camera read both page numbers. Otherwise it asks: **Start at page N** for its best guesses (the first is the one it read, if any), **Type the page**, **Read it again** or **Cancel**. Don't start this within about 10 s of restarting the camera, while it settles.
2. Set **Seconds a page** and **Sheets** (per turn). Untick **Timer on** to turn only with **Next page**.
3. Press **Start**. The first capture records the starting spread.

Each cycle is turn, settle, capture, read, then wait. The timer starts once the page has landed, so you can begin reading during the capture.

**Turn page.** One press turns the page with the arm, on the Run view (**Turn page**) or the keypad (**+** with no session). With no session it only turns the page; in a running session the page is then captured, whatever the session's Turns setting. It is refused while the stop is on, while a session is paused (resume first) and until the arm is homed.

**By hand or by arm.** The session's **Turns** setting (**Turn pages with the arm** on the Run view, **Turns** in the keypad's Session settings; the Turn view's **Use for session turns** is the same setting) decides what **Next page** and the timer do. By the arm: the arm turns the page, then it is captured. By hand: turn the page yourself and press **Next page**, which means "I turned it, capture now", and the timer only reminds you.

**Pause** takes effect after the current turn and capture, because the Mega cannot pause a move. If you turn pages by hand while paused, type how many into **Sheets turned by hand** before **Resume**, so the count stays right.

**Finish** ends the session and saves its PDF to the scans folder on the Jetson, `~/Documents/Scans/<session name>.pdf`. Every spread was appended to the session's working PDF as it was captured, so the session can run as long as you like. If the session has a corrected PDF (Results, **Rebuild corrected PDF**), that one is saved instead. A name already in the folder gets `-2`, `-3` and so on: nothing is overwritten. The saved path shows on the Run view and on the display. To save again later, for example after a rebuild, open the session under Results and press **Save to scans folder**. Start the app with `--save-dir` to use another folder. To copy the scans to the Mac:

```bash
scp -r lalitha@192.168.55.1:Documents/Scans ~/Desktop/
```

A session does not survive restarting the app, but everything scanned stays under Results.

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

## 8. The page turn

The **Turn** view sets up and tests the page turn. The Jetson runs it one stage at a time (`host/arm_host/page_turn.py`). The Mega does the moves, stops the search on the touch switch, and switches the pump.

### How the arm moves

The arm swings up and over the book about the spine line. θ is degrees from the left switch, positive to the right; 90° is near straight up. r is millimetres along the arm from where the r_min switch trips. Speeds are percent of the axis top speed (Tuning under Arm).

### The stages

| # | Stage | What happens |
|---|---|---|
| | Rest pose | Where the arm waits: low θ, r out, left of the book |
| 1 | Lift to the middle | Up to the lift pose (θ about 90°), r in |
| 2 | Over to the search start | Right, to just above the right page |
| 3 | Search down for the page | θ on to the right, slowly, until the roller's touch switch closes. That point is where the page is now |
| 4 | Bulge the page | From the touch point: r in and θ a little left, so the page bulges up |
| 5 | Pump on | Then waits for the suction to hold |
| 6 | Sweep left with suction | Slowly left, pump on, to the pump-off angle (85°) |
| 7 | Pump off | Then waits for the page to let go |
| 8 | r out | θ held |
| 9 | Down to rest | Back to the rest pose |

Stages 4 and 6 are placed from where the roller actually touched, so the turn follows the stack as it changes height. The touch switch is a position indicator, not a limit: it never raises an alarm.

**If the roller touches nothing** by the give-up angle, the turn aborts: pump off, r out where the arm is, then straight to rest. The session holds with "The turn did not finish". The same happens if a move is refused or you press **Abort to rest**.

**The emergency stop** moves nothing more. The Mega stops at once and turns the pump off itself.

### Set it up

1. Home the arm (section 3). No book at first.
2. On the **Turn** view, drag the numbered points on the drawing, or type the numbers in the form. **R** is rest, **1** lift, **2** search start, **3** give-up angle, **6** pump-off angle, **8** how far r goes out. The bulge (4) and the waits are numbers only. Problems (out of reach, a bulge left of the pump-off angle) show in red at once.
3. **Save**. Run and Step also save what is on screen first.
4. **Step through**: the arm stops before every stage. Press **Next step** to run one, **Run the rest** to finish, or **Abort to rest**. Do this with no book, then with a book.
5. **Run turn** runs it all. The drawing marks the stage it is on, and **Last turns** lists where each one touched.
6. Tick **Use for session turns**. Until then the session runs by hand: Next page means "I turned it, capture now".

The touch search runs no faster than the θ start speed (3°/s unless changed under Tuning), so the Mega can stop it dead on the switch. A faster search setting is capped there.

The settings live in `~/arm/arm_host/turn_params.json` on the Jetson, and they survive a restart.

### Sweeping around the spine

A page is a flap hinged at the spine, so the grip point should stay the same distance from the spine while it sweeps. A straight θ-r sweep moves the grip on a circle around the arm's pivot instead. That pushes the grip toward the spine and scrunches the page. **6a. Sweep around the spine** fixes this: with it on, the sweep follows a circle around the spine.

1. Measure **Pivot to roller at r = 0**: the distance from the θ pivot's centre to the roller's contact point, minus the r shown at that moment.
2. Find the spine **S**. The roller can't reach the spine and, fixed at an angle on the boom, can only touch the right page. The cradle keeps the spine at one left-right place, so measure **Spine x** once (mm right of the pivot). Then press **Find spine**: the arm searches down onto the right page at two r values (using the search angles in step 3) and lifts off after each. The two touches give a line along the page; S goes on that line at the spine x, which sets **Spine y** for this book and stack height, and it is saved. The drawing shows the touches, the page line and the spine-x line. Run it again for a new book or when the stack changes. Dragging S moves its height only.
3. Tick **Sweep on a circle around the spine** and Save. The dashed circle on the drawing is the path the grip should follow. The sweep then runs as waypoints every **Waypoint every** degrees of page angle, on a radius **Slack** shorter than at the bulge point so the page is never pulled, and ends exactly on the pump-off θ. The Mega joins the waypoints into one move without stopping.

The problems list says if any waypoint is out of reach. The "r change on the way" setting is not used while the arc is on.

### The pump

**Pump on / Pump off** is on the Arm view and the Turn view. Off always works. On is refused while the stop is on or a turn or session runs. The emergency stop and every limit switch alarm turn it off.

### Left or right rest

The turn starts from its rest pose and goes back to it. Under **rest** on the Turn view, **Rest on the right** picks the right rest (θ 130°, r 153.5 mm = r max − 40 by default) instead of the left one (θ 10°, r 120 mm). θ can stall on the left, where the arm hangs toward the θ min switch; on the right it holds. Go to rest and Abort use the same choice. The R handle on the drawing moves whichever rest is chosen.

### Restart on stall

On the Arm view under **Stall**. If θ stalls and the arm falls onto the θ min switch, the Mega either raises "ALARM limit theta_min" (during a move) or, holding still, reports the switch pressed while it thinks θ is well away from it. With **Restart on stall** ticked the app then turns the pump off, stops the turn that was running (it is not retried), clears the alarm, turns the motors on, pulls r in to 40 mm, homes θ alone (the arm lies on its home switch, so this is short; r keeps its homing), swings θ to the rest θ with r still in, then moves r out to the rest r. r comes in first because far out the θ motor can't lift the arm off the switch: on 2026-12-07 a stall at r 160 mm failed to home θ twice ("switch still pressed after backing off") until r was pulled in. Other moves are refused while it runs. It does nothing while the emergency stop is on, while homing, with the θ motor off, or while a session's page cycle stays busy, and it gives up after 3 stalls in 10 minutes. With it off, a stall only adds a line to the log.

### Parking

**Park machine** (on the Arm view under Park, and on the Turn view) turns the pump off, brings r to the turn's out position (120 mm by default), swings θ over to its max, then moves r out to its max and turns both motors off. θ swings with r in because at r max the θ motor doesn't have the torque. The arm rests there without power. Use it before switching off. It needs the arm homed, and the emergency stop halts it with the motors still on. With the motors off the arm leans on the θ max switch. Afterwards the button reads **Wake and home**: it turns both motors on and homes. When θ starts on the θ max switch, homing first moves it 15° toward home with that switch allowed to stay pressed, checks the switch let go, then homes as usual. (Before this, homing from there stopped with a "wrong switch" alarm, because a switch behind a move must let go within 4°.)

### Drawn paths

The drawing on the **Arm** view still runs any path you draw (**Run path**), for testing moves. It is no longer the page turn.

---

## 9. What the page turn can't do yet

- **The touch proves contact, not grip.** A missed grab only shows up afterwards, when the camera sees the page did not turn.
- **The search starts where you set it.** It does not yet start just above the last touch, so a thick book makes the slow part longer. The last touch is shown and kept, so this is a small change in `page_turn.py`.
- **The touch height is not logged with each capture**, and a sudden jump in it is not used as a warning yet.
- **The settle time is a guess.** `SETTLE_S` in `supervisor.py` (2 s).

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

The repository was reorganized on 2026-12-08: the book camera moved from `Testing/jetson_vision` to `vision`, and the KiCad project from `Mega Shield` to `hardware/pcb`. The old branches and the tag below still use the old paths.

| Name | What it is |
|---|---|
| `separate-pages-final` (tag) | The last version with two separate pages, exactly as it ran on the Jetson on 2026-11-04 |
| `separate-pages` (branch) | The same version, to continue from if you ever want to |
| `main` (branch) | The final version, after the demo |
| `jetson-motion` (branch) | Where the unified app was developed; merged into `main` |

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
