#!/usr/bin/env python3
"""Jetson host for the j_mega sketch (Jetson track): stream smooth toolpaths to the arm.

Talks to the Mega over USB serial (115200 baud) with the j_mega protocol:
  "T <deg> R <mm> F <pct>"  queue a move, answered "ok" as soon as it is queued
  "HOME", "HOME_T", "HOME_R"  home both axes or one ("ok" when finished)
  "MEASURE_T"               find the right theta switch, set the theta maximum
  "TMAX <deg>", "TMAX"      set the theta maximum by hand / back to the code's value
  "SET_HOMED T <deg> R <mm>" manual override: call the axes homed at this pose, nothing moves
  "SWITCHES OFF" / "ON"     ignore the limit switches until the next reset / use them again
  "TUNE THETA_ACCEL 60"     change a speed limit (THETA_/R_ SPEED, ACCEL, START, JUMP), saved; "TUNE RESET"
  "PUMP ON" / "PUMP OFF"    the suction pump relay
  "TOUCH T <deg> R <mm> F <pct>"  a move that stops on the touch switch, then
                            "touch hit theta=.. r=.." or "touch none", then "done"
  "P", "I", "CLEAR"         position, config line, clear an alarm
  "?" and "!"               one character, no newline: status line, stop now
The Mega also sends "done" (queue empty and stopped), "stopped" (after !),
"ALARM limit|wrong_switch <switch>", "ready" / "microstepping" / "config" at
startup, and information lines starting with "#" (homing, switch states).

Ways to use it (Python 3.6, standard library only):
  python3 -u arm_host.py ui              web page with status, jog, paths
                                         (open http://192.168.55.1:8000)
  python3 -u arm_host.py shell           type commands by hand (? and ! work too)
  python3 -u arm_host.py run path.csv    stream a toolpath file (Ctrl-C stops)
  python3 -u arm_host.py status          print the state of the Mega and the Jetson
Add --fake to use a simulated Mega (no hardware needed).

Toolpath files: one point per line, "theta,r" or "theta,r,feed" (degrees,
mm, percent), or a command such as "T 30 R 5 F 50". Blank lines and lines
starting with # are skipped.

Opening the port resets the Mega, which then knows no positions: send HOME
(or HOME_T / HOME_R) before moving. r homes on the switch at the inner end
of its slide first, then theta on its left switch.
"""

import argparse
import glob
import json
import os
import platform
import re
import select
import socket
import socketserver
import subprocess
import sys
import termios
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

from keypad_ui import KeypadUI
from page_turn import TurnError, TurnRunner, capped_feed, rest_pose
from supervisor import Busy, CamClient, CamError, Supervisor

try:
    import queue
except ImportError:   # pragma: no cover
    import Queue as queue

# ======================= TUNE =======================
# Used only until the Mega's "config" line arrives (j_mega sends it at
# startup and on "I"), and by the fake Mega.
# The speed limits TUNE can change while the Mega runs
# A move or F line that sets the Mega's F (TOUCH and TMAX keep theirs)
FEED_RE = re.compile(r"^(?:T\s*-?[\d.]+\s*)?(?:R\s*-?[\d.]+\s*)?F\s*([\d.]+)\s*$")
TUNE_KEYS = ["theta_speed", "r_speed", "theta_accel", "r_accel", "theta_start", "r_start", "theta_jump", "r_jump"]

DEFAULT_CONFIG = {
    "theta_min": 2.0, "theta_max": 140.0, "r_min": 4.0, "r_max": 193.5,
    "theta_speed": 30.0, "r_speed": 40.0, "theta_accel": 60.0, "r_accel": 150.0,
    "theta_start": 3.0, "r_start": 2.0, "theta_jump": 4.0, "r_jump": 8.0,
    "theta_steps_per_deg": 65.096, "r_steps_per_mm": 200.0,
    "queue": 31, "switches": 0,
}

# The switch inputs j_mega reports, in its order. The Mega pin of each comes
# from the config line (pin_<name>, -1 = not fitted), so the pinout lives in
# the sketch only.
SWITCH_NAMES = ["theta_min", "theta_max", "r_min", "r_max", "touch"]
FAKE_PINS = {"theta_min": 9, "theta_max": 22, "r_min": 10, "r_max": -1, "touch": 48}
FAKE_PAGE_THETA = 118.0     # the fake Mega's touch switch closes past this theta

# Distance from the pivot to the tool when the carriage is at r = 0 (where
# the r_min switch trips). Only used to draw the real shape and X/Y shapes.
R0_MM = 0.0

BAUD = 115200
READY_TIMEOUT_S = 4.0        # the Mega resets when the port opens
REPLY_TIMEOUT_S = 5.0        # longest wait for an answer while the Mega is not busy moving
STATUS_PERIOD_S = 0.25       # how often to ask the Mega for its status ("?")
RECONNECT_PERIOD_S = 2.0     # how often to look for the Mega again after the link is lost
STALL_MAX_RESTARTS = 3      # restart on stall gives up after this many in
STALL_WINDOW_S = 600        # ... this long
STALL_SWITCH_MARGIN_DEG = 1.0   # holding still, θ min pressing this far past the soft minimum is a stall
STALL_R_IN_MM = 40.0        # restart on stall pulls r in to this before homing θ: far out, the
                            # motor can't lift the arm off the switch (2026-12-07: stalled at r 160)
# ====================================================

BAUD_CONSTANTS = {9600: termios.B9600, 57600: termios.B57600, 115200: termios.B115200}
POSITION_RE = re.compile(r"theta (-?[\d.]+) deg \((-?\d+) steps\), r (-?[\d.]+) mm \((-?\d+) steps\)")
HOME_TIMEOUT_S = 120.0       # longest wait for HOME to finish


class LinkError(Exception):
    pass


def find_ports():
    """Serial ports that could be the Mega, most likely first."""
    patterns = ["/dev/pagemcu", "/dev/ttyACM*", "/dev/ttyUSB*", "/dev/cu.usbmodem*", "/dev/cu.usbserial*"]
    ports = []
    for pattern in patterns:
        for port in sorted(glob.glob(pattern)):
            if port not in ports:
                ports.append(port)
    return ports


def parse_keyvals(text):
    """'a=1 b=x' -> {'a': 1.0, 'b': 'x'}"""
    out = {}
    for key, value in re.findall(r"(\w+)=(\S+)", text):
        try:
            out[key] = float(value)
        except ValueError:
            out[key] = value
    return out


# ---------- serial ports ----------

class SerialPort:
    """Raw serial port through termios, so pyserial is not needed."""

    def __init__(self, path, baud=BAUD):
        self.path = path
        self.fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        attrs = termios.tcgetattr(self.fd)
        attrs[0] = 0                                        # iflag: no translation
        attrs[1] = 0                                        # oflag: raw output
        attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL | termios.HUPCL
        attrs[3] = 0                                        # lflag: no echo, not canonical
        attrs[4] = attrs[5] = BAUD_CONSTANTS[baud]
        termios.tcsetattr(self.fd, termios.TCSANOW, attrs)
        termios.tcflush(self.fd, termios.TCIOFLUSH)
        self.buffer = b""

    def write(self, data):
        while data:
            select.select([], [self.fd], [], 1.0)
            try:
                data = data[os.write(self.fd, data):]
            except BlockingIOError:
                pass

    def read_line(self, timeout):
        """Next line without its ending, or None after 'timeout' seconds."""
        deadline = time.monotonic() + timeout
        while b"\n" not in self.buffer:
            left = deadline - time.monotonic()
            if left <= 0:
                return None
            ready, _, _ = select.select([self.fd], [], [], left)
            if ready:
                try:
                    chunk = os.read(self.fd, 256)
                except BlockingIOError:
                    continue
                if not chunk:
                    raise LinkError("serial port closed (unplugged?)")
                self.buffer += chunk
        line, self.buffer = self.buffer.split(b"\n", 1)
        return line.decode("ascii", "replace").strip("\r ")

    def close(self):
        os.close(self.fd)


class FakeMega:
    """Answers like j_mega and moves a pretend arm, so the host can be tried without hardware."""

    def __init__(self):
        self.path = "fake"
        self.cfg = dict(DEFAULT_CONFIG)
        self.pos = [0.0, 0.0]
        self.feed = 100.0
        self.moves = []              # queued (theta, r, feed)
        self.out = queue.Queue()
        self.inbuf = ""
        self.held = None             # a move line waiting for room in the queue
        self.speed = 0.0
        self.moving = False
        self.homed = [False, False]
        self.switches_off = False
        self.motors = [True, True]
        self.pump = False
        self.guard = False           # a TOUCH search is running
        self.homing = None           # time HOME finishes, while homing
        self.lock = threading.Lock()
        self.alive = True
        for line in ["ready", "microstepping: theta 1/16 (65.10 steps/deg), r 1/8 (200.00 steps/mm)", self._config(),
                     self.SWITCH_LINE,
                     "# not homed: HOME (r to its switch, then theta), or HOME_T / HOME_R (or SET_HOMED by hand)"]:
            self.out.put(line)
        threading.Thread(target=self._motion, daemon=True).start()

    SWITCH_LINE = "# switches: theta_min released, theta_max released, r_min released, r_max not fitted, touch released"

    def _config(self):
        c = self.cfg
        keys = ["theta_min", "theta_max", "r_min", "r_max", "theta_speed", "r_speed", "theta_accel", "r_accel",
                "theta_start", "r_start", "theta_jump", "r_jump", "theta_steps_per_deg", "r_steps_per_mm"]
        return "config " + " ".join("%s=%.3f" % (k, c[k]) for k in keys) + " queue=31 " + (
            "switches=off theta_home=manual r_home=manual" if self.switches_off else
            "switches=3 theta_home=switch r_home=switch") + " pin_pump=4 features=pump,touch" + "".join(" pin_%s=%d" % (n, FAKE_PINS[n]) for n in SWITCH_NAMES)

    def _position(self):
        t, r = self.pos
        return "theta %.3f deg (%d steps), r %.3f mm (%d steps)" % (
            t, round(t * self.cfg["theta_steps_per_deg"]), r, round(r * self.cfg["r_steps_per_mm"]))

    def _status(self):
        state = "homing" if self.homing else "run" if (self.moving or self.moves) else "idle"
        homed = ",".join(n for n, h in zip(("theta", "r"), self.homed) if h) or "none"
        return "S state=%s theta=%.3f r=%.3f queue=%d feed=%.0f speed=%.0f alarm=none limits=%s homed=%s motors=%s pump=%s inputs=%s" % (
            state, self.pos[0], self.pos[1], len(self.moves), self.feed, self.speed * 100,
            "off" if self.switches_off else "none", homed,
            ",".join(n for n, on in zip(("theta", "r"), self.motors) if on) or "none",
            "on" if self.pump else "off", "touch" if self._touching() else "none")

    def _touching(self):
        return self.pos[0] >= FAKE_PAGE_THETA - 0.01

    def write(self, data):
        with self.lock:
            for ch in data.decode("ascii", "replace"):
                if ch == "?":
                    self.out.put(self._status())
                elif ch == "!":
                    if self.homing:
                        self.homing = None
                        self.out.put("err home stopped")
                    self.moves = []
                    self.moving = False
                    self.speed = 0.0
                    self.guard = False
                    self.pump = False
                    if self.held is not None:
                        self.held = None
                        self.out.put("err stopped")
                    self.out.put("stopped")
                elif ch in "\r\n":
                    if self.inbuf.strip():
                        self._line(self.inbuf.strip().upper())
                    self.inbuf = ""
                else:
                    self.inbuf += ch

    def _line(self, line):
        if line == "P":
            self.out.put(self._position())
        elif line == "I":
            self.out.put(self._config())
        elif line == "CLEAR":
            self.out.put("ok")
        elif line in ("PUMP ON", "PUMP OFF"):
            self.pump = line == "PUMP ON"
            self.out.put("ok")
        elif line.startswith("TOUCH "):
            if self.moves or self.moving or self.guard:
                self.out.put("err busy, wait for done")
            elif self._touching():
                self.out.put("err touch switch already pressed")
            else:
                reply = self._queue(line[6:])
                if reply == "ok" and self.moves:
                    self.guard = True
                    self.moves[-1] = self.moves[-1][:2] + (min(self.moves[-1][2], 100.0 * self.cfg["theta_start"] / self.cfg["theta_speed"]),)
                self.out.put(reply)
        elif line == "MEASURE_T":
            if not self.homed[0]:
                self.out.put("err theta not homed, send HOME or HOME_T")
                return
            self.out.put("# measuring theta toward theta_max")
            self.out.put("# measured: theta_max trips at 130.000 deg, so the switches are 130.000 deg apart and the middle of the sweep is at 65.000 deg")
            self.cfg["theta_max"] = 128.0
            self.pos[0] = 128.0
            self.out.put("# theta is now limited to 2.000 .. 128.000 deg (saved, kept after a reset; send I for the new config line)")
            self.out.put("# to make it the default in the code: #define TEMP_THETA_MAX_DEG 128.000f")
            self.out.put("ok")
        elif line == "TMAX" or line.startswith("TMAX "):
            arg = line[4:].strip()
            try:
                v = float(arg) if arg else 120.0
            except ValueError:
                self.out.put("err bad number")
                return
            if not 7.0 < v < 360.0:
                self.out.put("err theta max out of range")
                return
            self.cfg["theta_max"] = v
            self.out.put("# theta is now limited to 2.000 .. %.3f deg" % v)
            self.out.put("ok")
        elif line == "TUNE RESET":
            self.cfg.update((k, DEFAULT_CONFIG[k]) for k in TUNE_KEYS)
            self.out.put("ok")
        elif line.startswith("TUNE "):
            m = re.match(r"TUNE (THETA|R)_(SPEED|ACCEL|START|JUMP) (-?[\d.]+)$", line)
            if not m or float(m.group(3)) <= 0:
                self.out.put("err bad TUNE")
                return
            self.cfg["%s_%s" % (m.group(1).lower(), m.group(2).lower())] = float(m.group(3))
            self.out.put("ok")
        elif line in ("SWITCHES OFF", "SWITCHES ON"):
            self.switches_off = line.endswith("OFF")
            self.out.put("# switches: OFF (SWITCHES OFF), nothing stops theta or r at their ends" if self.switches_off else
                         self.SWITCH_LINE)
            self.out.put("ok")
        elif re.match(r"MOTORS (ON|OFF)( [TR])?$", line):
            on = line.split()[1] == "ON"
            for a in ([0, 1] if len(line.split()) == 2 else ["TR".index(line[-1])]):
                self.motors[a] = on
                if not on:
                    self.homed[a] = False
            self.out.put("ok")
        elif line == "SET_HOMED" or line.startswith("SET_HOMED "):
            vals = dict((k, float(v)) for k, v in re.findall(r"([TR])\s*(-?[\d.]+)", line[9:]))
            if not vals:
                self.out.put("err SET_HOMED takes T <deg> and/or R <mm>")
                return
            lims = {"T": ("theta_min", "theta_max"), "R": ("r_min", "r_max")}
            for k, v in vals.items():
                if not self.cfg[lims[k][0]] - 0.01 <= v <= self.cfg[lims[k][1]] + 0.01:
                    self.out.put("err %s out of range" % ("theta" if k == "T" else "r"))
                    return
            for k, v in sorted(vals.items()):
                a = "TR".index(k)
                self.pos[a] = v
                self.homed[a] = True
                self.out.put("# %s set as homed by hand (no switch used), now at %.3f %s" % (("theta", "r")[a], v, ("deg", "mm")[a]))
            self.out.put("ok")
        elif line in ("HOME", "HOME_T", "HOME_R"):
            if self.moves or self.moving:
                self.out.put("err busy, wait for done")
                return
            if self.switches_off and line != "HOME_R":
                self.out.put("err switches are off: SWITCHES ON, or set theta by hand with SET_HOMED")
                return
            self.home_axes = [a for a, n in ((1, "R"), (0, "T")) if line == "HOME" or line.endswith(n)]
            off = [a for a in self.home_axes if not self.motors[a]]
            if off:
                self.out.put("err %s motor is off, send MOTORS ON" % ("theta", "r")[off[0]])
                return
            self.homing = time.time() + 2.0
            if 1 in self.home_axes:
                self.out.put("# homing r toward r_min")
        elif self.homing:
            self.out.put("err busy homing (! stops it)")
        elif self.guard and re.match(r"^[TRF]", line):
            self.out.put("err busy, the touch search is running")
        elif re.match(r"^[TRF]", line):
            if len(self.moves) >= 31:
                self.held = line
            else:
                self.out.put(self._queue(line))
        else:
            self.out.put("err unknown command")

    def _queue(self, line):
        target = list(self.moves[-1][:2]) if self.moves else list(self.pos)
        feed, seen = self.feed, set()
        for letter, number in re.findall(r"([A-Z])\s*([^A-Z]*)", line):
            if letter not in "TRF":
                return "err unknown command"
            if letter in seen:
                return "err axis given twice"
            seen.add(letter)
            try:
                value = float(number)
            except ValueError:
                return "err invalid number"
            if letter in "TR" and not self.motors["TR".index(letter)]:
                return "err %s motor is off, send MOTORS ON" % ("theta" if letter == "T" else "r")
            if letter in "TR" and not self.homed["TR".index(letter)]:
                return "err %s not homed, send HOME or HOME_%s" % ("theta" if letter == "T" else "r", letter)
            if letter == "T":
                target[0] = value
            elif letter == "R":
                target[1] = value
            else:
                feed = value
        c = self.cfg
        if "T" in seen and not c["theta_min"] <= target[0] <= c["theta_max"]:   # as j_mega: only the axes named
            return "err theta out of range"
        if "R" in seen and not c["r_min"] <= target[1] <= c["r_max"]:
            return "err r out of range"
        if not 1 <= feed <= 100:
            return "err feed must be 1 to 100"
        self.feed = feed
        if "T" in seen or "R" in seen:
            self.moves.append((target[0], target[1], feed))
        return "ok"

    def _motion(self):
        dt = 0.01
        while self.alive:
            time.sleep(dt)
            with self.lock:
                if self.homing and time.time() >= self.homing:
                    self.homing = None
                    for a in self.home_axes:
                        self.homed[a] = True
                        self.pos[a] = self.cfg["theta_min" if a == 0 else "r_min"]
                    if 1 in self.home_axes:
                        self.out.put("# homed r: r_min trips at 0.000 mm, now at 4.000 mm")
                    if 0 in self.home_axes:
                        self.out.put("# homed theta: theta_min trips at 0.000 deg, now at 2.000 deg")
                    self.out.put("ok")
                if not self.moves:
                    if self.moving:
                        self.moving = False
                        self.speed = 0.0
                        if self.guard:
                            self.guard = False
                            self.out.put("touch none")
                        self.out.put("done")
                    continue
                if self.guard and self._touching():
                    self.moves = []
                    self.guard = False
                    self.moving = False
                    self.speed = 0.0
                    self.out.put("touch hit theta=%.3f r=%.3f" % tuple(self.pos))
                    self.out.put("done")
                    continue
                self.moving = True
                t, r, feed = self.moves[0]
                dtheta, dr = t - self.pos[0], r - self.pos[1]
                seconds = max(abs(dtheta) / self.cfg["theta_speed"], abs(dr) / self.cfg["r_speed"]) / (feed / 100.0)
                self.speed = feed / 100.0
                if seconds <= dt:
                    self.pos = [t, r]
                    self.moves.pop(0)
                    if self.held is not None:
                        line, self.held = self.held, None
                        self.out.put(self._queue(line))
                else:
                    self.pos[0] += dtheta * dt / seconds
                    self.pos[1] += dr * dt / seconds

    def read_line(self, timeout):
        try:
            return self.out.get(timeout=timeout)
        except queue.Empty:
            return None

    def close(self):
        self.alive = False


# ---------- the link to the Mega ----------

class MegaLink:
    """Owns the port. A reader thread sorts every line from the Mega:
    replies (ok, err, the position or config line) go to whoever sent the
    command, status lines and events update the shared state."""

    def __init__(self, port=None, fake=False, log=print):
        self.log = log
        self.command_lock = threading.Lock()   # one command waiting for its reply at a time
        self.write_lock = threading.Lock()     # so a '?' or '!' never lands inside a line
        self.replies = queue.Queue()
        self.alive = True
        self.config = dict(DEFAULT_CONFIG)
        self.config_from_mega = False
        self.firmware = []                      # the startup lines
        self.status = {}
        self.status_time = 0.0
        self.last_event = ""
        self.measured = None                    # the last MEASURE_T result
        self.switch_test = self._new_switch_test()   # presses and releases seen per switch input
        self.done_count = 0
        self.alarm = None
        self.alarm_count = 0                    # ALARM lines seen, so a waiting turn notices a new one
        self.touch_result = None                # the last TOUCH search: {"hit": bool, "theta", "r"}
        self.feed_setting = 100.0               # the F last asked for (the Mega's own starts at 100)
        self.on_event = None                    # f(link, kind, switch, pressed): "alarm" or "switch" lines (UIState's stall watch)
        self.homing = False                     # HOME / MEASURE_T running (their switch hits are on purpose)
        self.last_target = None                 # the last move queued, for the far-r θ slow-down
        self.reboots = 0
        self.stats = {"sent": 0, "received": 0, "ok": 0, "err": 0, "last_reply_ms": None,
                      "max_reply_ms": None, "connected_at": time.time()}
        if fake:
            self.port = FakeMega()
        else:
            if port is None:
                ports = find_ports()
                if not ports:
                    raise LinkError("no serial port found; is the Mega plugged into the Jetson?")
                port = ports[0]
            try:
                self.port = SerialPort(port)
            except OSError as e:
                hint = " (add your user to the dialout group)" if e.errno == 13 else ""
                raise LinkError("cannot open %s: %s%s" % (port, e.strerror, hint))
        self.log("opened %s, waiting for the Mega" % self.port.path)
        self.ready = threading.Event()
        self.reader = threading.Thread(target=self._read_loop, daemon=True)
        self.reader.start()
        self._wait_ready()
        self.poller = threading.Thread(target=self._poll_loop, daemon=True)
        self.poller.start()

    @staticmethod
    def _new_switch_test():
        return dict((n, {"presses": 0, "releases": 0, "last": None}) for n in SWITCH_NAMES)

    def reset_switch_test(self):
        self.switch_test = self._new_switch_test()

    # ----- background threads -----
    def _read_loop(self):
        while self.alive:
            try:
                line = self.port.read_line(0.5)
            except (LinkError, OSError) as e:
                if self.alive:
                    self.log("link lost: %s" % e)
                    self.last_event = "link lost: %s" % e
                    self.alive = False
                return
            if line is None or line == "":
                continue
            self.stats["received"] += 1
            if line.startswith("S "):
                self.status = parse_keyvals(line[2:])
                self.status_time = time.time()
                continue
            if line == "ready":
                if self.ready.is_set():
                    self.reboots += 1
                    self.log("< ready (the Mega restarted: positions start again from the start pose)")
                else:
                    self.log("< ready")
                self.firmware = ["ready"]
                self.alarm = None
                self.ready.set()
                continue
            if line.startswith("microstepping") or line.startswith("config"):
                self.firmware.append(line)
                if line.startswith("config"):
                    self.config.update(parse_keyvals(line[7:]))
                    self.config_from_mega = True
                    self.replies.put(line)   # also the answer to "I"
                self.log("< " + line)
                continue
            if line == "done":
                self.done_count += 1
                self.last_target = None   # the arm stands still: its position is the status's
                self.last_event = "done"
                self.log("< done")
                continue
            if line == "stopped" or line.startswith("ALARM"):
                self.last_event = line
                if line.startswith("ALARM"):
                    self.alarm = line.split()[-1]
                    self.alarm_count += 1
                self.log("< " + line)
                if line.startswith("ALARM"):
                    self._event("alarm", self.alarm, True)
                continue
            if line == "touch none" or line.startswith("touch hit"):
                kv = parse_keyvals(line)
                self.touch_result = {"hit": line != "touch none", "theta": kv.get("theta"), "r": kv.get("r")}
                self.last_event = line
                self.log("< " + line)
                continue
            if line.startswith("moving:"):
                continue
            if line.startswith("#"):        # information from the Mega (homing, switch states)
                self.log("< " + line)
                m = re.match(r"# switch (\w+) (pressed|released)$", line)
                if m:
                    self._event("switch", m.group(1), m.group(2) == "pressed")
                if m and m.group(1) in self.switch_test:
                    seen = self.switch_test[m.group(1)]
                    seen["presses" if m.group(2) == "pressed" else "releases"] += 1
                    seen["last"] = time.strftime("%H:%M:%S")
                    continue
                if line.startswith("# homed") or line.startswith("# not homed"):
                    self.last_event = line[2:]
                m = re.match(r"# measured: theta_max trips at ([-\d.]+) deg, so the switches are ([-\d.]+) deg apart"
                             r" and the middle of the sweep is at ([-\d.]+)", line)
                if m:
                    self.measured = {"trip": float(m.group(1)), "span": float(m.group(2)),
                                     "middle": float(m.group(3)), "time": time.strftime("%H:%M:%S")}
                    self.last_event = line[2:]
                continue
            self.replies.put(line)

    def _event(self, kind, switch, pressed):
        if self.on_event:
            try:
                self.on_event(self, kind, switch, pressed)
            except Exception as e:   # never let the reader die
                self.log("event handler: %s" % e)

    def _poll_loop(self):
        while self.alive:
            time.sleep(STATUS_PERIOD_S)
            try:
                self.realtime("?")
            except (LinkError, OSError):
                return

    def _wait_ready(self):
        if self.ready.wait(READY_TIMEOUT_S):
            # the microstepping and config lines follow "ready"; give them a moment
            deadline = time.time() + 1.0
            while time.time() < deadline and not self.config_from_mega:
                time.sleep(0.05)
        if not self.config_from_mega:
            # no reset seen (older sketch, or the reset is disabled): ask for the config
            try:
                reply = self.send("I", timeout=2.0)
            except LinkError:
                reply = None
            if reply is None and not self.ready.is_set():
                self.close()
                raise LinkError("no answer from the Mega; is j_mega uploaded?")
            if not self.config_from_mega:
                self.log("this sketch sends no config line (not j_mega?): using the defaults in arm_host.py, "
                         "and 'ok' may mean finished rather than queued")

    # ----- sending -----
    def realtime(self, ch):
        """Sends '?' or '!' right away, even while a command waits for its reply."""
        if not self.alive:
            raise LinkError("not connected")
        with self.write_lock:
            self.port.write(ch.encode("ascii"))

    def send(self, line, timeout=REPLY_TIMEOUT_S, quiet=False):
        """Sends one line and returns the Mega's answer ("ok", "err ...", the position or config line).
        quiet=True leaves it out of the log (used for the points of a path)."""
        if not self.alive:
            raise LinkError("not connected")
        with self.command_lock:
            while not self.replies.empty():     # drop anything stale
                self.replies.get_nowait()
            if not quiet:
                self.log("> " + line)
            start = time.time()
            with self.write_lock:
                self.port.write((line + "\n").encode("ascii"))
            self.stats["sent"] += 1
            # A full queue holds the "ok" until the running move finishes, which
            # can take as long as the slowest queued move. Keep waiting while
            # the status line says the arm is moving; give up only if the
            # Mega goes quiet or is idle.
            deadline = time.time() + timeout
            while True:
                try:
                    reply = self.replies.get(timeout=0.2)
                    break
                except queue.Empty:
                    pass
                if not self.alive:
                    raise LinkError("link lost while waiting for an answer to '%s'" % line)
                fresh = self.status_time and time.time() - self.status_time < 2.0
                if fresh and self.status.get("state") in ("run", "homing"):
                    deadline = time.time() + timeout
                elif time.time() > deadline:
                    raise LinkError("no answer to '%s' after %.0f s" % (line, timeout))
            ms = (time.time() - start) * 1000
            self.stats["last_reply_ms"] = round(ms, 1)
            self.stats["max_reply_ms"] = round(max(ms, self.stats["max_reply_ms"] or 0), 1)
            if reply == "ok":
                self.stats["ok"] += 1
                m = FEED_RE.match(line)
                if m:                       # the Mega keeps this F for later moves
                    self.feed_setting = float(m.group(1))
            elif reply.startswith("err"):
                self.stats["err"] += 1
            is_move = line.startswith(("T", "R", "F")) and not line.startswith("TMAX")
            if (not is_move or reply != "ok") and not reply.startswith("config"):
                self.log("< " + reply)   # config lines are logged by the reader
            return reply

    def move(self, theta, r, feed=None, quiet=False):
        """Queues a move. theta or r None leaves that axis where it is (and
        it need not be homed). A θ move far out on r is slowed (page_turn.
        far_r_feed_cap). The Mega keeps an F until the next one, so each move
        sends its own F; with feed None it is the last one asked for."""
        if theta is None and r is None:
            raise LinkError("give θ, r or both")
        if feed is not None:
            self.feed_setting = float(feed)
        st, last = self.status, self.last_target
        here = (st.get("theta", 0.0), st.get("r", 0.0))
        if last is not None:
            here = (last[0] if theta is None else here[0], last[1] if r is None else here[1])
        to = (here[0] if theta is None else theta, here[1] if r is None else r)
        starts = [(st.get("theta", to[0]), st.get("r", to[1]))]
        if last is not None:
            starts.append(last)
        want = self.feed_setting
        eff = min(capped_feed(self.config, a, to, want) for a in starts)
        line = " ".join(part for part in ("" if theta is None else "T %.3f" % theta,
                                          "" if r is None else "R %.3f" % r) if part)
        line += " F %.0f" % max(1, eff)
        reply = self.send(line, quiet=quiet)
        self.feed_setting = want      # send() noted this line's F, which may be the capped one
        if reply != "ok":
            raise LinkError("move to %s refused: %s" % (line.rsplit(" F ", 1)[0], reply))
        self.last_target = to

    def position(self):
        """(theta deg, r mm) as the Mega reports it."""
        reply = self.send("P")
        m = POSITION_RE.search(reply)
        if not m:
            raise LinkError("unexpected position reply: " + reply)
        return float(m.group(1)), float(m.group(3))

    def stop(self):
        self.realtime("!")

    def measure_theta(self):
        """MEASURE_T: finds the right theta switch and sets the theta maximum,
        then reads the new config line."""
        self.measured = None
        self.homing = True
        try:
            reply = self.send("MEASURE_T", timeout=HOME_TIMEOUT_S)
        finally:
            self.homing = False
        if reply != "ok":
            raise LinkError(reply)
        self.send("I")
        if self.measured:
            self.measured["theta_max"] = self.config["theta_max"]
        return self.measured

    def set_theta_max(self, value=None):
        """TMAX: sets the theta maximum by hand (saved on the Mega), or with
        None goes back to the value in the code. Then reads the config line."""
        reply = self.send("TMAX" if value is None else "TMAX %.3f" % value)
        if reply != "ok":
            raise LinkError(reply)
        self.send("I")
        return self.config["theta_max"]

    def set_homed(self, theta=None, r=None):
        """SET_HOMED, the manual override: the arm was placed by hand at this
        pose; the axes given are called homed there. Nothing moves."""
        parts = []
        if theta is not None:
            parts.append("T %.3f" % theta)
        if r is not None:
            parts.append("R %.3f" % r)
        if not parts:
            raise LinkError("give theta and/or r")
        reply = self.send("SET_HOMED " + " ".join(parts))
        if reply != "ok":
            raise LinkError(reply)

    def set_switches(self, on):
        """SWITCHES ON / OFF (OFF lasts until the Mega resets), then reads the config line."""
        reply = self.send("SWITCHES ON" if on else "SWITCHES OFF")
        if reply != "ok":
            raise LinkError(reply)
        self.send("I")

    def set_motors(self, on, axis=None):
        """MOTORS ON / OFF for both drivers, or one ("T" or "R"). Off un-homes the axis."""
        if axis not in (None, "T", "R"):
            raise LinkError("axis must be T or R")
        reply = self.send("MOTORS %s%s" % ("ON" if on else "OFF", " " + axis if axis else ""))
        if reply != "ok":
            raise LinkError(reply)

    def pump(self, on):
        """PUMP ON / OFF."""
        reply = self.send("PUMP ON" if on else "PUMP OFF")
        if reply != "ok":
            raise LinkError(reply)

    def touch_search(self, theta, r, feed):
        """TOUCH: queues a move that stops on the touch switch. The result
        arrives in touch_result just before "done"."""
        st = self.status
        feed = capped_feed(self.config, (st.get("theta", theta), st.get("r", r)), (theta, r), feed)
        reply = self.send("TOUCH T %.3f R %.3f F %.0f" % (theta, r, max(1, min(100, feed))))
        if reply != "ok":
            raise LinkError("touch search refused: %s" % reply)

    def tune(self, values=None):
        """TUNE: sets speed limits ({"theta_accel": 60, ...}, saved on the
        Mega), or with None goes back to the code's values. Then reads the
        config line."""
        lines = ["TUNE RESET"] if values is None else ["TUNE %s %.3f" % (k.upper(), float(v)) for k, v in values.items()]
        for line in lines:
            reply = self.send(line)
            if reply != "ok":
                self.send("I")
                raise LinkError(reply)
        self.send("I")

    def home(self, which="all"):
        """Homes both axes ("all") or one ("T", "R"). Returns when it is finished."""
        line = {"all": "HOME", "T": "HOME_T", "R": "HOME_R"}[which]
        self.homing = True
        try:
            reply = self.send(line, timeout=HOME_TIMEOUT_S)
        finally:
            self.homing = False
        if reply != "ok":
            raise LinkError(reply)

    def snapshot(self):
        age = time.time() - self.status_time if self.status_time else None
        return {
            "port": self.port.path, "alive": self.alive, "config": self.config,
            "config_from_mega": self.config_from_mega, "firmware": self.firmware,
            "status": self.status, "status_age_s": round(age, 2) if age is not None else None,
            "last_event": self.last_event, "alarm": self.alarm, "reboots": self.reboots,
            "measured": self.measured, "switch_test": self.switch_test,
            "stats": dict(self.stats, uptime_s=round(time.time() - self.stats["connected_at"])),
        }

    def close(self):
        self.alive = False
        try:
            self.port.close()
        except OSError:
            pass


# ---------- the Jetson itself ----------

class JetsonStats:
    """Reads the Jetson's health from /proc and /sys (works on any Linux; fields are missing elsewhere)."""

    def __init__(self):
        self.last_cpu = None

    @staticmethod
    def _read(path):
        try:
            with open(path) as f:
                return f.read()
        except (IOError, OSError):
            return None

    def _cpu_percent(self):
        text = self._read("/proc/stat")
        if not text:
            return None
        fields = [int(x) for x in text.split("\n", 1)[0].split()[1:]]
        idle, total = fields[3] + (fields[4] if len(fields) > 4 else 0), sum(fields)
        result = None
        if self.last_cpu:
            d_total, d_idle = total - self.last_cpu[0], idle - self.last_cpu[1]
            if d_total > 0:
                result = round(100.0 * (1 - d_idle / d_total), 1)
        self.last_cpu = (total, idle)
        return result

    def _temperatures(self):
        temps = {}
        for zone in sorted(glob.glob("/sys/class/thermal/thermal_zone*")):
            kind = (self._read(zone + "/type") or "").strip()
            value = self._read(zone + "/temp")
            if kind and value and value.strip().lstrip("-").isdigit():
                temps[kind] = round(int(value) / 1000.0, 1)
        return temps

    def _memory(self):
        text = self._read("/proc/meminfo")
        if not text:
            return None
        info = dict((k, int(v.split()[0])) for k, v in re.findall(r"(\w+):\s+(.+)", text))
        total, avail = info.get("MemTotal"), info.get("MemAvailable", info.get("MemFree"))
        if not total:
            return None
        return {"used_mb": round((total - avail) / 1024), "total_mb": round(total / 1024)}

    @staticmethod
    def _addresses():
        try:
            out = subprocess.check_output(["ip", "-4", "-o", "addr"], stderr=subprocess.DEVNULL, timeout=1).decode()
            return [m for m in re.findall(r"inet (\d+\.\d+\.\d+\.\d+)", out) if not m.startswith("127.")]
        except (OSError, subprocess.SubprocessError):
            return []

    def snapshot(self):
        load = self._read("/proc/loadavg")
        uptime = self._read("/proc/uptime")
        disk = os.statvfs("/")
        model = (self._read("/proc/device-tree/model") or "").strip("\x00\n ")
        temps = self._temperatures()
        return {
            "host": socket.gethostname(), "model": model or platform.machine(),
            "python": platform.python_version(), "addresses": self._addresses(),
            "cpu_percent": self._cpu_percent(), "load": load.split()[:3] if load else None,
            "temps_c": temps, "hottest_c": max(temps.values()) if temps else None,
            "memory": self._memory(),
            "disk_free_gb": round(disk.f_bavail * disk.f_frsize / 1e9, 1),
            "uptime_s": round(float(uptime.split()[0])) if uptime else None,
        }


# ---------- toolpaths ----------

LIMIT_TOL = 0.01   # same slack as the Mega: homing leaves theta a hair under its minimum (whole steps)


def check_point(cfg, theta, r):
    if not cfg["theta_min"] - LIMIT_TOL <= theta <= cfg["theta_max"] + LIMIT_TOL:
        return "theta %.3f outside %.0f..%.0f deg" % (theta, cfg["theta_min"], cfg["theta_max"])
    if not cfg["r_min"] - LIMIT_TOL <= r <= cfg["r_max"] + LIMIT_TOL:
        return "r %.3f outside %.0f..%.0f mm" % (r, cfg["r_min"], cfg["r_max"])
    return None


def read_path_file(path, cfg):
    """Points as (theta, r, feed or None)."""
    points = []
    with open(path) as f:
        for number, raw in enumerate(f, 1):
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            upper = line.upper()
            if re.match(r"^[TRF]", upper):
                prev = points[-1] if points else (0.0, 0.0, None)
                t = re.search(r"T\s*(-?[\d.]+)", upper)
                r = re.search(r"R\s*(-?[\d.]+)", upper)
                fd = re.search(r"F\s*(-?[\d.]+)", upper)
                point = (float(t.group(1)) if t else prev[0], float(r.group(1)) if r else prev[1],
                         float(fd.group(1)) if fd else None)
            else:
                parts = [p for p in re.split(r"[,\s]+", line) if p]
                if len(parts) not in (2, 3):
                    raise ValueError("line %d: expected 'theta,r' or 'theta,r,feed', got %r" % (number, raw.strip()))
                point = (float(parts[0]), float(parts[1]), float(parts[2]) if len(parts) == 3 else None)
            problem = check_point(cfg, point[0], point[1])
            if problem:
                raise ValueError("line %d: %s" % (number, problem))
            if point[2] is not None and not 1 <= point[2] <= 100:
                raise ValueError("line %d: feed must be 1 to 100" % number)
            points.append(point)
    return points


class PathRunner:
    """Streams a toolpath in a background thread. Each point is sent as soon
    as the previous one is queued, so the Mega always has the next moves and
    never stops between them."""

    def __init__(self, link):
        self.link = link
        self.thread = None
        self.stop_requested = False
        self.sent = 0
        self.total = 0
        self.error = None
        self.finished = False
        self.started_at = None
        self.ended_at = None

    @property
    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self, points, feed=None):
        if self.running:
            raise LinkError("a path is already running")
        for i, p in enumerate(points):
            problem = check_point(self.link.config, p[0], p[1])
            if problem:
                raise LinkError("point %d: %s" % (i + 1, problem))
        self.stop_requested = False
        self.sent, self.total, self.error, self.finished = 0, len(points), None, False
        self.started_at, self.ended_at = time.time(), None
        self.thread = threading.Thread(target=self._run, args=(points, feed), daemon=True)
        self.thread.start()

    def _run(self, points, feed):
        link = self.link
        try:
            done_before = link.done_count
            link.log("streaming %d points%s" % (len(points), " at %.0f%%" % feed if feed is not None else ""))
            if feed is not None:
                link.send("F %.0f" % feed)
            for theta, r, point_feed in points:
                if self.stop_requested:
                    return
                link.move(theta, r, point_feed, quiet=True)
                self.sent += 1
            link.log("all %d points queued, waiting for the arm to finish" % len(points))
            while not self.stop_requested and link.alive and link.done_count == done_before:
                time.sleep(0.05)
            if not self.stop_requested and link.alive:
                self.finished = True
                link.log("path done: %d points in %.1f s" % (len(points), time.time() - self.started_at))
        except LinkError as e:
            if self.stop_requested:
                link.log("path stopped after %d of %d points" % (self.sent, len(points)))
            else:
                self.error = str(e)
                link.log("path failed: %s" % e)
        finally:
            self.ended_at = time.time()

    def stop(self):
        """Stops at once: the Mega empties its queue and the arm stops where it is."""
        self.stop_requested = True
        self.link.stop()

    def snapshot(self):
        end = self.ended_at or time.time()
        return {"running": self.running, "sent": self.sent, "total": self.total, "error": self.error,
                "finished": self.finished, "seconds": round(end - self.started_at, 1) if self.started_at else None}


# ---------- command line ----------

def cmd_shell(link):
    print("type commands (HOME, HOME_T, HOME_R, SET_HOMED T 10 R 0, SWITCHES OFF, MEASURE_T, T 30 R 5 F 50, P, I, CLEAR); ? = status, ! = stop; empty line or Ctrl-D quits")
    while True:
        try:
            line = input("> ").strip()
        except EOFError:
            break
        if not line:
            break
        try:
            if line == "?":
                link.realtime("?")
                time.sleep(STATUS_PERIOD_S + 0.1)
                print("  " + " ".join("%s=%s" % kv for kv in sorted(link.snapshot()["status"].items())))
            elif line == "!":
                link.stop()
            else:
                reply = link.send(line)
                if reply == "ok" and line.upper().startswith(("T", "R", "F")):
                    print("< ok")   # the link logs every other answer itself
        except LinkError as e:
            print("error:", e)


def cmd_run(link, points):
    print("%d points" % len(points))
    runner = PathRunner(link)
    runner.start(points)
    try:
        while runner.running:
            runner.thread.join(0.5)
            st = link.snapshot()["status"]
            if st:
                print("\r  sent %d/%d  Mega queue %s  speed %s%%  theta %s r %s   " % (
                    runner.sent, runner.total, st.get("queue"), st.get("speed"), st.get("theta"), st.get("r")), end="")
                sys.stdout.flush()
        print()
    except KeyboardInterrupt:
        print("\nstopping")
        runner.stop()
        runner.thread.join()
    if runner.error:
        sys.exit(1)


def cmd_status(link):
    time.sleep(STATUS_PERIOD_S * 2 + 0.2)
    print(json.dumps({"mega": link.snapshot(), "jetson": JetsonStats().snapshot()}, indent=2))


# ---------- web UI ----------

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(HERE, "web")


def web_version():
    """Changes whenever a file in web/ changes: open pages reload when it does, so a
    deploy reaches the HDMI display and the console without anyone touching them.
    A fingerprint of every file's name, size and time, not the newest time: the
    Jetson's clock starts again from the same moment at every boot, so a file from
    an earlier boot can look newer than one copied now."""
    import hashlib
    h = hashlib.md5()
    try:
        for f in sorted(os.listdir(WEB)):
            st = os.stat(os.path.join(WEB, f))
            h.update(("%s:%d:%d;" % (f, st.st_size, int(st.st_mtime))).encode())
    except OSError:
        return ""
    return h.hexdigest()[:12]
TURN_PARAMS = os.path.join(HERE, "turn_params.json")   # the page turn's settings (Turn screen)
WEB_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
             ".css": "text/css; charset=utf-8", ".ttf": "font/ttf"}
# All the console screen may do: named intents, never raw commands or settings
CONSOLE_POSTS = ("/api/stop", "/api/release", "/api/session/start", "/api/session/pause", "/api/session/resume",
                 "/api/session/next", "/api/session/finish", "/api/session/answer", "/api/turn_page")
# bookcam actions that go through the camera gate; session_* only ever come from the Supervisor
CAM_SETUP = ("calibrate_background", "calibrate_book", "tune", "rescan", "read")
CAM_RESULTS = ("correct", "rebuild", "searchable")


class UIState:
    def __init__(self, port, fake, cam_url, reconnect_period=RECONNECT_PERIOD_S, save_dir=None):
        self.port_arg = port
        self.fake = fake
        self.link = None
        self.link_lock = threading.RLock()      # connect, disconnect and the reconnect watch, one at a time
        self.user_disconnected = False          # Disconnect was pressed: don't reconnect on our own
        self.reconnect_period = reconnect_period
        self.runner = None
        self.jetson = JetsonStats()
        self.log_lines = []
        self.log_lock = threading.Lock()
        self.cam = CamClient(cam_url)
        self.turner = TurnRunner(lambda: self.link, self.log, TURN_PARAMS)
        self.sup = Supervisor(lambda: self.link, lambda: self.runner, self.cam, self.log,
                              get_turner=lambda: self.turner, save_dir=save_dir,
                              is_recovering=lambda: self.stall["recovering"])
        self.keypad = KeypadUI(self)        # the number pad and the display on the machine
        # Restart on stall (the turn settings' restart_on_stall)
        self.stall_lock = threading.Lock()
        self.stall_times = []               # when recent restarts ran
        self.stall = {"recovering": False, "count": 0, "last": None, "note": None}

    def log(self, text):
        print(text)
        with self.log_lock:
            self.log_lines.append(time.strftime("%H:%M:%S ") + text)
            del self.log_lines[:-400]

    def connect(self, port=None):
        with self.link_lock:
            if (self.runner and self.runner.running) or self.turner.running:
                raise LinkError("stop the path or turn first")
            self.disconnect(by_user=False)
            self.link = MegaLink(port or self.port_arg, self.fake, self.log)
            self.link.on_event = self._on_link_event
            self.runner = PathRunner(self.link)
            self.user_disconnected = False

    def disconnect(self, by_user=False):
        with self.link_lock:
            if by_user:
                self.user_disconnected = True
            if self.link:
                try:
                    self.link.close()
                except OSError:
                    pass                          # the port is already gone (unplugged)
                self.link = None
                self.log("disconnected")

    # ----- reconnecting by itself -----
    def start_reconnect_watch(self):
        threading.Thread(target=self._reconnect_loop, daemon=True).start()

    def _reconnect_loop(self):
        """If the Mega drops off USB (a brown-out, a loose cable), it comes
        back as a new device, often under another name (ttyACM0 -> ttyACM1).
        Look for it every few seconds and open it again, unless Disconnect
        was pressed. Opening the port resets the Mega, so the arm must be
        homed again either way."""
        lost_since = None
        while True:
            time.sleep(self.reconnect_period)
            try:
                self._reconnect_once(lost_since)
                link = self.link
                if link and link.alive:
                    if lost_since is not None:
                        self.log("reconnected to the Mega on %s after %.0f s: home the arm before moving"
                                 % (link.port.path, time.time() - lost_since))
                        lost_since = None
                elif not self.user_disconnected and lost_since is None:
                    lost_since = time.time()
                    self.log("the Mega is gone (unplugged or browned out?): looking for it again every %.0f s"
                             % self.reconnect_period)
            except Exception as e:   # never let the watch die
                self.log("reconnect: %s" % e)

    def _reconnect_once(self, lost_since):
        with self.link_lock:
            link = self.link
            if self.user_disconnected or (link and link.alive):
                return
            if (self.runner and self.runner.running) or self.turner.running:
                return                            # they stop by themselves once the link is gone
            port = self.port_arg if self.port_arg and os.path.exists(self.port_arg) else None
            if not self.fake and port is None and not find_ports():
                return                            # nothing plugged in yet
            try:
                self.connect(port)
            except LinkError as e:
                if lost_since is None or time.time() - lost_since < self.reconnect_period * 1.5:
                    self.log("reconnect failed: %s" % e)

    def need_link(self):
        if not self.link or not self.link.alive:
            raise LinkError("not connected")
        return self.link

    def need_idle(self):
        link = self.need_link()
        if self.stall["recovering"]:
            raise LinkError("restarting after a θ stall: wait for it to finish")
        self.sup.gate()
        return link

    # ----- restart on stall -----
    # θ can stall on the left side, where the arm hangs toward the θ min
    # switch, and fall onto it. The Mega sees that as "ALARM limit/wrong_switch
    # theta_min" during a move, or (holding still, no alarm) as the switch
    # pressing while it thinks θ is well away from it. With restart_on_stall on,
    # instead of leaving the arm stopped: pump off, CLEAR, motors on, home θ
    # (it lies on its home switch, so homing is short; r keeps its homing), then
    # back to the rest pose. At most STALL_MAX_RESTARTS in STALL_WINDOW_S.
    def _on_link_event(self, link, kind, switch, pressed):
        if switch != "theta_min" or not pressed or link is not self.link or link.homing:
            return
        st = link.status
        if st.get("state") == "homing":
            return
        if kind == "switch":
            if "theta" not in str(st.get("homed", "")).split(","):
                return                    # not homed: the switch is expected anywhere
            if "theta" not in str(st.get("motors", "")).split(","):
                return                    # θ motor off (parked, or by hand): the arm may lean anywhere
            if st.get("theta", 0.0) < link.config.get("theta_min", 0.0) + STALL_SWITCH_MARGIN_DEG:
                return                    # it is next to the switch anyway
        where = "at θ %.1f°" % st["theta"] if isinstance(st.get("theta"), (int, float)) else ""
        if not self.turner.params.get("restart_on_stall"):
            self.log("θ stall? the θ min switch tripped %s. Turn on Restart on stall to recover by itself" % where)
            return
        threading.Thread(target=self._recover_stall, args=(kind, where), daemon=True).start()

    def _recover_stall(self, kind, where):
        if not self.stall_lock.acquire(False):
            return                        # already restarting
        try:
            now = time.time()
            self.stall_times = [t for t in self.stall_times if now - t < STALL_WINDOW_S]
            if len(self.stall_times) >= STALL_MAX_RESTARTS:
                self._stall_note("θ stalled %d times in %d min: not restarting again. Check the arm, then home it"
                                 % (len(self.stall_times) + 1, STALL_WINDOW_S // 60))
                return
            self.stall_times.append(now)
            self.stall["recovering"] = True
            self.log("θ stall: the θ min switch tripped %s (%s). Restart on stall: homing θ, then back to rest"
                     % (where, "alarm" if kind == "alarm" else "while holding"))
            link = self.link
            # let whatever was moving the arm end first
            if self.turner.running or (self.runner and self.runner.running):
                if self.turner.running:
                    self.turner.stop()
                if self.runner and self.runner.running:
                    self.runner.stop()
                self._stall_wait(lambda: not self.turner.running and not (self.runner and self.runner.running), 10)
            if not self._stall_wait(lambda: not self.sup.cycle_busy(), 20):
                self._stall_note("θ stall: the session's page cycle is still busy, so not restarting. Home by hand")
                return
            if self.sup.latched:
                self._stall_note("the emergency stop is on: not restarting after the θ stall")
                return
            if not link or not link.alive or link is not self.link:
                self._stall_note("the Mega is gone: not restarting after the θ stall")
                return
            link.pump(False)
            link.send("CLEAR")
            link.set_motors(True)
            # r in first (r stays homed: the alarm only un-homes θ), so θ can lift the arm
            r_homed = "r" in str(link.status.get("homed", "")).split(",")
            if r_homed and link.status.get("r", 0.0) > STALL_R_IN_MM + 0.5:
                self._stall_move(link, None, STALL_R_IN_MM, "pulling r in")
            link.home("T")
            if self.sup.latched:
                self._stall_note("the emergency stop came on: stopped after homing θ")
                return
            # back to rest: θ at the short r, then r out
            to = rest_pose(self.turner.params)
            feed = self.turner.params["return_speed"]
            if r_homed:
                self._stall_move(link, to[0], min(to[1], STALL_R_IN_MM), "θ to rest", feed)
                if self.sup.latched:
                    self._stall_note("the emergency stop came on: stopped on the way back to rest")
                    return
                self._stall_move(link, to[0], to[1], "r out to rest", feed)
            else:
                self._stall_move(link, to[0], None, "θ to rest (r is not homed, left where it is)", feed)
            self.stall["count"] += 1
            self.stall["last"] = time.strftime("%H:%M:%S")
            self._stall_note("θ stall at %s: θ homed again and the arm is back at rest" % self.stall["last"])
        except Exception as e:
            self._stall_note("θ stall: could not restart (%s). Clear the alarm and home by hand" % e)
        finally:
            self.stall["recovering"] = False
            self.stall_lock.release()

    def _stall_move(self, link, theta, r, what, feed=None):
        before = link.done_count
        link.move(theta, r, feed)
        if not self._stall_wait(lambda: link.done_count != before, 60):
            raise LinkError(what + " did not finish")

    def _stall_note(self, text):
        self.stall["note"] = text
        self.log(text)

    def _stall_wait(self, ok, seconds):
        deadline = time.time() + seconds
        while time.time() < deadline:
            if ok():
                return True
            time.sleep(0.05)
        return ok()


class Handler(BaseHTTPRequestHandler):
    state = None   # set in cmd_ui

    def log_message(self, *args):
        pass

    def _send(self, code, body, content_type="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _static(self, name):
        path = os.path.join(WEB, name)
        if name != os.path.basename(name) or not os.path.isfile(path):
            return self._send(404, {"error": "not found"})
        with open(path, "rb") as f:
            self._send(200, f.read(), WEB_TYPES.get(os.path.splitext(name)[1], "application/octet-stream"))

    def _cam(self, path, body=None):
        """Passes a request on to bookcam. Long timeout: a setup check takes a minute."""
        try:
            code, ctype, data = self.state.cam.request(path, body, timeout=180.0)
        except CamError as e:
            return self._send(502, {"error": str(e)})
        self._send(code, data, ctype)

    def do_GET(self):
        s = self.state
        url = urlsplit(self.path)
        if url.path == "/":
            self._static("index.html")
        elif url.path == "/console":
            self._static("console.html")
        elif url.path == "/panel":
            self._static("panel.html")
        elif url.path.startswith("/web/"):
            self._static(url.path[5:])
        elif url.path.startswith("/cam/"):
            self._cam(self.path[4:])
        elif url.path == "/api/state":
            # The view-only display can't stop anything, so it doesn't count as someone watching
            if parse_qs(url.query).get("client") != ["display"]:
                s.sup.touch()
            with s.log_lock:
                log = list(s.log_lines)
            link = s.link
            self._send(200, dict(s.sup.snapshot(), **{
                "connected": bool(link and link.alive),
                "mega": link.snapshot() if link else None,
                "config": link.config if link else DEFAULT_CONFIG,
                "runner": s.runner.snapshot() if s.runner else None,
                "turn": s.turner.snapshot(),
                "stall": dict(s.stall, on=bool(s.turner.params.get("restart_on_stall"))),
                "keypad": s.keypad.snapshot(),
                "jetson": s.jetson.snapshot(),
                "ports": ["fake"] if s.fake else find_ports(),
                "r0": R0_MM, "log": log, "web": web_version(),
            }))
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        s = self.state
        try:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) or b"{}"
            body = json.loads(raw.decode())
            client = self.headers.get("X-Client", "main")
            if client == "display":
                return self._send(403, {"error": "the display screen is view only"})
            if client == "console" and self.path not in CONSOLE_POSTS:
                return self._send(403, {"error": "not from the console screen"})
            # The keypad sends keys and nothing else; keypad_ui decides what each one may do
            if (client == "keypad") != (self.path == "/api/key"):
                return self._send(403, {"error": "keys come only from the keypad, and the keypad sends only keys"})
            sup = s.sup
            if self.path == "/api/key":
                s.keypad.handle(str(body.get("key", "")), str(body.get("event", "down")))
                self._send(200, {"ok": True})
            elif self.path == "/api/stop":     # first, and needs no link: the latch holds regardless
                self._send(200, sup.estop(client))
            elif self.path == "/api/release":
                self._send(200, sup.release())
            elif self.path == "/api/position_ok":
                self._send(200, sup.confirm_position())
            elif self.path == "/api/console":
                sup.console_on = bool(body.get("on"))
                self._send(200, {"ok": True})
            elif self.path == "/api/session/start":
                self._send(200, sup.start(body))
            elif self.path == "/api/session/pause":
                self._send(200, sup.pause())
            elif self.path == "/api/session/resume":
                self._send(200, sup.resume(body))
            elif self.path == "/api/session/next":
                self._send(200, sup.next_page())
            elif self.path == "/api/turn_page":
                # One press, one page turned by the arm: in a running session it is
                # then captured; with no session it is only turned
                if sup.session_active():
                    self._send(200, sup.turn_page())
                elif sup.s["state"] == "paused":
                    raise Busy("the session is paused: resume it first")
                else:
                    s.need_idle()
                    s.turner.start()
                    self._send(200, {"ok": True, "session": False})
            elif self.path == "/api/session/finish":
                self._send(200, sup.finish())
            elif self.path == "/api/save_pdf":         # copy a session's PDF to the scans folder
                out = sup.save_pdf(str(body.get("session") or ""))
                self._send(200 if out.get("path") else 409, out if out.get("path") else {"error": out["error"]})
            elif self.path == "/api/session/settings":
                self._send(200, sup.settings(body))
            elif self.path == "/api/session/answer":
                self._send(200, sup.answer(str(body.get("action"))))
            elif self.path.startswith("/cam/api/"):
                action = self.path.rsplit("/", 1)[-1]
                if action in CAM_SETUP:
                    sup.camera_gate()
                elif action not in CAM_RESULTS:
                    return self._send(403, {"error": "the session runs the camera"})
                self._cam(self.path[4:], raw)
            elif self.path == "/api/connect":
                sup.gate()       # opening the port resets the Mega
                s.connect(body.get("port"))
                self._send(200, {"ok": True})
            elif self.path == "/api/disconnect":
                sup.gate()
                s.disconnect(by_user=True)
                self._send(200, {"ok": True})
            elif self.path == "/api/command":
                self._send(200, {"reply": s.need_idle().send(str(body["line"]).strip())})
            elif self.path == "/api/measure":
                self._send(200, {"ok": True, "measured": s.need_idle().measure_theta()})
            elif self.path == "/api/theta_max":
                v = body.get("theta_max")
                self._send(200, {"ok": True, "theta_max": s.need_idle().set_theta_max(None if v is None else float(v))})
            elif self.path == "/api/home":
                s.need_idle().home(str(body.get("axes", "all")))
                self._send(200, {"ok": True})
            elif self.path == "/api/set_homed":
                t, r = body.get("theta"), body.get("r")
                s.need_idle().set_homed(None if t is None else float(t), None if r is None else float(r))
                self._send(200, {"ok": True})
            elif self.path == "/api/tune":
                values = body.get("values")
                if values is not None:
                    bad = [k for k in values if k not in TUNE_KEYS]
                    if bad:
                        raise LinkError("unknown tuning value: " + ", ".join(bad))
                s.need_idle().tune(values)
                self._send(200, {"ok": True})
            elif self.path == "/api/motors":
                axis = body.get("axis")
                s.need_idle().set_motors(bool(body.get("on")), None if axis in (None, "all") else str(axis))
                self._send(200, {"ok": True})
            elif self.path == "/api/pump":
                # Off always goes through (it is the safe way); on is refused
                # while the stop is latched or a turn or session owns the pump
                on = bool(body.get("on"))
                if on:
                    sup.pump_gate()
                s.need_link().pump(on)
                self._send(200, {"ok": True})
            elif self.path == "/api/turn/params":
                self._send(200, {"ok": True, "params": s.turner.set_params(body.get("params") or {})})
            elif self.path == "/api/turn/profile/save":
                name = s.turner.save_profile(body.get("name"), body.get("params"))
                self._send(200, {"ok": True, "name": name})
            elif self.path == "/api/turn/profile/load":
                self._send(200, {"ok": True, "params": s.turner.load_profile(body.get("name"))})
            elif self.path == "/api/turn/profile/delete":
                s.turner.delete_profile(body.get("name"))
                self._send(200, {"ok": True})
            elif self.path == "/api/turn/run":
                s.need_idle()
                s.turner.start(bool(body.get("step")), body.get("params"))
                self._send(200, {"ok": True})
            elif self.path in ("/api/turn/step", "/api/turn/continue", "/api/turn/abort"):
                if sup.latched:
                    raise Busy("the emergency stop is on: release it first")
                if sup.session_active() and self.path != "/api/turn/abort":
                    raise Busy("the session runs this turn")
                {"/api/turn/step": s.turner.step, "/api/turn/continue": s.turner.carry_on,
                 "/api/turn/abort": s.turner.abort}[self.path]()
                self._send(200, {"ok": True})
            elif self.path == "/api/park":
                s.need_idle()
                s.turner.park()
                self._send(200, {"ok": True})
            elif self.path == "/api/turn/find_spine":
                s.need_idle()
                s.turner.find_spine(body.get("params"))
                self._send(200, {"ok": True})
            elif self.path == "/api/wake":       # after a park: motors on, then home (one claim of the arm)
                link = s.need_idle()
                link.set_motors(True)
                link.home("all")
                self._send(200, {"ok": True})
            elif self.path == "/api/turn/rest":
                s.need_idle()
                s.turner.go_rest()
                self._send(200, {"ok": True})
            elif self.path == "/api/switch_test/reset":   # counters only, nothing moves
                s.need_link().reset_switch_test()
                self._send(200, {"ok": True})
            elif self.path == "/api/switches":
                s.need_idle().set_switches(bool(body.get("on")))
                self._send(200, {"ok": True})
            elif self.path == "/api/goto":
                link = s.need_idle()
                cfg = link.config
                # θ or r left out (or null) stays where it is: one axis can
                # move while the other is not homed
                t_in, r_in = body.get("theta"), body.get("r")
                theta = None if t_in in (None, "") else min(max(float(t_in), cfg["theta_min"]), cfg["theta_max"])
                r = None if r_in in (None, "") else min(max(float(r_in), cfg["r_min"]), cfg["r_max"])
                feed = body.get("feed")
                link.move(theta, r, float(feed) if feed else None)
                self._send(200, {"ok": True, "theta": theta, "r": r})
            elif self.path == "/api/run":
                s.need_idle()
                points = [(float(p[0]), float(p[1]), float(p[2]) if len(p) > 2 and p[2] is not None else None)
                          for p in body["points"]]
                if not points:
                    raise LinkError("the path is empty")
                feed = body.get("feed")
                s.runner.start(points, float(feed) if feed else None)
                self._send(200, {"ok": True})
            else:
                self._send(404, {"error": "not found"})
        except Busy as e:
            self._send(409, {"error": str(e)})
        except CamError as e:
            self._send(502, {"error": str(e)})
        except (LinkError, TurnError, ValueError, KeyError, TypeError) as e:
            self._send(400, {"error": str(e)})


class ThreadingServer(socketserver.ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def make_servers(hosts, http_port, log=print):
    """One server per address in "a,b". An address that isn't there right now
    (the USB link with the Mac unplugged) is skipped rather than fatal."""
    servers = []
    for h in [h.strip() for h in hosts.split(",") if h.strip()]:
        try:
            servers.append(ThreadingServer((h, http_port), Handler))
            log("listening on http://%s:%d" % (h, http_port))
        except OSError as e:
            log("cannot listen on %s:%d: %s" % (h, http_port, e.strerror or e))
    return servers


def cmd_ui(port, fake, host, http_port, cam_url, save_dir=None):
    state = UIState(port, fake, cam_url, save_dir=save_dir)
    Handler.state = state
    try:
        state.connect()
    except LinkError as e:
        state.log("not connected yet: %s" % e)
    state.start_reconnect_watch()
    servers = make_servers(host, http_port, state.log)
    if not servers:
        raise SystemExit("could not listen on any of: %s" % host)
    for srv in servers[1:]:
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    print("open http://%s:%d in a browser (Ctrl-C to quit)" % (servers[0].server_address[0], http_port))
    try:
        servers[0].serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if state.runner and state.runner.running:
            state.runner.stop()
        if state.turner.running:
            state.turner.stop()
        state.disconnect(by_user=True)   # and keep the reconnect watch from reopening it


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--port", help="serial port (default: the first of /dev/ttyACM*, /dev/cu.usbmodem*, ...)")
    parser.add_argument("--fake", action="store_true", help="simulated Mega, no hardware")
    sub = parser.add_subparsers(dest="mode")
    sub.add_parser("shell", help="type commands by hand")
    run = sub.add_parser("run", help="stream a toolpath file")
    run.add_argument("file")
    sub.add_parser("status", help="print the state of the Mega and the Jetson")
    ui = sub.add_parser("ui", help="web page with status, jog and paths")
    # 192.168.55.1 is the Jetson's address on the USB cable to the laptop, so
    # the page is not open to the rest of the network unless you ask for it
    # 192.168.55.1 for the Mac, 127.0.0.1 for the display on the Jetson itself
    ui.add_argument("--host", default="192.168.55.1,127.0.0.1",
                    help="addresses to serve on, comma separated (0.0.0.0 = every network)")
    ui.add_argument("--http-port", type=int, default=8000)
    ui.add_argument("--cam", default="http://127.0.0.1:8001,http://192.168.55.1:8001",
                    help="where bookcam.py serve answers; several, comma separated, are tried in order")
    ui.add_argument("--save-dir", help="where finished sessions' PDFs are saved (default ~/Documents/Scans)")
    args = parser.parse_args()

    if args.mode == "ui":
        cmd_ui(args.port, args.fake, args.host, args.http_port, args.cam, args.save_dir)
        return
    if args.mode not in ("shell", "run", "status"):
        parser.print_help()
        return
    try:
        # check the whole file before opening the port (opening resets the Mega)
        points = read_path_file(args.file, DEFAULT_CONFIG) if args.mode == "run" else None
        link = MegaLink(args.port, args.fake)
        if args.mode == "shell":
            cmd_shell(link)
        elif args.mode == "run":
            bad = [i for i, p in enumerate(points) if check_point(link.config, p[0], p[1])]
            if bad:
                raise ValueError("point %d is outside the Mega's limits" % (bad[0] + 1))
            cmd_run(link, points)
        else:
            cmd_status(link)
        link.close()
    except (LinkError, ValueError, OSError) as e:
        print("error:", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
