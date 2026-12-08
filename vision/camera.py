"""The overhead camera through V4L2.

Now an Arducam 16 MP (IMX298, UVC, USB 2.0). It streams MJPEG at 4656x3496,
10 fps; uncompressed YUYV at that size manages only 1 fps. Frames are taken as
raw JPEG bytes (CAP_PROP_CONVERT_RGB = 0, ~0.1 s each) and decoded only when
used (~0.3 s at full size on the Nano), so an idle server costs little.

Two sizes come out of it:
  work   1280x960, what detection, calibration (roi, background) and the setup
         check were built and tuned at: frame(), still()
  full   the sensor's size, for page crops and page numbers: still(full=True)
book.detect accepts either and returns coordinates in the size it was given.

The camera's autofocus hunts and settles badly on a flat page, so focus is
manual: focus_sweep() finds the sharpest setting on the book, and it is locked
with exposure, gain and white balance.

A camera without MJPEG (the old Logitech C260) still works, at 1280x960 YUYV.

OpenCV's default backend on the Jetson is GStreamer, and it breaks as soon as
a resolution is set, so the camera is always opened with CAP_V4L2. Controls are
set straight through V4L2 ioctls: OpenCV's property mapping covers only some.
"""
import fcntl
import glob
import os
import struct
import time

import cv2
import numpy as np

WORK = (1280, 960)

# V4L2 control ids (linux/v4l2-controls.h)
CIDS = {"brightness": 0x00980900, "contrast": 0x00980901, "saturation": 0x00980902,
        "auto_wb": 0x0098090c, "gamma": 0x00980910, "gain": 0x00980913, "power_line": 0x00980918,
        "wb": 0x0098091a, "sharpness": 0x0098091b, "backlight": 0x0098091c,
        "exposure_mode": 0x009a0901, "exposure": 0x009a0902, "exposure_priority": 0x009a0903,
        "focus": 0x009a090a, "auto_focus": 0x009a090c}
_QUERYCTRL, _G_CTRL, _S_CTRL = 0xC0445624, 0xC008561B, 0xC008561C
_QUERYCAP, _ENUM_FMT, _ENUM_SIZES = 0x80685600, 0xC0405602, 0xC02C564A
EXPOSURE_MANUAL, EXPOSURE_AUTO = 1, 3
LOCKED = ("exposure", "gain", "wb", "focus")  # what a camera lock fixes (those the camera has)
POWER_LINE_60HZ = 2
DEFAULT_FOCUS = 100  # sharpest on the cradle surface, 2026-11-15


class Controls:
    """Camera controls by name. The device can be opened for controls while
    OpenCV streams from it."""

    def __init__(self, index=0):
        self.fd = os.open("/dev/video%d" % index, os.O_RDWR)
        self._ranges = {}

    def range(self, name):
        if name not in self._ranges:
            buf = bytearray(struct.pack("II32siiiiIII", CIDS[name], 0, b"", 0, 0, 0, 0, 0, 0, 0))
            try:
                fcntl.ioctl(self.fd, _QUERYCTRL, buf)
                _, _, _, lo, hi, step, default, flags, _, _ = struct.unpack("II32siiiiIII", buf)
                self._ranges[name] = None if flags & 1 else \
                    {"min": lo, "max": hi, "step": step, "default": default}
            except OSError:
                self._ranges[name] = None
        return self._ranges[name]

    def has(self, name):
        return self.range(name) is not None

    def get(self, name):
        buf = bytearray(struct.pack("Ii", CIDS[name], 0))
        fcntl.ioctl(self.fd, _G_CTRL, buf)
        return struct.unpack("Ii", buf)[1]

    def set(self, name, value):
        r = self.range(name)
        if r is None:
            return None
        v = int(np.clip(int(round(value)), r["min"], r["max"]))
        try:
            fcntl.ioctl(self.fd, _S_CTRL, bytearray(struct.pack("Ii", CIDS[name], v)))
        except OSError:
            return None  # e.g. white balance while auto WB is on
        return v

    def close(self):
        os.close(self.fd)


def _fourccs(fd):
    out, i = {}, 0
    while True:
        buf = bytearray(struct.pack("III32sI16s", i, 1, 0, b"", 0, b""))
        try:
            fcntl.ioctl(fd, _ENUM_FMT, buf)
        except OSError:
            return out
        pf = struct.unpack("III32sI16s", buf)[4]
        sizes, j = [], 0
        while True:
            b2 = bytearray(struct.pack("III6I2I", j, pf, 0, *([0] * 8)))
            try:
                fcntl.ioctl(fd, _ENUM_SIZES, b2)
            except OSError:
                break
            v = struct.unpack("III6I2I", b2)
            if v[2] == 1:  # discrete
                sizes.append((v[3], v[4]))
            j += 1
        out[struct.pack("I", pf).decode()] = sizes
        i += 1


def find_camera():
    """The first /dev/videoN that captures video (the number changes when the
    camera is replugged)."""
    for path in sorted(glob.glob("/dev/video*"), key=lambda p: int(p[10:]) if p[10:].isdigit() else 99):
        try:
            fd = os.open(path, os.O_RDWR)
        except OSError:
            continue
        try:
            buf = bytearray(104)
            fcntl.ioctl(fd, _QUERYCAP, buf)
            caps = struct.unpack_from("I", buf, 88)[0]  # device_caps
            if caps & 0x1 and _fourccs(fd):            # V4L2_CAP_VIDEO_CAPTURE
                return int(path[10:])
        except OSError:
            pass
        finally:
            os.close(fd)
    raise RuntimeError("no camera found (is it plugged in?)")


def to_work(img):
    if (img.shape[1], img.shape[0]) == WORK or img.shape[1] <= WORK[0]:
        return img
    return cv2.resize(img, WORK, interpolation=cv2.INTER_AREA)


def sharpness(gray):
    """Focus measure: variance of the Laplacian (text edges)."""
    return float(cv2.Laplacian(gray, cv2.CV_32F).var())


class Camera:
    def __init__(self, index=None):
        self._fixed_index = index
        self._applied = {}
        self._open(index)

    def _open(self, index=None):
        self.index = find_camera() if index is None else index
        fd = os.open("/dev/video%d" % self.index, os.O_RDWR)
        try:
            formats = _fourccs(fd)
        finally:
            os.close(fd)
        mjpg = formats.get("MJPG") or []
        if mjpg:
            fourcc, size = "MJPG", max(mjpg, key=lambda s: s[0] * s[1])
        else:
            fourcc, size = "YUYV", WORK
        self.cap = cv2.VideoCapture(self.index, cv2.CAP_V4L2)
        if not self.cap.isOpened():
            raise RuntimeError("could not open /dev/video%d (is another program using it?)" % self.index)
        self.cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*fourcc))
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, size[0])
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, size[1])
        self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        self.size = (int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT)))
        self.raw_jpeg = fourcc == "MJPG" and self.cap.set(cv2.CAP_PROP_CONVERT_RGB, 0)
        for _ in range(5):  # first frames are slow and may be partial
            self.cap.read()
        self.ctl = Controls(self.index)
        self.ctl.set("power_line", POWER_LINE_60HZ)
        if self.ctl.has("auto_focus"):
            self.ctl.set("auto_focus", 0)
            self.ctl.set("focus", DEFAULT_FOCUS)

    # ------------------------------------------------------------ settings

    def lock(self, settings=None, settle=2.5, log=None):
        """Fixes exposure, gain, white balance (and focus) so the paper looks
        the same in every capture (auto exposure darkens the scene whenever
        the white book is in view). With no settings, lets auto mode settle on
        the current scene and locks manual settings that give the same
        picture; focus keeps its setting. Returns the settings used."""
        if settings is None:
            settings = self.match_auto(settle, log)
        self.apply(settings)
        return self.settings()

    def _look(self, settings=None):
        if settings is not None:
            self.apply(settings, settle_frames=4)
        f = to_work(self.full())[::4, ::4].reshape(-1, 3).astype(np.float32)
        b, g, r = f.mean(0)
        return float(f.mean()), float(np.log(b / max(g, 1))), float(np.log(r / max(g, 1)))

    def match_auto(self, settle=2.5, log=None):
        """This camera keeps reporting its old exposure and white balance while
        auto mode runs, so what auto chose cannot be read back. Instead: let
        auto settle, measure the picture (brightness, blue/green, red/green),
        then search the manual settings that reproduce it (~20 s)."""
        self.auto(settle)
        ref = [self._look() for _ in range(2)][-1]
        gain = self.ctl.get("gain") if self.ctl.has("gain") else 0
        er, wr = self.ctl.range("exposure"), self.ctl.range("wb")
        st = {"exposure": 300, "gain": gain, "wb": 5000 if wr is None else int(np.clip(5000, wr["min"], wr["max"]))}

        def fit_exposure():
            lo, hi = np.log(max(er["min"], 1)), np.log(er["max"])
            for _ in range(9):  # brightness rises with exposure: bisect in log
                mid = (lo + hi) / 2
                st["exposure"] = int(round(np.exp(mid)))
                m = self._look(st)[0]
                if log:
                    log("  exposure %4d  mean %.0f (auto %.0f)" % (st["exposure"], m, ref[0]))
                lo, hi = (mid, hi) if m < ref[0] else (lo, mid)

        def colour_err(w):
            st["wb"] = int(w)
            _, bg, rg = self._look(st)
            return (bg - ref[1]) ** 2 + (rg - ref[2]) ** 2

        fit_exposure()
        if wr is not None:
            ws = list(range(wr["min"], wr["max"] + 1, 400))
            errs = [colour_err(w) for w in ws]
            best = ws[int(np.argmin(errs))]
            fine = [w for w in range(best - 300, best + 301, 100) if wr["min"] <= w <= wr["max"]]
            errs = [colour_err(w) for w in fine]
            st["wb"] = fine[int(np.argmin(errs))]
            if log:
                log("  white balance %d K" % st["wb"])
            fit_exposure()  # white balance moves the brightness a little
        if self.ctl.has("focus"):
            st["focus"] = self.ctl.get("focus")
        return st

    def auto(self, settle=2.0):
        c = self.ctl
        c.set("exposure_mode", EXPOSURE_AUTO)
        c.set("auto_wb", 1)
        t0 = time.time()
        while time.time() - t0 < settle:
            self.grab()

    def settings(self):
        return {k: self.ctl.get(k) for k in LOCKED if self.ctl.has(k)}

    def apply(self, settings, settle_frames=4):
        """Manual mode with these settings (any of exposure, gain, wb, focus),
        then drops the frames taken before they applied."""
        self._applied.update({k: v for k, v in settings.items() if v is not None})
        c = self.ctl
        c.set("exposure_mode", EXPOSURE_MANUAL)
        c.set("auto_wb", 0)
        c.set("auto_focus", 0)
        c.set("exposure_priority", 0)  # keep the frame rate; don't stretch frames
        for k in LOCKED:
            if settings.get(k) is not None:
                c.set(k, settings[k])
        for _ in range(settle_frames):
            self.grab()

    def focus_sweep(self, region=None, log=None):
        """Sets the sharpest focus for what is in `region` (x, y, w, h in work
        pixels, e.g. the book; default: the middle of the frame) and returns
        it. `region` can also be a list of rectangles at different depths (the
        top and bottom edges of a curved spread): then the focus is the one
        that keeps the worst of them closest to its own best. Coarse steps
        over the near range, then fine ones (~10 s)."""
        if not self.ctl.has("focus"):
            return None
        W, H = self.size
        sx, sy = W / float(WORK[0]), H / float(WORK[1])
        regions = region if isinstance(region, list) else [region or (WORK[0] // 4, WORK[1] // 4,
                                                                      WORK[0] // 2, WORK[1] // 2)]
        boxes = [(int(x * sx), int(y * sy), int((x + w) * sx), int((y + h) * sy)) for x, y, w, h in regions]
        r = self.ctl.range("focus")
        seen = {}

        def at(f):
            f = int(np.clip(f, r["min"], r["max"]))
            if f not in seen:
                self.ctl.set("focus", f)
                for _ in range(3):  # the lens takes a few frames to move
                    self.grab()
                g = cv2.cvtColor(self.full(), cv2.COLOR_BGR2GRAY)
                seen[f] = [sharpness(g[y0:y1:2, x0:x1:2]) for x0, y0, x1, y1 in boxes]
                if log:
                    log("  focus %4d  sharpness %s" % (f, " ".join("%.0f" % v for v in seen[f])))

        def best():
            top = [max(v[i] for v in seen.values()) or 1.0 for i in range(len(boxes))]
            return max(seen, key=lambda f: min(v / t for v, t in zip(seen[f], top)))

        for f in range(1, 400, 32):   # past ~300 the lens focuses far away
            at(f)
        b = best()
        for f in range(b - 28, b + 29, 7):
            at(f)
        b = best()
        self.ctl.set("focus", b)
        for _ in range(3):
            self.grab()
        return b

    # ------------------------------------------------------------ frames

    def grab(self):
        if not self.cap.grab():
            self.read_raw()  # reconnects if the camera went away

    def reopen(self):
        """After a USB reset (the hub resets when the Mega or the motors glitch)
        the old handle only answers "No such device": open the camera again,
        wherever it now is, and put the last settings back."""
        try:
            self.close()
        except Exception:
            pass
        self._open(self._fixed_index)
        if self._applied:
            self.apply(dict(self._applied))

    def read_raw(self, retry=True):
        """The next frame as it came from the camera: JPEG bytes (1-row array)
        when raw_jpeg, else a decoded BGR frame. Reopens the camera once if
        the read fails."""
        ok, img = self.cap.read()
        if (not ok or img is None) and retry:
            for wait in (0.5, 2.0, 5.0):
                time.sleep(wait)
                try:
                    self.reopen()
                    return self.read_raw(retry=False)
                except (RuntimeError, OSError):
                    continue
        if not ok or img is None:
            raise RuntimeError("camera read failed")
        return img

    def decode(self, raw):
        if not self.raw_jpeg:
            return raw
        img = cv2.imdecode(raw.reshape(-1), cv2.IMREAD_COLOR)
        if img is None:
            raise RuntimeError("bad JPEG frame from the camera")
        return img

    def full(self):
        """The next frame at the sensor's size."""
        return self.decode(self.read_raw())

    def frame(self):
        """The next frame at work size (may be up to a frame old)."""
        return to_work(self.full())

    def still(self, average=None, full=False):
        """A fresh frame taken after this call: drops the buffered frames first,
        then averages a few frames to cut sensor noise (6 at work size, 3 at
        full size, where noise matters less and each frame costs more)."""
        if average is None:
            average = 3 if full else 6
        for _ in range(2):
            self.grab()
        total = None
        for _ in range(max(1, average)):
            f = self.full()
            if not full:
                f = to_work(f)
            total = f.astype(np.float32) if total is None else total + f
        return (total / max(1, average)).astype(np.uint8)

    def close(self):
        self.ctl.close()
        self.cap.release()


def average(frames):
    total = None
    for f in frames:
        total = f.astype(np.float32) if total is None else total + f
    return (total / len(frames)).astype(np.uint8)


def brightness(img):
    return float(img.mean())


def is_dark(img, level=8.0):
    """True when the lens sees (almost) nothing, e.g. the camera is not mounted."""
    return brightness(img) < level


def timestamp():
    return time.strftime("%Y-%m-%d %H:%M:%S")
