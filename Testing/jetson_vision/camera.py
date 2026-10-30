"""The overhead webcam (Logitech C260, 046d:081a) through V4L2.

OpenCV's default backend on the Jetson is GStreamer, and it breaks as soon as
a resolution is set, so the camera is always opened with CAP_V4L2. YUYV at
1280x960 (the sensor's maximum, 7.5 fps) gives clean stills; MJPEG is faster
but libjpeg prints "Corrupt JPEG data" warnings on most frames.
"""
import time

import cv2
import numpy as np

WIDTH, HEIGHT = 1280, 960


class Camera:
    def __init__(self, index=0, width=WIDTH, height=HEIGHT, fourcc="YUYV"):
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

    def frame(self):
        """The next frame from the stream (may be up to a frame old)."""
        ok, img = self.cap.read()
        if not ok:
            raise RuntimeError("camera read failed")
        return img

    def still(self, average=2):
        """A fresh frame taken after this call: drops the buffered frames first,
        then averages `average` frames to cut sensor noise."""
        for _ in range(3):
            self.cap.grab()
        frames = [self.frame().astype(np.float32) for _ in range(max(1, average))]
        return (sum(frames) / len(frames)).astype(np.uint8)

    def close(self):
        self.cap.release()


def brightness(img):
    return float(img.mean())


def is_dark(img, level=8.0):
    """True when the lens sees (almost) nothing, e.g. the camera is not mounted."""
    return brightness(img) < level


def timestamp():
    return time.strftime("%Y-%m-%d %H:%M:%S")
