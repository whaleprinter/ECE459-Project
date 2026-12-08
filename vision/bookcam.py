#!/usr/bin/env python3
"""Overhead book camera: book edges, page numbers, session PDF.

  python3 bookcam.py snap [-o f.jpg]            one frame (+ overlay) to out/
  python3 bookcam.py calibrate background       empty cradle, no book
  python3 bookcam.py calibrate book [--width-mm W] [--single]
                                                book open in the cradle
  python3 bookcam.py detect [--image f.jpg]     book corners, gutter (JSON) + out/detect.jpg
  python3 bookcam.py read [--image f.jpg] [--expected LEFT]
                                                page numbers of the spread (JSON)
  python3 bookcam.py session start [NAME] [--first N --last N]
  python3 bookcam.py session turn [--sheets 1] [--image f.jpg]
  python3 bookcam.py session status | finish [--ocr]
  python3 bookcam.py tune [--full] [--no-apply] [--note TEXT]
                                                setup check: sweep test exposures, pick
                                                the best, report on mount/light/background
  python3 bookcam.py serve [--host 192.168.55.1 --port 8001]
                                                live view + buttons in a browser
  python3 bookcam.py selftest [--out DIR]       synthetic books through everything

Only one program can hold the camera: stop `serve` before using the
camera from the command line (or use the page's buttons).
"""
import argparse
import json
import os
import sys
import threading
import time

import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import book  # noqa: E402
import camera  # noqa: E402
import pagenum  # noqa: E402
import results  # noqa: E402
from camera import Camera  # noqa: E402
from session import Session  # noqa: E402

CALIB_PATH = os.path.join(HERE, "calib", "calib.json")
SESSIONS = os.path.join(HERE, "sessions")
OUT = os.path.join(HERE, "out")
# The camera looks at the book from the far side of the cradle: the live view
# (/view.jpg, /raw.jpg) is turned 180 degrees so the page reads right side up.
# /full.jpg and everything saved stay as the sensor sees them.
VIEW_ROTATE = True


def _print(obj):
    print(json.dumps(obj, indent=1, default=str))


def _calib():
    os.makedirs(os.path.dirname(CALIB_PATH), exist_ok=True)
    return book.load_calib(CALIB_PATH)


def _open_camera(args):
    """The camera with the exposure locked at book calibration, if there was one."""
    cam = Camera(args.cam)
    if _calib().get("camera"):
        cam.lock(_calib()["camera"])
    return cam


def _frame(args, cam=None):
    """A full-size still (or --image)."""
    if getattr(args, "image", None):
        img = cv2.imread(args.image)
        if img is None:
            raise SystemExit("cannot read " + args.image)
        return img
    if cam is not None:
        return cam.still(full=True)
    c = _open_camera(args)
    try:
        return c.still(full=True)
    finally:
        c.close()


def lock_for_book(cam, calib, log=None):
    """Book calibration's camera step: auto exposure and white balance settle
    on the book and are locked, then the focus is swept on the pages.
    Returns the locked settings."""
    cam.lock()
    det = book.detect(cam.still(), {k: v for k, v in calib.items() if k not in ("book", "roi", "paper", "background")})
    region = None
    if det.get("page_quad"):
        # Page numbers are printed at the top or the bottom edge, and a curved
        # spread puts those edges at other depths than its middle: focus for
        # the worst of the bands along the top and bottom of each page.
        # (cam.still() is a work-size frame: the detection is in work pixels)
        region = []
        for q in det.get("pages") or [det["page_quad"]]:
            q = np.float32(q)
            for a, b in ((0.0, 0.12), (0.88, 1.0)):
                band = [q[0] + a * (q[3] - q[0]), q[1] + a * (q[2] - q[1]),
                        q[1] + b * (q[2] - q[1]), q[0] + b * (q[3] - q[0])]
                region.append(cv2.boundingRect(np.float32(band)))
    cam.focus_sweep(region, log=log)
    return cam.settings()


def _current_session(create_args=None):
    ptr = os.path.join(SESSIONS, "current.txt")
    if create_args is not None:
        os.makedirs(SESSIONS, exist_ok=True)
        s = Session(SESSIONS, _calib(), create_args.name, create_args.first, create_args.last)
        with open(ptr, "w") as f:
            f.write(s.name)
        return s
    if not os.path.exists(ptr):
        raise SystemExit("no session: run `session start` first")
    with open(ptr) as f:
        return Session(SESSIONS, _calib(), f.read().strip())


# ---------------------------------------------------------------- calibration

def calibrate_background(frames, calib):
    book.calibrate_background(frames, calib)
    book.save_calib(calib, CALIB_PATH)
    return {"saved": os.path.join(calib["_dir"], "background.png")}


FLIP_SURE = 1.25  # ascender ratio this far from 1 (either way) decides orientation


def calibrate_book(img, calib, width_mm=None, single=False, cam_settings=None, flip=None):
    """flip: None = decide from the text when it is clear, else keep the last
    setting (the camera and cradle fix it, not the book); True/False = force."""
    layout = "single" if single else "spread"
    if cam_settings:
        calib["camera"] = cam_settings
    previous = bool(calib.pop("flip", False))
    det = book.calibrate_book(img, calib, layout)
    _, pages = book.crop_pages(img, det)
    _, up, down = pagenum.choose_flip(*pages)
    if flip is not None:
        how = "set"
    elif up >= FLIP_SURE or down >= FLIP_SURE:
        flip, how = down >= FLIP_SURE, "from text"
    else:
        flip, how = previous, "kept (text unclear)"
    if flip:
        calib["flip"] = True
        det = book.calibrate_book(img, calib, layout)
    if width_mm:
        calib["px_per_mm"] = round(det["size_px"][0] / float(width_mm), 4)
    book.save_calib(calib, CALIB_PATH)
    cv2.imwrite(os.path.join(calib["_dir"], "book_calibration.jpg"), book.draw(img, det))  # work size
    spread, _ = book.crop_pages(img, det)
    cv2.imwrite(os.path.join(calib["_dir"], "book_spread.jpg"), spread)
    return {"detection": det, "flip": bool(flip), "flip_how": how,
            "text_score_upright": up, "text_score_flipped": down,
            "calib": {k: v for k, v in calib.items() if not k.startswith("_")}}


class _NoLock:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def tune_camera(cam, calib, full=False, apply=True, note=None, lock=None, log=print):
    """Setup check (tune.py): sweeps test exposures with the book in view and,
    with apply, locks the best settings into the calibration."""
    import tune
    with lock or _NoLock():  # the sweep owns the camera until it is done
        trials, ref = tune.sweep(cam, calib, full=full, log=log)
        chosen = [t for t in trials if t["tag"] == "final"][-1]["settings"]
        if apply:
            cam.apply(chosen)
        elif calib.get("camera"):
            cam.apply(calib["camera"])
        else:
            cam.auto()
    rep = tune.report(trials, ref, calib, note)
    if apply:
        calib["camera"] = chosen
        book.save_calib(calib, CALIB_PATH)
    return {"run": rep["run"], "report": "/tune", "dir": rep["dir"], "settings": chosen, "applied": apply,
            "reading": rep["reading"], "trials": len(trials),
            "checks": ["%-4s %s: %s" % (c["status"].upper(), c["check"], c["value"]) for c in rep["checks"]]}


def read_now(img, calib, expected=None):
    """expected: the left page you think is showing. Without one this is a cold
    read: at ~7 px numbers that gives a short list, not a sure answer."""
    det = book.detect(img, calib)
    if not det["ok"]:
        return {"result": "no book: " + det["reason"]}
    pages = book.reading_pages(img, det)
    sides = ("left", "right") if len(pages) == 2 else ("single",)
    t = time.time()
    import digits
    r = pagenum.read_spread(pages, sides, expected_left=expected, knn=digits.DigitKNN(calib.get("_dir", ".")),
                            cold=expected is None)
    r.pop("_glyphs", None)
    if expected is None and r.get("left") is not None:
        # a page read on a cold read heads the guesses (whole-number matching
        # alone can rank a near neighbour, 362 for 352, above it)
        rest = [g for g in r.get("guesses") or [] if g["left"] != r["left"]]
        r["guesses"] = [{"left": r["left"], "score": r.get("confidence"), "src": "read"}] + rest[:4]
    guesses = [g["left"] for g in r.get("guesses", [])]
    if r.get("left") is not None:
        text = "pages %s / %s (%s / %s)" % (r["left"], r["right"], r["left_src"], r["right_src"])
    elif guesses:
        text = "not sure: left page may be " + ", ".join(str(g) for g in guesses)
    else:
        text = "no page number found"
    if expected is None and (r.get("left_src"), r.get("right_src")) != ("read", "read"):
        text += ". Give the expected left page for a sure answer."
    return {"result": text, "expected": expected, "guesses": r.get("guesses"), "seconds": round(time.time() - t, 2),
            "reading": {k: v for k, v in r.items() if k != "guesses"}}


# ---------------------------------------------------------------- web page

PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Book camera</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
body{font:14px system-ui,sans-serif;margin:12px;background:#f4f4f2;color:#222}
#wrap{display:flex;gap:14px;flex-wrap:wrap}img{max-width:100%%;width:760px;border:1px solid #999;background:#000}
.panel{background:#fff;border:1px solid #ccc;border-radius:6px;padding:10px;min-width:280px;max-width:420px}
button{margin:3px 2px;padding:6px 10px}input{width:70px}pre{white-space:pre-wrap;font-size:12px;max-height:420px;overflow:auto}
h3{margin:4px 0 8px}
</style></head><body>
<div id="wrap"><div><img id="v" src="/view.jpg"></div>
<div class="panel"><h3>Calibrate</h3>
<button onclick="act('calibrate_background')">Background (optional, no book)</button><br>
<button onclick="act('calibrate_book',{width_mm:+val('wmm')||null,flip:{auto:null,up:false,down:true}[document.getElementById('fl').value]})">Book (open, whole spread in view)</button>
<select id="fl"><option value="auto">orientation: auto</option><option value="up">upright</option><option value="down">upside down</option></select>
spread width mm <input id="wmm">
<h3>Session</h3>
name <input id="nm" style="width:120px"> starting p. <input id="fp"> last p. <input id="lp"><br>
<button onclick="act('session_start',{name:val('nm')||null,first:+val('fp')||null,last:+val('lp')||null})">Start</button>
<button onclick="act('session_turn',{sheets:+val('sh')})">Capture turn</button> sheets <input id="sh" value="1">
<button onclick="act('session_finish')">Finish</button>
<h3>Check</h3><button onclick="act('read',{expected:+val('xp')||null})">Read page numbers</button>
expected left p. <input id="xp">
<h3>Setup check</h3>
<button onclick="act('tune',{full:document.getElementById('tf').checked,apply:document.getElementById('ta').checked,note:val('tn')||null})">Run test exposures</button>
<a href="/tune" target="_blank">last report</a><br>
<label><input type="checkbox" id="ta" checked style="width:auto"> use the best settings</label>
<label><input type="checkbox" id="tf" style="width:auto"> full sweep (slower)</label><br>
note <input id="tn" style="width:220px" placeholder="e.g. black felt, lamp left">
<label><input type="checkbox" id="ov" checked style="width:auto"> overlay</label>
<pre id="out">%s</pre></div></div>
<script>
function val(i){return document.getElementById(i).value}
function act(a,b){document.getElementById('out').textContent=a+(a=='tune'?' ... (about a minute; the view pauses)':a=='read'&&!(b&&b.expected)?' ... (up to a minute with no expected page)':' ...');
 fetch('/api/'+a,{method:'POST',body:JSON.stringify(b||{})}).then(r=>r.json()).then(j=>{
 document.getElementById('out').textContent=JSON.stringify(j,null,1);
 if(a=='tune'&&j.report)window.open(j.report,'_blank')})}
var v=document.getElementById('v');function next(){v.src=(document.getElementById('ov').checked?'/view.jpg':'/raw.jpg')+'?'+Date.now()}
v.onload=function(){setTimeout(next,300)};v.onerror=function(){setTimeout(next,1500)};
</script></body></html>"""


def serve(args):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from socketserver import ThreadingMixIn
    from urllib.parse import unquote

    cam = _open_camera(args)
    lock = threading.Lock()
    capture_lock = threading.Lock()  # capture() writes the tracker and PDF: one at a time
    # The grab thread only keeps the newest raw frame (JPEG bytes, cheap);
    # frames are decoded when someone looks (~0.3 s each at 16 MP).
    latest = {"raw": cam.read_raw(), "n": 0, "view": None, "view_n": -1}
    state = {"session": None}

    def grab():
        while True:
            try:
                with lock:
                    raw = cam.read_raw()
            except RuntimeError:
                time.sleep(0.5)  # unplugged? keep the page up and say so
                latest["error"] = "camera read failed"
                continue
            latest.pop("error", None)
            latest["raw"], latest["n"] = raw, latest["n"] + 1

    threading.Thread(target=grab, daemon=True).start()

    def view_frame():
        """The newest frame at work size (decoded once per new frame)."""
        n, raw = latest["n"], latest["raw"]
        if latest["view_n"] != n:
            latest["view"], latest["view_n"] = camera.to_work(cam.decode(raw)), n
        return latest["view"]

    def still(full=True):
        """Averaged fresh frames: full size for reading, work size for calibration."""
        need = 3 if full else 6
        n = latest["n"] + 2  # skip what was already in flight
        frames = []
        while len(frames) < need:
            while latest["n"] < n:
                time.sleep(0.02)
            f = cam.decode(latest["raw"])
            frames.append(f if full else camera.to_work(f))
            n = latest["n"] + 1
        return camera.average(frames)

    def session():
        if state["session"] is None:
            ptr = os.path.join(SESSIONS, "current.txt")
            if os.path.exists(ptr):
                with open(ptr) as f:
                    state["session"] = Session(SESSIONS, _calib(), f.read().strip())
        return state["session"]

    def action(name, body):
        calib = _calib()
        if name == "correct":
            return results.correct(SESSIONS, body["session"], body["pdf_page"], body.get("value"))
        if name == "rebuild":
            return results.rebuild(SESSIONS, body["session"], calib.get("px_per_mm"))
        if name == "rescan":
            img = still()
            det = book.detect(img, calib)
            if not det["ok"]:
                return {"error": "no book: " + det["reason"]}
            return results.rescan(SESSIONS, body["session"], body["pdf_page"], book.crop_pages(img, det)[1])
        if name == "searchable":
            return Session(SESSIONS, calib, body["session"]).finish(ocr=True)
        if name == "calibrate_background":
            return calibrate_background([still(full=False) for _ in range(5)], calib)
        if name == "calibrate_book":
            with lock:  # let auto exposure settle on the book, keep it, focus on the pages
                settings = lock_for_book(cam, calib)
            return calibrate_book(still(), calib, body.get("width_mm"), cam_settings=settings,
                                  flip=body.get("flip"))
        if name == "read":
            s = session()
            # cold: no expected page (a new session that wasn't told where it starts),
            # rather than borrowing the last session's page
            expected = None if body.get("cold") else body.get("expected") or (s.tracker.s["last"] if s else None)
            return read_now(still(), calib, expected)
        if name == "tune":
            return tune_camera(cam, calib, full=bool(body.get("full")), apply=body.get("apply", True) is not False,
                               note=body.get("note"), lock=lock)
        if name == "session_start":
            ns = argparse.Namespace(name=body.get("name"), first=body.get("first"), last=body.get("last"))
            state["session"] = _current_session(ns)
            return state["session"].status()
        s = session()
        if s is None:
            return {"error": "no session: press Start"}
        if name == "session_turn":
            if not capture_lock.acquire(False):
                return {"error": "a capture is already running"}
            try:
                # prev_pages, not turn: a first capture that found no book still counts a turn
                sheets = 0 if not s.st.get("prev_pages") else int(body.get("sheets", 1))
                rec = s.capture(still(), sheets)
            finally:
                capture_lock.release()
            return {k: rec.get(k) for k in ("turn", "kind", "event", "reading", "pdf_pages", "seconds")}
        if name == "session_finish":
            return s.finish(ocr=bool(body.get("ocr")))
        return {"error": "unknown action " + name}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, data, ctype):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/":
                s = session()
                return self._send(200, (PAGE % json.dumps(s.status() if s else {}, indent=1)).encode(),
                                  "text/html; charset=utf-8")
            if path in ("/view.jpg", "/raw.jpg", "/full.jpg"):
                if path == "/full.jpg":  # the whole 16 MP frame, for checking focus
                    img = cam.decode(latest["raw"])
                else:
                    img = view_frame()
                if path == "/view.jpg":
                    det = book.detect(img, _calib())
                    img = book.draw(img, det, ["mean %.0f" % img.mean()] + ([latest["error"]] if latest.get("error") else []),
                                    rotate=VIEW_ROTATE)
                elif path == "/raw.jpg" and VIEW_ROTATE:
                    img = cv2.rotate(img, cv2.ROTATE_180)
                q = 92 if path == "/full.jpg" else 75
                return self._send(200, cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, q])[1].tobytes(),
                                  "image/jpeg")
            if path == "/tune" or path.startswith("/tune/"):
                import tune
                d = tune.latest(_calib()["_dir"])
                if d is None:
                    return self._send(404, b"no setup check yet: press Run test exposures", "text/plain")
                if path == "/tune":
                    with open(os.path.join(d, "report.json")) as f:
                        rep = json.load(f)
                    return self._send(200, tune.html(rep, "/tune/").encode(), "text/html; charset=utf-8")
                fn = os.path.join(d, os.path.basename(path))
                if os.path.isfile(fn):
                    with open(fn, "rb") as f:
                        data = f.read()
                    ctype = "image/jpeg" if fn.endswith(".jpg") else "image/png" if fn.endswith(".png") \
                        else "application/json"
                    return self._send(200, data, ctype)
            if path == "/api/status":
                s = session()
                return self._send(200, json.dumps(s.status() if s else {}).encode(), "application/json")
            if path == "/api/sessions":
                return self._send(200, json.dumps(results.list_sessions(SESSIONS)).encode(), "application/json")
            if path.startswith(("/api/session/", "/file/")):
                try:
                    if path.startswith("/api/session/"):
                        out = results.detail(SESSIONS, unquote(path[len("/api/session/"):]))
                        return self._send(200, json.dumps(out).encode(), "application/json")
                    name, sub = unquote(path[len("/file/"):]).split("/", 1)
                    fn = results.file_path(SESSIONS, name, sub)
                except ValueError as e:
                    return self._send(404, str(e).encode(), "text/plain")
                with open(fn, "rb") as f:
                    data = f.read()
                ctype = {".pdf": "application/pdf", ".jpg": "image/jpeg"}.get(os.path.splitext(fn)[1], "text/plain")
                return self._send(200, data, ctype)
            self._send(404, b"not found", "text/plain")

        def do_POST(self):
            name = self.path.split("?")[0].rsplit("/", 1)[-1]
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
                out = action(name, body)
            except Exception as e:  # report to the page rather than dropping the connection
                out = {"error": "%s: %s" % (type(e).__name__, e)}
            self._send(200, json.dumps(out, default=str).encode(), "application/json")

    class Server(ThreadingMixIn, HTTPServer):
        daemon_threads = True

    print("book camera on http://%s:%d" % (args.host, args.port), flush=True)
    Server((args.host, args.port), H).serve_forever()


# ---------------------------------------------------------------- self test

def selftest(args):
    import synth
    out = args.out or os.path.join("/tmp", "vision_selftest")
    os.makedirs(out, exist_ok=True)
    # (book style, first left page, upside down?, drop numbers on chapter pages?)
    # Numbers are read in the top and bottom bands only, so no side-margin style.
    # Fonts: book 0 is in the digit reader's training fonts, the others are not.
    books = [("bottom-outer", 46, False, False, "liberation/LiberationSerif-Regular.ttf"),
             ("top-outer", 120, True, False, "lyx/cmr10.ttf"),
             ("bottom-center", 8, False, True, "tlwg/Norasi.ttf"),
             ("bottom-outer", 300, True, False, "tlwg/Kinnari.ttf"),  # upside down, footer: like the cradle
             ("top-center", 18, False, False, "tlwg/Laksaman.ttf")]
    # (sheets actually turned, sheets the arm meant to turn, chapter opener on the left?)
    plan = [(0, 0, False), (1, 1, False), (1, 1, True), (3, 1, False), (0, 1, False), (1, 1, False)]
    empty = synth.empty_frame()
    totals = {"frames": 0, "read_ok": 0, "kind_ok": 0, "corner_err": [], "gutter_err": [], "secs": []}
    for bi, (style, start, flip, drop, font) in enumerate(books):
        synth.set_font("/usr/share/fonts/truetype/" + font)
        cdir = os.path.join(out, "book%d" % bi)
        os.makedirs(os.path.join(cdir, "calib"), exist_ok=True)
        cpath = os.path.join(cdir, "calib", "calib.json")
        for old in (cpath, os.path.join(cdir, "calib", "digits_book.npz")):
            if os.path.exists(old):
                os.remove(old)
        calib = book.load_calib(cpath)
        book.calibrate_background([empty] * 3, calib)
        left = start
        frames = []
        for ti, (turned, meant, chap) in enumerate(plan):
            left += 2 * turned
            spread, valid = synth.make_spread(left, style, seed=1000 * bi + left, chapter_left=chap,
                                              drop_chapter_numbers=drop)
            frame, gt = synth.scene(spread, valid, seed=100 * bi + ti, background=empty, flip=flip,
                                    cover=[(40, 30, 120), (90, 60, 20), (30, 80, 30), (60, 60, 60),
                                           (20, 20, 110)][bi])
            frames.append((frame, gt, left, turned, meant, chap))
            cv2.imwrite(os.path.join(cdir, "frame_%d.jpg" % ti), frame)
        global CALIB_PATH
        CALIB_PATH = cpath
        cal = calibrate_book(frames[0][0], calib)
        calib = book.load_calib(cpath)
        sess_root = os.path.join(cdir, "sessions")
        import shutil
        shutil.rmtree(sess_root, ignore_errors=True)
        s = Session(sess_root, calib, "test")
        print("\nbook %d: %s, numbers %s, start p.%d, %s, flip learned=%s (ascender ratio %.2f / %.2f)"
              % (bi, os.path.basename(font), style, start, "upside down" if flip else "upright", cal["flip"],
                 cal["text_score_upright"], cal["text_score_flipped"]))
        for ti, (frame, gt, left, turned, meant, chap) in enumerate(frames):
            rec = s.capture(frame, meant if ti else 0)
            totals["frames"] += 1
            det = book.detect(frame, calib)
            cerr = gerr = None
            if det["ok"]:
                cerr = float(np.max(np.hypot(*(np.array(det["page_quad"]) - np.array(gt["page_quad"])).T)))
                gerr = float(np.max(np.hypot(*(np.array(det["gutter"]) - np.array(gt["gutter"])).T)))
                totals["corner_err"].append(cerr)
                totals["gutter_err"].append(gerr)
            want_kind = "start" if ti == 0 else ("ok" if turned == meant else
                                                 "no_turn" if turned == 0 else "extra")
            got_left = rec.get("event", {}).get("left_now")
            rd = rec.get("reading") or {}
            totals["read_ok"] += got_left == left
            totals["kind_ok"] += rec["kind"] == want_kind
            totals["secs"].append(rec["seconds"])
            print("  turn %d: want L%-4d %-8s got L%-5s %-8s read %s/%s (%s/%s) corner err %s px gutter %s px  %.1fs"
                  % (ti, left, want_kind, got_left, rec["kind"], rd.get("left"), rd.get("right"),
                     rd.get("left_src"), rd.get("right_src"),
                     "-" if cerr is None else "%.1f" % cerr, "-" if gerr is None else "%.1f" % gerr,
                     rec["seconds"]))
        s.finish()
        print("  pdf: %s (%d pages)" % (s.pdf.path, s.pdf.page_count))
    n = float(totals["frames"])
    print("\nposition right %d/%d, event right %d/%d, corner error median %.1f max %.1f px, "
          "gutter error median %.1f max %.1f px, %.1f s per capture"
          % (totals["read_ok"], n, totals["kind_ok"], n, np.median(totals["corner_err"]),
             np.max(totals["corner_err"]), np.median(totals["gutter_err"]), np.max(totals["gutter_err"]),
             np.mean(totals["secs"])))


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--cam", type=int, default=None, help="/dev/videoN (default: the first camera found)")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("snap")
    p.add_argument("-o", "--out")
    p = sub.add_parser("calibrate")
    p.add_argument("what", choices=["background", "book"])
    p.add_argument("--image")
    p.add_argument("--width-mm", type=float)
    p.add_argument("--single", action="store_true", help="the camera sees one page, not a spread")
    p.add_argument("--flip", choices=("auto", "up", "down"), default="auto",
                   help="book orientation in the frame (auto keeps the last one unless the text is clear)")
    for name in ("detect", "read"):
        p = sub.add_parser(name)
        p.add_argument("--image")
        if name == "read":
            p.add_argument("--expected", type=int, help="the left page you think is showing")
    p = sub.add_parser("session")
    p.add_argument("action", choices=["start", "turn", "status", "finish"])
    p.add_argument("name", nargs="?")
    p.add_argument("--first", type=int)
    p.add_argument("--last", type=int)
    p.add_argument("--sheets", type=int)
    p.add_argument("--image")
    p.add_argument("--ocr", action="store_true")
    p = sub.add_parser("tune", help="setup check: sweep test exposures with the book in view")
    p.add_argument("--full", action="store_true", help="every exposure at gains 0, 32 and 64")
    p.add_argument("--no-apply", action="store_true", help="report only, keep the current settings")
    p.add_argument("--note", help="what changed in the setup, shown in the report")
    p = sub.add_parser("serve")
    p.add_argument("--host", default="192.168.55.1")
    p.add_argument("--port", type=int, default=8001)
    p = sub.add_parser("selftest")
    p.add_argument("--out")
    args = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)

    if args.cmd == "snap":
        img = _frame(args)
        path = args.out or os.path.join(OUT, "snap.jpg")
        cv2.imwrite(path, img)
        det = book.detect(img, _calib())
        cv2.imwrite(os.path.join(OUT, "snap_overlay.jpg"), book.draw(img, det))
        _print({"saved": path, "size": [img.shape[1], img.shape[0]], "mean": round(float(img.mean()), 1),
                "book": det})
    elif args.cmd == "calibrate":
        calib = _calib()
        if args.what == "background":
            if args.image:
                frames = [cv2.imread(args.image)]
            else:
                cam = _open_camera(args)
                frames = [cam.still() for _ in range(5)]  # work size, like detection
                cam.close()
            _print(calibrate_background(frames, calib))
        else:
            if args.image:
                _print(calibrate_book(_frame(args), calib, args.width_mm, args.single,
                                      flip={"auto": None, "up": False, "down": True}[args.flip]))
            else:
                cam = Camera(args.cam)
                settings = lock_for_book(cam, calib, log=print)
                img = cam.still(full=True)
                cam.close()
                _print(calibrate_book(img, calib, args.width_mm, args.single, cam_settings=settings,
                                      flip={"auto": None, "up": False, "down": True}[args.flip]))
    elif args.cmd == "detect":
        img = _frame(args)
        det = book.detect(img, _calib())
        cv2.imwrite(os.path.join(OUT, "detect.jpg"), book.draw(img, det))
        if det["ok"]:
            spread, pages = book.crop_pages(img, det)
            cv2.imwrite(os.path.join(OUT, "spread.jpg"), spread)
        _print(det)
    elif args.cmd == "read":
        _print(read_now(_frame(args), _calib(), args.expected))
    elif args.cmd == "session":
        if args.action == "start":
            _print(_current_session(args).status())
        else:
            s = _current_session()
            if args.action == "turn":
                rec = s.capture(_frame(args), args.sheets)
                _print({k: rec.get(k) for k in ("turn", "kind", "event", "reading", "pdf_pages", "seconds")})
            elif args.action == "status":
                _print(s.status())
            else:
                _print(s.finish(args.ocr))
    elif args.cmd == "tune":
        cam = Camera(args.cam)
        try:
            out = tune_camera(cam, _calib(), args.full, not args.no_apply, args.note)
        finally:
            cam.close()
        _print(out)
        print("report: " + os.path.join(out["dir"], "report.html"))
    elif args.cmd == "serve":
        serve(args)
    elif args.cmd == "selftest":
        selftest(args)
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
