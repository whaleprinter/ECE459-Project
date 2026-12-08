#!/usr/bin/env python3
"""Jetson side of step 7 (system plan step J1): drive the step07_serial sketch.

Talks to the Mega over USB serial with the step 7 line protocol:
  send "T <deg> R <mm>" or "P", one line at a time, wait for "ok", "err ..."
  or the position line before sending the next one.

Three ways to use it (Python 3.6, standard library only):
  python3 step07_host.py shell            type commands by hand
  python3 step07_host.py run path.csv     trace a toolpath file
  python3 step07_host.py ui               web page to draw and run toolpaths
                                          (open http://192.168.55.1:8000)
Add --fake to any of them to use a simulated Mega (no hardware needed).

Toolpath files: one point per line, "theta,r" (degrees, mm) or a step 7
command such as "T 30 R 5". Blank lines and lines starting with # are skipped.

Positions are the step 7 machine frame: the Mega counts from wherever the
arm was at power-up. Opening the port resets the Mega, so every connect
starts again from (0, 0). Power up / connect with the arm at that pose.
"""

import argparse
import glob
import json
import math
import os
import re
import select
import socketserver
import sys
import termios
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

# ======================= TUNE =======================
# Keep these the same as the TEMP_* limits and speeds in step07_serial.ino.
THETA_MIN_DEG = 0.0
THETA_MAX_DEG = 120.0
R_MIN_MM = 0.0
R_MAX_MM = 190.0
THETA_SPEED_DEG_S = 40.0     # only used by the simulator and time estimates
R_SPEED_MM_S = 10.0

# Distance from the pivot to the tool when the carriage is at r = 0. Only
# used to draw the real shape and to turn X/Y shapes into (theta, r).
# Placeholder until it is measured.
R0_MM = 60.0

BAUD = 115200
READY_TIMEOUT_S = 6.0        # the Mega resets when the port opens
MOVE_TIMEOUT_S = 60.0        # longest wait for one "ok"
# ====================================================

BAUD_CONSTANTS = {9600: termios.B9600, 57600: termios.B57600, 115200: termios.B115200}
POSITION_RE = re.compile(r"theta (-?[\d.]+) deg \((-?\d+) steps\), r (-?[\d.]+) mm \((-?\d+) steps\)")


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

    def write_line(self, text):
        data = (text + "\n").encode("ascii")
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
    """Answers like step07_serial, so the host can be tried without hardware."""

    def __init__(self):
        self.path = "fake"
        self.theta = 0.0
        self.r = 0.0
        self.replies = ["ready", "microstepping: theta 1/16 (65.64 steps/deg), r 1/2 (50.00 steps/mm)"]

    def write_line(self, text):
        self.replies.append(self._answer(text.strip().upper()))

    def _answer(self, line):
        if line == "P":
            return "theta %.3f deg (%d steps), r %.3f mm (%d steps)" % (
                self.theta, round(self.theta * 65.64), self.r, round(self.r * 50))
        if len(line) > 31:
            return "err line too long"
        target = {"T": self.theta, "R": self.r}
        seen = set()
        for axis, number in re.findall(r"([A-Z])\s*([^A-Z]*)", line):
            if axis not in target:
                return "err unknown command"
            if axis in seen:
                return "err axis given twice"
            try:
                target[axis] = float(number)
            except ValueError:
                return "err invalid number"
            seen.add(axis)
        if not seen:
            return "err unknown command"
        if not THETA_MIN_DEG <= target["T"] <= THETA_MAX_DEG:
            return "err theta out of range"
        if not R_MIN_MM <= target["R"] <= R_MAX_MM:
            return "err r out of range"
        seconds = max(abs(target["T"] - self.theta) / THETA_SPEED_DEG_S,
                      abs(target["R"] - self.r) / R_SPEED_MM_S)
        time.sleep(min(seconds + 0.05, 3.0))
        self.theta, self.r = target["T"], target["R"]
        return "ok"

    def read_line(self, timeout):
        return self.replies.pop(0) if self.replies else None

    def close(self):
        pass


class Step07Link:
    """One command at a time: send a line, wait for its one answer."""

    def __init__(self, port=None, fake=False, log=print):
        self.log = log
        self.lock = threading.Lock()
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
        self.log("opened %s, waiting for ready" % self.port.path)
        self._wait_ready()

    def _wait_ready(self):
        deadline = time.monotonic() + READY_TIMEOUT_S
        while time.monotonic() < deadline:
            line = self.port.read_line(deadline - time.monotonic())
            if line is None:
                break
            if line:
                self.log("< " + line)
            if line == "ready":
                # read the microstepping line that follows
                extra = self.port.read_line(0.5)
                if extra:
                    self.log("< " + extra)
                return
        raise LinkError("no 'ready' from the Mega; is step07_serial uploaded?")

    def send(self, command, timeout=MOVE_TIMEOUT_S):
        """Sends one line and returns the Mega's answer ("ok", "err ..." or the position)."""
        with self.lock:
            self.log("> " + command)
            self.port.write_line(command)
            while True:
                reply = self.port.read_line(timeout)
                if reply is None:
                    raise LinkError("no answer to '%s' after %.0f s" % (command, timeout))
                if reply:
                    self.log("< " + reply)
                    return reply

    def move(self, theta, r):
        reply = self.send("T %.3f R %.3f" % (theta, r))
        if reply != "ok":
            raise LinkError("move to (%.3f, %.3f) refused: %s" % (theta, r, reply))

    def position(self):
        """(theta deg, r mm) as the Mega reports it."""
        reply = self.send("P")
        m = POSITION_RE.search(reply)
        if not m:
            raise LinkError("unexpected position reply: " + reply)
        return float(m.group(1)), float(m.group(3))

    def close(self):
        self.port.close()


# ---------- toolpaths ----------

def check_point(theta, r):
    if not THETA_MIN_DEG <= theta <= THETA_MAX_DEG:
        return "theta %.3f outside %.0f..%.0f deg" % (theta, THETA_MIN_DEG, THETA_MAX_DEG)
    if not R_MIN_MM <= r <= R_MAX_MM:
        return "r %.3f outside %.0f..%.0f mm" % (r, R_MIN_MM, R_MAX_MM)
    return None


def read_path_file(path):
    points = []
    with open(path) as f:
        for number, raw in enumerate(f, 1):
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            upper = line.upper()
            if "T" in upper or "R" in upper:
                t = re.search(r"T\s*(-?[\d.]+)", upper)
                r = re.search(r"R\s*(-?[\d.]+)", upper)
                prev = points[-1] if points else (0.0, 0.0)
                point = (float(t.group(1)) if t else prev[0], float(r.group(1)) if r else prev[1])
            else:
                parts = [p for p in re.split(r"[,\s]+", line) if p]
                if len(parts) != 2:
                    raise ValueError("line %d: expected 'theta,r', got %r" % (number, raw.strip()))
                point = (float(parts[0]), float(parts[1]))
            problem = check_point(*point)
            if problem:
                raise ValueError("line %d: %s" % (number, problem))
            points.append(point)
    return points


def estimate_seconds(points, start=(0.0, 0.0)):
    total, prev = 0.0, start
    for p in points:
        total += max(abs(p[0] - prev[0]) / THETA_SPEED_DEG_S, abs(p[1] - prev[1]) / R_SPEED_MM_S)
        prev = p
    return total


class PathRunner:
    """Sends a toolpath point by point in a background thread."""

    def __init__(self, link):
        self.link = link
        self.thread = None
        self.stop_requested = False
        self.index = 0
        self.total = 0
        self.error = None

    @property
    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self, points):
        if self.running:
            raise LinkError("a path is already running")
        for i, p in enumerate(points):
            problem = check_point(*p)
            if problem:
                raise LinkError("point %d: %s" % (i + 1, problem))
        self.stop_requested = False
        self.index, self.total, self.error = 0, len(points), None
        self.thread = threading.Thread(target=self._run, args=(points,), daemon=True)
        self.thread.start()

    def _run(self, points):
        try:
            for i, (theta, r) in enumerate(points):
                if self.stop_requested:
                    self.link.log("stopped after %d of %d points" % (i, len(points)))
                    return
                self.index = i + 1
                self.link.move(theta, r)
            self.link.log("path done (%d points)" % len(points))
        except LinkError as e:
            self.error = str(e)
            self.link.log("path failed: %s" % e)

    def stop(self):
        # step 7 can't abort a move, so this stops after the current point
        self.stop_requested = True


# ---------- command line ----------

def cmd_shell(link):
    print("type step 7 commands (T 30, R 5, T 20 R 10, P); empty line or Ctrl-D quits")
    while True:
        try:
            line = input("> ").strip()
        except EOFError:
            break
        if not line:
            break
        try:
            link.send(line)
        except LinkError as e:
            print("error:", e)


def cmd_run(link, points):
    print("%d points, about %.0f s of motion (plus ramps)" % (len(points), estimate_seconds(points)))
    runner = PathRunner(link)
    runner.start(points)
    try:
        while runner.running:
            runner.thread.join(0.2)
    except KeyboardInterrupt:
        print("\nstopping after the current point...")
        runner.stop()
        runner.thread.join()
    if runner.error:
        sys.exit(1)


# ---------- web UI ----------

class UIState:
    def __init__(self, port, fake):
        self.port_arg = port
        self.fake = fake
        self.link = None
        self.runner = None
        self.log_lines = []
        self.log_lock = threading.Lock()

    def log(self, text):
        print(text)
        with self.log_lock:
            self.log_lines.append(text)
            del self.log_lines[:-300]

    def connect(self, port=None):
        if self.runner and self.runner.running:
            raise LinkError("stop the path first")
        if self.link:
            self.link.close()
            self.link = None
        self.link = Step07Link(port or self.port_arg, self.fake, self.log)
        self.runner = PathRunner(self.link)

    def need_link(self):
        if not self.link:
            raise LinkError("not connected")
        return self.link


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

    def do_GET(self):
        s = self.state
        if self.path in ("/", "/index.html"):
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html"), "rb") as f:
                self._send(200, f.read(), "text/html; charset=utf-8")
        elif self.path == "/api/status":
            runner = s.runner
            with s.log_lock:
                log = list(s.log_lines)
            self._send(200, {
                "connected": s.link is not None,
                "port": s.link.port.path if s.link else None,
                "running": bool(runner and runner.running),
                "index": runner.index if runner else 0,
                "total": runner.total if runner else 0,
                "error": runner.error if runner else None,
                "log": log,
            })
        elif self.path == "/api/config":
            self._send(200, {
                "theta_min": THETA_MIN_DEG, "theta_max": THETA_MAX_DEG,
                "r_min": R_MIN_MM, "r_max": R_MAX_MM, "r0": R0_MM,
                "theta_speed": THETA_SPEED_DEG_S, "r_speed": R_SPEED_MM_S,
                "ports": find_ports(), "fake": s.fake,
            })
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        s = self.state
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
            if self.path == "/api/connect":
                s.connect(body.get("port"))
                self._send(200, {"ok": True})
            elif self.path == "/api/command":
                if s.runner and s.runner.running:
                    raise LinkError("a path is running")
                self._send(200, {"reply": s.need_link().send(str(body["line"]))})
            elif self.path == "/api/run":
                s.need_link()
                points = [(float(t), float(r)) for t, r in body["points"]]
                if not points:
                    raise LinkError("the path is empty")
                s.runner.start(points)
                self._send(200, {"ok": True})
            elif self.path == "/api/stop":
                if s.runner:
                    s.runner.stop()
                self._send(200, {"ok": True})
            else:
                self._send(404, {"error": "not found"})
        except (LinkError, ValueError, KeyError, TypeError) as e:
            self._send(400, {"error": str(e)})


class ThreadingServer(socketserver.ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def cmd_ui(port, fake, host, http_port):
    state = UIState(port, fake)
    Handler.state = state
    try:
        state.connect()
    except LinkError as e:
        state.log("not connected yet: %s" % e)
    server = ThreadingServer((host, http_port), Handler)
    print("open http://%s:%d in a browser (Ctrl-C to quit)" % (host, http_port))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if state.runner:
            state.runner.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--port", help="serial port (default: first of %s)" % ", ".join(find_ports()) if find_ports() else "serial port")
    parser.add_argument("--fake", action="store_true", help="simulated Mega, no hardware")
    sub = parser.add_subparsers(dest="mode")
    sub.add_parser("shell", help="type commands by hand")
    run = sub.add_parser("run", help="trace a toolpath file")
    run.add_argument("file")
    ui = sub.add_parser("ui", help="web page to draw and run toolpaths")
    # 192.168.55.1 is the Jetson's address on the USB cable to the laptop, so
    # the page is not open to the rest of the network unless you ask for it
    ui.add_argument("--host", default="192.168.55.1", help="address to serve on (0.0.0.0 = every network)")
    ui.add_argument("--http-port", type=int, default=8000)
    args = parser.parse_args()

    if args.mode == "ui":
        cmd_ui(args.port, args.fake, args.host, args.http_port)
        return
    if args.mode not in ("shell", "run"):
        parser.print_help()
        return
    try:
        # check the whole file before opening the port (opening resets the Mega)
        points = read_path_file(args.file) if args.mode == "run" else None
        link = Step07Link(args.port, args.fake)
        if args.mode == "shell":
            cmd_shell(link)
        else:
            cmd_run(link, points)
    except (LinkError, ValueError, OSError) as e:
        print("error:", e)
        sys.exit(1)


if __name__ == "__main__":
    main()
