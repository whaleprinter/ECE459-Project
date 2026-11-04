"""The overhead webcam (Logitech C260, 046d:081a) through V4L2.

OpenCV's default backend on the Jetson is GStreamer, and it breaks as soon as
a resolution is set, so the camera is always opened with CAP_V4L2. YUYV at
1280x960 (the sensor's maximum, 7.5 fps) gives clean stills; MJPEG is faster
but libjpeg prints "Corrupt JPEG data" warnings on most frames.

Exposure, gain and white balance are set straight through V4L2 ioctls
(Controls): OpenCV's property mapping covers only some of them, and gain left
on its last auto value adds noise.
"""
import fcntl
import os
import struct
import time

import cv2
import numpy as np

WIDTH, HEIGHT = 1280, 960

# V4L2 control ids (linux/v4l2-controls.h)
CIDS = {"brightness": 0x00980900, "contrast": 0x00980901, "saturation": 0x00980902,
        "auto_wb": 0x0098090c, "gain": 0x00980913, "power_line": 0x00980918,
        "wb": 0x0098091a, "sharpness": 0x0098091b, "backlight": 0x0098091c,
        "exposure_mode": 0x009a0901, "exposure": 0x009a0902, "exposure_priority": 0x009a0903}
_QUERYCTRL, _G_CTRL, _S_CTRL = 0xC0445624, 0xC008561B, 0xC008561C
EXPOSURE_MANUAL, EXPOSURE_AUTO = 1, 3
LOCKED = ("exposure", "gain", "wb")      # what a camera lock fixes


class Controls:
    """Camera controls by name. The device can be opened for controls while
    OpenCV streams from it."""

    def __init__(self, index=0):
        self.fd = os.open("/dev/video%d" % index, os.O_RDWR)

    def range(self, name):
        buf = bytearray(struct.pack("II32siiiiIII", CIDS[name], 0, b"", 0, 0, 0, 0, 0, 0, 0))
        fcntl.ioctl(self.fd, _QUERYCTRL, buf)
        _, _, _, lo, hi, step, default, _, _, _ = struct.unpack("II32siiiiIII", buf)
        return {"min": lo, "max": hi, "step": step, "default": default}

    def get(self, name):
        buf = bytearray(struct.pack("Ii", CIDS[name], 0))
        fcntl.ioctl(self.fd, _G_CTRL, buf)
        return struct.unpack("Ii", buf)[1]

    def set(self, name, value):
        fcntl.ioctl(self.fd, _S_CTRL, bytearray(struct.pack("Ii", CIDS[name], int(round(value)))))

    def close(self):
        os.close(self.fd)


class Camera:
    def __init__(self, index=0, width=WIDTH, height=HEIGHT, fourcc="YUYV"):
        self.index = index
        self.cap = cv2.VideoCapture(index, cv2.CAP_V4L2)
        if not self.cap.isOpened():
            raise RuntimeError("could not open /dev/video%d (is another program using it?)" % index)
        self.cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*fourcc))
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        self.size = (int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
                     int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT)))
        for _ in range(10):  # let auto exposure settle
            self.cap.read()
        self.ctl = Controls(index)

    def lock(self, settings=None, settle=2.0):
        """Fixes exposure, gain and white balance so the paper looks the same
        in every capture (auto exposure darkens the scene whenever the white
        book is in view). With no settings, lets auto mode settle on the
        current scene and locks what it chose. Returns the settings used."""
        if settings is None:
            self.auto(settle)
            settings = self.settings()
        self.apply(settings)
        return settings

    def auto(self, settle=2.0):
        c = self.ctl
        c.set("exposure_mode", EXPOSURE_AUTO)
        c.set("auto_wb", 1)
        t0 = time.time()
        while time.time() - t0 < settle:
            self.cap.read()

    def settings(self):
        return {k: self.ctl.get(k) for k in LOCKED}

    def apply(self, settings, settle_frames=4):
        """Manual mode with these settings (any of exposure, gain, wb), then
        drops the frames taken before they applied."""
        c = self.ctl
        c.set("exposure_mode", EXPOSURE_MANUAL)
        c.set("auto_wb", 0)
        c.set("exposure_priority", 0)  # keep the frame rate; don't stretch frames
        for k in LOCKED:
            if settings.get(k) is not None:
                c.set(k, settings[k])
        for _ in range(settle_frames):
            self.cap.read()

    def frame(self):
        """The next frame from the stream (may be up to a frame old)."""
        ok, img = self.cap.read()
        if not ok:
            raise RuntimeError("camera read failed")
        return img

    def still(self, average=6):
        """A fresh frame taken after this call: drops the buffered frames first,
        then averages `average` frames to cut sensor noise."""
        for _ in range(3):
            self.cap.grab()
        frames = [self.frame().astype(np.float32) for _ in range(max(1, average))]
        return (sum(frames) / len(frames)).astype(np.uint8)

    def close(self):
        self.ctl.close()
        self.cap.release()


def brightness(img):
    return float(img.mean())


def is_dark(img, level=8.0):
    """True when the lens sees (almost) nothing, e.g. the camera is not mounted."""
    return brightness(img) < level


def timestamp():
    return time.strftime("%Y-%m-%d %H:%M:%S")
