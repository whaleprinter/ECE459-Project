#!/usr/bin/env python3
"""Stands in for `bookcam.py serve`, so the app can be tried with no camera.

  python3 fake_cam.py [--port 8001] [--host 127.0.0.1] [--image frame.jpg]
  python3 arm_host.py --fake ui --host 127.0.0.1 --cam http://127.0.0.1:8001

Turn events come from SCRIPT below, then every capture is "ok". Results come
from one made-up session held in memory. Python 3.6, standard library.
"""
import argparse
import json
import os
import sys
import time
from urllib.parse import unquote
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn

CAPTURE_S = 2.0


class Cam:
    script = []            # kinds to return, in order, then "ok"
    capture_s = CAPTURE_S

    def __init__(self):
        self.name, self.left, self.turn, self.sheets = None, None, 0, []
        # what a cold "read" answers: a sure reading of pages 100 and 101
        self.read_reply = {"result": "pages 100 / 101 (read / read)", "guesses": [{"left": 100, "score": 0.9}],
                           "reading": {"left": 100, "right": 101, "left_src": "read", "right_src": "read"}}
        self.reads = []                    # the bodies of the reads asked for
        self.pdf = b"%PDF-1.4 fake session\n%%EOF\n"

    def turn_once(self, sheets):
        time.sleep(self.capture_s)
        self.sheets.append(sheets)
        kind = self.script.pop(0) if self.script else ("start" if self.turn == 0 else "ok")
        ev = {"expected_sheets": sheets}
        if kind == "no_book":
            self.turn += 1
            return {"turn": self.turn - 1, "kind": kind, "event": None, "reading": None, "pdf_pages": [], "seconds": 0.2}
        if kind == "no_turn":
            sheets = 0
        if kind == "extra":
            ev.update(extra_sheets=2, missing_pages=[self.left + 2, self.left + 3, self.left + 4, self.left + 5])
            sheets += 2
        self.left += 2 * sheets
        ev["left_now"] = self.left
        self.turn += 1
        src = "read" if kind in ("start", "ok") else None
        return {"turn": self.turn - 1, "kind": kind, "event": ev, "reading": {"left_src": src},
                "pdf_pages": [], "seconds": self.capture_s}


def make_handler(cam, image, sessions=None):
    results = None
    if sessions:    # a real sessions folder, for trying the Results view
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Testing", "jetson_vision"))
        import results
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, data, ctype="application/json"):
            if not isinstance(data, bytes):
                data = json.dumps(data).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/api/status":
                return self._send(200, {"name": cam.name})
            if path in ("/raw.jpg", "/view.jpg"):
                return self._send(200, image, "image/jpeg") if image else self._send(404, {"error": "no image"})
            if results and path == "/api/sessions":
                return self._send(200, results.list_sessions(sessions))
            if results and path.startswith("/api/session/"):
                return self._send(200, results.detail(sessions, unquote(path[13:])))
            if results and path.startswith("/file/"):
                name, sub = unquote(path[6:]).split("/", 1)
                with open(results.file_path(sessions, name, sub), "rb") as f:
                    return self._send(200, f.read(), "application/pdf" if sub.endswith(".pdf") else "image/jpeg")
            if path.startswith("/file/") and path.endswith("/session.pdf") and cam.pdf:
                return self._send(200, cam.pdf, "application/pdf")
            if path == "/api/sessions":
                return self._send(200, [{"name": "fake", "pages": 0, "captures": 0, "modified": 0}])
            if path.startswith("/api/session/"):
                return self._send(200, {"name": "fake", "pages": [], "captures": 0, "log": [], "files": [], "corrections": 0})
            self._send(404, {"error": "not found"})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            action = self.path.rsplit("/", 1)[-1]
            if results and action == "correct":
                return self._send(200, results.correct(sessions, body["session"], body["pdf_page"], body.get("value")))
            if action == "session_start":
                cam.name = body.get("name") or "fake"
                cam.left = body["first"] - body["first"] % 2
                cam.turn = 0
                return self._send(200, {"name": cam.name})
            if action == "session_turn":
                return self._send(200, cam.turn_once(int(body.get("sheets", 1))))
            if action == "session_finish":
                return self._send(200, {"name": cam.name})
            if action == "read":
                cam.reads.append(body)
                return self._send(200, cam.read_reply)
            self._send(200, {"ok": True, "result": "fake camera", "reading": {}})
    return H


class Server(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def serve(host="127.0.0.1", port=8001, image=None, cam=None, sessions=None):
    data = None
    if image:
        with open(image, "rb") as f:
            data = f.read()
    return Server((host, port), make_handler(cam or Cam(), data, sessions))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8001)
    ap.add_argument("--image", help="a JPEG to show as the live view")
    ap.add_argument("--sessions", help="a sessions folder to show under Results")
    ap.add_argument("--script", default="", help="turn events to return first, comma separated: no_book,extra")
    a = ap.parse_args()
    Cam.script = [k for k in a.script.split(",") if k]
    print("fake camera on http://%s:%d" % (a.host, a.port), flush=True)
    serve(a.host, a.port, a.image, sessions=a.sessions).serve_forever()
