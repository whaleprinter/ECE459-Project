#!/usr/bin/env python3
"""Reads the USB number pad and sends each key to the app. Python 3.6,
standard library, Linux only.

  python3 -u keypad.py                 find the keypad, send keys to the app
  python3 -u keypad.py --list          list input devices and exit
  python3 -u keypad.py --device /dev/input/event2   use this device

It takes the keypad for itself (EVIOCGRAB), so its keys never type into the
desktop, and finds it again if it is unplugged. Every key goes to the app as
POST /api/key {"key": "KP5", "event": "down" | "repeat" | "up"}. While the
keypad is held, a heartbeat goes every 2 s: the app counts a working keypad
as a way to stop the arm. What each key does is in keypad_ui.py.

Reading /dev/input needs permission: install 99-page-turner-keypad.rules
(see docs/GUIDE.md). The keypad is matched by its USB vendor and product
(1c4f:0002 by default, the SIGMACHIP keypad).
"""
import argparse
import errno
import fcntl
import glob
import json
import os
import select
import struct
import sys
import time
import urllib.error
import urllib.request

EVENT = struct.Struct("llHHi")      # struct input_event on a 64-bit kernel: time, type, code, value
EV_KEY, EV_LED, LED_NUML = 0x01, 0x11, 0
EVIOCGRAB = 0x40044590              # _IOW('E', 0x90, int)
HEARTBEAT_S = 2.0
RESCAN_S = 2.0

# Linux key codes (input-event-codes.h) for every key a number pad can send
NAMES = {
    1: "ESC", 14: "BACKSPACE", 15: "TAB", 28: "ENTER", 55: "KPASTERISK", 69: "NUMLOCK",
    71: "KP7", 72: "KP8", 73: "KP9", 74: "KPMINUS", 75: "KP4", 76: "KP5", 77: "KP6", 78: "KPPLUS",
    79: "KP1", 80: "KP2", 81: "KP3", 82: "KP0", 83: "KPDOT", 96: "KPENTER", 98: "KPSLASH",
    102: "HOME", 103: "UP", 104: "PAGEUP", 105: "LEFT", 106: "RIGHT", 107: "END", 108: "DOWN",
    109: "PAGEDOWN", 110: "INSERT", 111: "DELETE", 117: "KPEQUAL", 121: "KPCOMMA", 140: "CALC",
    2: "1", 3: "2", 4: "3", 5: "4", 6: "5", 7: "6", 8: "7", 9: "8", 10: "9", 11: "0",
}
VALUES = {0: "up", 1: "down", 2: "repeat"}


def key_name(code):
    return NAMES.get(code, "KEY_%d" % code)


def decode(buf):
    """The key events in a read: [(name, down|up|repeat)]. Partial events stay unread."""
    out = []
    for i in range(0, len(buf) - EVENT.size + 1, EVENT.size):
        _, _, etype, code, value = EVENT.unpack_from(buf, i)
        if etype == EV_KEY and value in VALUES:
            out.append((key_name(code), VALUES[value]))
    return out


def devices():
    """[(path, name, vendor:product)] for every input device."""
    out = []
    for path in sorted(glob.glob("/dev/input/event*"), key=lambda p: int(p.rsplit("event", 1)[1])):
        base = "/sys/class/input/%s/device" % os.path.basename(path)
        try:
            with open(base + "/name") as f:
                name = f.read().strip()
            with open(base + "/id/vendor") as f:
                vid = f.read().strip()
            with open(base + "/id/product") as f:
                pid = f.read().strip()
        except OSError:
            continue
        out.append((path, name, "%s:%s" % (vid, pid)))
    return out


class Sender:
    def __init__(self, url, log):
        self.url, self.log, self.down = url.rstrip("/") + "/api/key", log, False

    def send(self, key, event):
        data = json.dumps({"key": key, "event": event}).encode()
        req = urllib.request.Request(self.url, data=data,
                                     headers={"Content-Type": "application/json", "X-Client": "keypad"})
        try:
            urllib.request.urlopen(req, timeout=3).read()
            if self.down:
                self.log("the app answers again")
            self.down = False
            return True
        except (urllib.error.URLError, OSError) as e:
            if not self.down:
                self.log("the app is not answering (%s): keys are dropped until it is back" % getattr(e, "reason", e))
            self.down = True
            return False


class Keypad:
    """The open device files of one keypad (a keypad can show up as several)."""

    def __init__(self, paths, log, grab=True):
        self.files, self.log = [], log
        for path in paths:
            try:
                f = open(path, "r+b", buffering=0)
            except OSError:
                try:
                    f = open(path, "rb", buffering=0)       # read-only still works, just no Num Lock light
                except OSError as e:
                    if e.errno in (errno.EACCES, errno.EPERM):
                        raise PermissionError("no permission to read %s: install 99-page-turner-keypad.rules" % path)
                    raise
            if grab:
                try:
                    fcntl.ioctl(f, EVIOCGRAB, 1)
                except OSError as e:
                    f.close()
                    raise OSError("cannot take %s for the keypad (%s): is something else holding it?" % (path, e))
            self.files.append(f)
        self.numlock_on()

    def numlock_on(self):
        """Some keypads switch to arrow codes when Num Lock is off: keep it on.
        Both kinds of code work anyway; this just keeps the light honest."""
        for f in self.files:
            try:
                f.write(EVENT.pack(0, 0, EV_LED, LED_NUML, 1) + EVENT.pack(0, 0, 0, 0, 0))
            except OSError:
                pass

    def close(self):
        for f in self.files:
            try:
                f.close()
            except OSError:
                pass
        self.files = []


def find(match, device, log):
    if device:
        return [device]
    found = [(p, n) for p, n, ids in devices() if ids == match or (match and match.lower() in n.lower())]
    return [p for p, _ in found]


def run(args, log=print):
    sender = Sender(args.app, log)
    pad, said = None, ""
    last_beat = 0.0
    while True:
        if pad is None:
            paths = find(args.match, args.device, log)
            try:
                if not paths:
                    raise OSError("no keypad %s found" % args.match)
                pad = Keypad(paths, log, grab=not args.no_grab)
                log("keypad ready: %s" % ", ".join(paths))
                said = ""
            except OSError as e:
                if str(e) != said:
                    log(str(e))
                    said = str(e)
                time.sleep(RESCAN_S)
                continue
        now = time.time()
        if now - last_beat >= HEARTBEAT_S:
            sender.send("", "heartbeat")
            last_beat = now
        try:
            ready, _, _ = select.select(pad.files, [], [], 0.5)
            for f in ready:
                buf = os.read(f.fileno(), EVENT.size * 64)
                if not buf:
                    raise OSError("the keypad went away")
                for name, event in decode(buf):
                    if name == "NUMLOCK":
                        pad.numlock_on()
                        continue
                    if args.verbose:
                        log("%s %s" % (name, event))
                    sender.send(name, event)
        except OSError as e:
            log("keypad lost (%s): looking for it again" % e)
            pad.close()
            pad = None
            time.sleep(RESCAN_S)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--app", default="http://127.0.0.1:8000", help="where the app answers")
    ap.add_argument("--match", default="1c4f:0002", help="the keypad's vendor:product, or part of its name")
    ap.add_argument("--device", help="a /dev/input/event* file to use instead of searching")
    ap.add_argument("--no-grab", action="store_true", help="don't take the keypad for itself (testing)")
    ap.add_argument("--verbose", action="store_true", help="print every key")
    ap.add_argument("--list", action="store_true", help="list input devices and exit")
    args = ap.parse_args()
    if args.list:
        for path, name, ids in devices():
            print("%-20s %-10s %s" % (path, ids, name))
        return
    try:
        run(args, lambda m: print(time.strftime("%H:%M:%S ") + m, flush=True))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    sys.exit(main())
