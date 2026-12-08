"""One owner for the arm and the reading session. Python 3.6, standard library.

The Mega's `!` stops the arm but does not stay stopped, and nothing stops two
screens from both sending moves. This module sits in front of every motion and
setup request:

  - gate(): refuses with Busy (HTTP 409) while the stop is latched, a session
    owns the arm, a path runs, or the Mega is moving. The check and the claim
    are one step, so two screens cannot both get through.
  - estop(): sends `!` first and latches. Nothing moves until release().
  - the session: timer, turn, settle, capture, read. Pause only takes effect
    between turns (the Mega has no feed hold).

Camera work lives in bookcam.py, a separate process, so a slow page read can
never delay the stop. A turn is the staged page turn in page_turn.py (touch
search, bulge, suction sweep), set up on the Turn screen. Until "Use for
session turns" is ticked there, the session runs by hand: Next page means
"I turned it, capture now".
"""
import json
import os
import socket
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import quote

CLAIM_S = 0.4          # covers the gap before the Mega's status says it is moving
STATUS_STALE_S = 1.5
CLIENT_TIMEOUT_S = 6.0  # no screen polling for this long: hold the session
SETTLE_S = 2.0         # not measured yet: the page must be still for the whole still
READING_AFTER_S = 1.5  # the still takes about 1.2 s, then the number is read
CAPTURE_TIMEOUT_S = 120.0
IDLE_WAIT_S = 3.0
REVIEW_STREAK = 3      # this many unsure readings in a row: position is only assumed

REVIEW_KINDS = ("suspect", "unread")
# Turn page (the keypad's +) turns whatever the page numbers say: these questions
# step aside for it, and a turn it starts only stops for these (the book is not
# in view, or the page image did not change)
TURN_CLEARS = ("no_turn", "turn_failed", "extra", "backward", "short", "unsure")
TURN_HOLDS = ("no_book", "no_turn")
FLAG_KINDS = ("no_book", "no_turn", "extra", "backward", "short", "suspect", "unread")


class Busy(Exception):
    """The request is valid but cannot run now (HTTP 409)."""


class CamError(Exception):
    pass


class CamClient:
    """Talks to `bookcam.py serve`. base may list several addresses, comma
    separated: the first that answers is used until it stops answering."""

    def __init__(self, base):
        self.bases = [b.strip().rstrip("/") for b in base.split(",") if b.strip()]
        self.base = self.bases[0]

    def request(self, path, body=None, timeout=5.0):
        """Returns (status, content type, bytes). body=None is a GET."""
        data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
        last = None
        for base in [self.base] + [b for b in self.bases if b != self.base]:
            req = urllib.request.Request(base + path, data=data)
            try:
                with urllib.request.urlopen(req, timeout=timeout) as res:
                    self.base = base
                    return res.status, res.headers.get("Content-Type", "application/octet-stream"), res.read()
            except urllib.error.HTTPError as e:
                self.base = base
                return e.code, e.headers.get("Content-Type", "text/plain"), e.read()
            except (urllib.error.URLError, OSError) as e:
                last = e
                if isinstance(getattr(e, "reason", None), socket.timeout) or isinstance(e, socket.timeout):
                    break    # it answered too slowly: trying elsewhere would repeat the request
        raise CamError("camera not answering: %s" % getattr(last, "reason", last))

    def post(self, action, body=None, timeout=CAPTURE_TIMEOUT_S):
        _, _, data = self.request("/api/" + action, body or {}, timeout)
        try:
            out = json.loads(data.decode())
        except ValueError:
            raise CamError("camera sent an unreadable reply")
        if isinstance(out, dict) and out.get("error"):
            raise CamError(out["error"])
        return out

    def ok(self):
        try:
            return self.request("/api/status", timeout=1.5)[0] == 200
        except CamError:
            return False


def attention(kind, rec=None):
    """What a person has to decide. Both screens draw this as it stands."""
    ev = (rec or {}).get("event") or {}
    retry_turn = [("retry", "Try the turn again"), ("hand", "I turned it by hand")]
    hold = ("hold", "Hold here")
    if kind == "no_book":
        return _att(kind, "The camera cannot find the book.",
                    "Nothing was saved. Clear the view or fix the light, then capture again. "
                    "If the light changed, run the setup check under Camera.", [("retry", "Capture again"), hold])
    if kind == "no_turn":
        return _att(kind, "The page did not turn.", "The same page is still showing, so it was not added twice.",
                    retry_turn + [hold])
    if kind == "turn_failed":
        return _att(kind, "The turn did not finish.",
                    (rec or {}).get("error") or "Check the page and that nothing is caught.", retry_turn + [hold])
    if kind == "extra":
        pages = ev.get("missing_pages") or []
        extra = ev.get("extra_sheets") or 0
        where = "Pages %s to %s were not scanned." % (pages[0], pages[-1]) if pages else "Some pages were not scanned."
        return _att(kind, "%g extra sheet%s turned." % (extra, "" if extra == 1 else "s"),
                    where + " Hold here to turn back by hand, or leave the gap in the PDF.",
                    [("accept", "Leave the gap"), hold])
    if kind in ("backward", "short"):
        return _att(kind, "The book is not where it should be.",
                    "It now shows page %s. Carry on from there, or hold and put it right by hand."
                    % ev.get("left_now"), [("accept", "Carry on"), hold])
    if kind == "unsure":
        return _att(kind, "Page numbers are not being read.",
                    "The last few pages are assumed, not read. Check the page number on the book.",
                    [("accept", "Carry on"), hold])
    if kind == "camera":
        return _att(kind, "The camera did not answer.", (rec or {}).get("error") or "Check that bookcam is running.",
                    [("retry", "Capture again"), hold])
    if kind == "link":
        return _att(kind, "Lost contact with the arm.",
                    "The stop cannot reach it, and up to 31 queued moves may still run, so keep clear.", [hold])
    if kind == "mega_reset":
        return _att(kind, "The Mega restarted.", "It no longer knows where the arm is. Set it up again under Arm.",
                    [hold])
    if kind == "first_page":
        guesses = (rec or {}).get("guesses") or []
        body = ("The camera is not sure. It may be one of these, or type it." if guesses
                else (rec or {}).get("why") or "The camera could not read a page number. Type it.")
        return _att(kind, "Which page is the book open at?", body,
                    [("first:%d" % g, "Start at page %d" % g) for g in guesses]
                    + [("type", "Type the page"), ("again", "Read it again"), ("cancel", "Cancel")])
    return _att(kind, "The session needs you.", "", [hold])


def _att(kind, title, body, actions):
    return {"kind": kind, "title": title, "body": body, "actions": [{"id": a, "label": b} for a, b in actions]}


class Supervisor:
    def __init__(self, get_link, get_runner, cam, log=print, get_turner=None,
                 settle_s=SETTLE_S, client_timeout_s=CLIENT_TIMEOUT_S, save_dir=None, is_recovering=None):
        self.get_link, self.get_runner, self.cam, self.log = get_link, get_runner, cam, log
        # true while the app restarts after a θ stall (arm_host.UIState): no new cycle then
        self.is_recovering = is_recovering or (lambda: False)
        # where a finished session's PDF is saved, named after the session
        self.save_dir = save_dir or os.path.join(os.path.expanduser("~"), "Documents", "Scans")
        self.pending_start = None         # the settings of a start waiting for its first page
        self.get_turner = get_turner or (lambda: None)
        self.settle_s, self.client_timeout_s = settle_s, client_timeout_s
        self.lock = threading.RLock()     # never held across serial or camera calls
        self.latched = False
        self.doubt = False                # a hard stop may have lost steps
        self.stop_source = None
        self.stop_reached = None
        self.claim_until = 0.0
        self.console_on = True
        self.last_client = 0.0
        self.cam_ok = False
        self.seen_link = None
        self.seen_any_link = False        # the first link is not a restart
        self.seen_reboots = 0
        self.cycle = None
        self.s = self._blank()
        self.alive = True
        threading.Thread(target=self._watch, daemon=True).start()

    @staticmethod
    def _blank():
        return {"state": "idle", "phase": "waiting", "name": None, "first": None, "last": None, "left": None,
                "turn": -1, "interval": 45, "sheets": 1, "timer_on": True, "deadline": None, "attention": None,
                "turns": [], "retry_sheets": 0, "unsure": 0}

    # ----- status -----
    def link_state(self):
        link = self.get_link()
        if link is None or not link.alive:
            return "lost"
        age = time.time() - link.status_time if link.status_time else None
        return "stale" if age is None or age > STATUS_STALE_S else "good"

    def mega_moving(self):
        link = self.get_link()
        return bool(link and link.alive and self.link_state() == "good"
                    and link.status.get("state") in ("run", "homing"))

    def session_active(self):
        return self.s["state"] in ("running", "pausing")

    def cycle_busy(self):
        return self.cycle is not None and self.cycle.is_alive()

    def turning(self):
        turner = self.get_turner()
        return bool(turner and turner.running)

    def mode(self):
        turner = self.get_turner()
        return "arm" if turner and turner.enabled() else "hand"

    def touch(self):
        self.last_client = time.time()

    def snapshot(self):
        with self.lock:
            s = dict(self.s)
            s["turns"] = list(s["turns"])
        d = s.pop("deadline")
        s["count"] = None if d is None else max(0, int(round(d - time.time())))
        s["mode"] = self.mode()
        s["busy"] = self.cycle_busy()
        s["save_dir"] = self.save_dir
        for k in ("retry_sheets", "unsure"):
            s.pop(k)
        return {"session": s, "safety": {
            "latched": self.latched, "doubt": self.doubt, "stop_source": self.stop_source,
            "stop_reached": self.stop_reached, "link": self.link_state(), "console_on": self.console_on,
            "owner": "session" if self.session_active() else None}, "camera_ok": self.cam_ok}

    # ----- the gate in front of every motion and setup request -----
    def gate(self):
        with self.lock:
            if self.latched:
                raise Busy("the emergency stop is on: release it first")
            if self.session_active() or self.cycle_busy():
                raise Busy("the session owns the arm: pause it first")
            if self.s["state"] == "starting":
                raise Busy("reading the page number to start from")
            runner = self.get_runner()
            if runner and runner.running:
                raise Busy("a path is running")
            if self.turning():
                raise Busy("a page turn is running")
            if self.mega_moving():
                raise Busy("the arm is moving")
            now = time.time()
            if now < self.claim_until:
                raise Busy("another request just took the arm")
            self.claim_until = now + CLAIM_S

    def pump_gate(self):
        """Turning the pump on by hand. Off is never refused."""
        with self.lock:
            if self.latched:
                raise Busy("the emergency stop is on: release it first")
            if self.session_active() or self.cycle_busy():
                raise Busy("the session owns the pump: pause it first")
            if self.turning():
                raise Busy("the page turn runs the pump")

    def camera_gate(self):
        with self.lock:
            if self.session_active() or self.cycle_busy():
                raise Busy("the session is using the camera: pause it first")

    # ----- stop -----
    def estop(self, source="main"):
        """`!` goes out before anything else, and without taking the lock."""
        self.latched = True
        moving = self.s["phase"] == "turning" or self.mega_moving()
        runner, link, turner = self.get_runner(), self.get_link(), self.get_turner()
        reached = False
        try:
            if turner and turner.running:
                moving = True
                turner.stop()
                reached = bool(link and link.alive)
            elif runner and runner.running:
                moving = True
                runner.stop()
                reached = True
            elif link and link.alive:
                link.stop()
                reached = True
        except Exception as e:   # the latch holds whatever the link did
            self.log("stop could not reach the Mega: %s" % e)
        with self.lock:
            self.stop_source, self.stop_reached = source, reached
            self.doubt = self.doubt or moving
            if self.session_active():
                self.s["state"] = "paused"
            self.s["deadline"] = None
        self.log("EMERGENCY STOP from %s%s" % (source, "" if reached else ": the Mega was not reached"))
        return {"ok": True, "reached": reached}

    def release(self):
        if self.mega_moving():
            raise Busy("the arm is still moving")
        with self.lock:
            self.latched = False
            self.stop_source = None
        self.log("stop released")
        return {"ok": True, "doubt": self.doubt}

    def confirm_position(self):
        with self.lock:
            self.doubt = False
        self.log("position confirmed after a stop")
        return {"ok": True}

    # ----- session -----
    def _need_ready(self):
        if self.latched:
            raise Busy("the emergency stop is on: release it first")
        if self.doubt:
            raise Busy("check the position first")
        if self.cycle_busy():
            raise Busy("a turn or capture is still finishing")

    def _need_arm(self):
        link = self.get_link()
        if self.link_state() != "good":
            raise Busy("no link to the arm")
        if link.status.get("homed") != "theta,r":
            raise Busy("the arm is not homed: set it up under Arm")
        if self.mega_moving():
            raise Busy("the arm is moving")
        if self.is_recovering():
            raise Busy("restarting after a θ stall")

    def start(self, body):
        self._need_ready()
        if self.session_active():
            raise Busy("a session is already running")
        runner = self.get_runner()
        if runner and runner.running:
            raise Busy("a path is running")
        if self.turning():
            raise Busy("a page turn is running")
        if self.s["state"] == "starting":
            raise Busy("reading the page number to start from")
        if self.mode() == "arm":
            self._need_arm()
            self.get_turner().check()      # bad settings fail here, not at the first turn
        first = body.get("first")
        if not first:
            return self._start_from_camera(body)   # no page typed: the camera's best judgement
        interval, sheets = body.get("interval") or self.s["interval"], body.get("sheets") or self.s["sheets"]
        info = self.cam.post("session_start", {"name": body.get("name") or None, "first": int(first),
                                               "last": int(body["last"]) if body.get("last") else None})
        with self.lock:
            self.s = self._blank()
            self.s.update(state="running", name=info.get("name"), first=int(first),
                          last=int(body["last"]) if body.get("last") else None, left=int(first) - int(first) % 2,
                          interval=max(5, int(interval)), sheets=max(1, int(sheets)))
        self.log("session %s started" % self.s["name"])
        self._run_cycle(turn=False, sheets=0)
        return {"ok": True}

    def pause(self):
        with self.lock:
            if not self.session_active():
                raise Busy("no session is running")
            self.s["state"] = "pausing" if self.cycle_busy() else "paused"
            if self.s["state"] == "paused":
                self.s["deadline"] = None
        return {"ok": True}

    def resume(self, body):
        self._need_ready()
        sheets = int(body.get("sheets") or 0)
        with self.lock:
            if self.s["state"] != "paused":
                raise Busy("the session is not paused")
            self.s["state"] = "running"
            self.s["attention"] = None
            self.s["deadline"] = time.time() + self.s["interval"]
        if sheets:      # pages turned by hand while paused: the tracker must be told
            self._run_cycle(turn=False, sheets=sheets)
        return {"ok": True}

    def next_page(self):
        self._need_ready()
        with self.lock:
            if self.s["state"] != "running":
                raise Busy("no session is running")
            if self.s["attention"]:
                raise Busy("answer the question on screen first")
        hand = self.mode() == "hand"
        if not hand:
            self._need_arm()
        self._run_cycle(turn=not hand, sheets=self.s["sheets"])
        return {"ok": True}

    def turn_page(self):
        """Turn the page with the arm now, then capture, whatever the session's
        turns setting says, and whatever the page numbers say: a question about
        the numbers steps aside, and this turn does not stop for one."""
        self._need_ready()
        with self.lock:
            if self.s["state"] != "running":
                raise Busy("no session is running")
            att = self.s["attention"]
            if att and att["kind"] not in TURN_CLEARS:
                raise Busy("answer the question on screen first")
        self._need_arm()
        with self.lock:
            if att:
                self.log("turn page: set aside \"%s\"" % att["title"])
            self.s.update(attention=None, unsure=0)
        self._run_cycle(turn=True, sheets=self.s["sheets"], quiet=True)
        return {"ok": True}

    def finish(self):
        if self.cycle_busy():
            raise Busy("a turn or capture is still finishing")
        if self.s["state"] not in ("running", "pausing", "paused"):
            raise Busy("no session is running")
        self.cam.post("session_finish")
        with self.lock:
            self.s.update(state="finished", deadline=None, attention=None, phase="waiting")
        self.log("session %s finished" % self.s["name"])
        saved = self.save_pdf(self.s["name"])
        return {"ok": True, "saved": saved.get("path"), "save_error": saved.get("error")}

    # ----- starting from the camera's reading -----
    def _start_from_camera(self, body):
        """No starting page: read it from the camera first (up to a minute). A sure
        reading (both numbers read) starts the session; otherwise ask, with the
        camera's guesses as choices."""
        with self.lock:
            if self.s["state"] == "starting":
                raise Busy("already reading the page number")
            self.pending_start = dict(body)
            keep = {k: self.s[k] for k in ("interval", "sheets", "timer_on")}
            self.s = self._blank()
            self.s.update(keep, state="starting", phase="reading")
        threading.Thread(target=self._read_first, daemon=True).start()
        self.log("no starting page: reading it from the camera")
        return {"ok": True, "reading": True}

    def _read_first(self):
        try:
            self._read_first_inner()
        except Exception as e:      # never leave the screens stuck on "starting"
            self._ask_first({"why": "Reading the page number failed: %s." % e})

    def _read_first_inner(self):
        try:
            res = self.cam.post("read", {"cold": True}, timeout=CAPTURE_TIMEOUT_S)
        except CamError as e:
            return self._ask_first({"why": "The camera did not answer: %s." % e})
        r = res.get("reading") or {}
        if r.get("left") is not None and (r.get("left_src"), r.get("right_src")) == ("read", "read"):
            self.log("the camera read pages %s and %s: starting there" % (r["left"], r.get("right")))
            with self.lock:
                self.s.update(state="idle", phase="waiting")
            try:
                self.start(dict(self.pending_start or {}, first=int(r["left"])))
            except Exception as e:
                self._ask_first({"why": "Could not start at page %s: %s." % (r["left"], e)})
            return
        guesses = []
        for g in res.get("guesses") or []:
            left = g.get("left") if isinstance(g, dict) else g
            if isinstance(left, int) and left > 0 and left not in guesses:
                guesses.append(left)
        why = None if guesses else ("The camera cannot see the book." if str(res.get("result", "")).startswith("no book")
                                    else None)
        self._ask_first({"guesses": guesses[:3], "why": why})

    def _ask_first(self, rec):
        with self.lock:
            self.s.update(state="idle", phase="waiting", attention=attention("first_page", rec))
        self.log("asking for the starting page")

    def take_want_first(self):
        """True once after "Type the page" was chosen: a screen opens the entry."""
        with self.lock:
            return bool(self.s.pop("want_first", False))

    def _answer_first(self, action):
        with self.lock:
            self.s["attention"] = None
        pending = self.pending_start or {}
        if action.startswith("first:"):
            return self.start(dict(pending, first=int(action.split(":", 1)[1])))
        if action == "again":
            return self._start_from_camera(pending)
        if action == "type":
            with self.lock:
                self.s["want_first"] = True        # the screens open the starting page for typing
        return {"ok": True}

    # ----- saving the PDF -----
    def save_pdf(self, name):
        """Copies a session's PDF (the corrected one if there is one) to save_dir as
        <name>.pdf, never over an earlier file. {"path": ...} or {"error": ...}."""
        if not name:
            return {"error": "no session"}
        data = None
        for fn in ("session_corrected.pdf", "session.pdf"):
            try:
                code, _, body = self.cam.request("/file/%s/%s" % (quote(name), fn), timeout=60)
            except CamError as e:
                return {"error": str(e)}
            if code == 200 and body[:5] == b"%PDF-":
                data = body
                break
        if data is None:
            return {"error": "the session has no PDF yet"}
        try:
            os.makedirs(self.save_dir, exist_ok=True)
            safe = "".join(c if c.isalnum() or c in "-_ ." else "_" for c in name).strip() or "scan"
            path, n = os.path.join(self.save_dir, safe + ".pdf"), 2
            while os.path.exists(path):
                path, n = os.path.join(self.save_dir, "%s-%d.pdf" % (safe, n)), n + 1
            with open(path + ".tmp", "wb") as f:
                f.write(data)
            os.replace(path + ".tmp", path)
        except OSError as e:
            return {"error": "could not save: %s" % e}
        with self.lock:
            self.s["saved"] = path
        self.log("saved %s (%d KB)" % (path, len(data) // 1024))
        return {"path": path}

    def settings(self, body):
        with self.lock:
            if "interval" in body:
                self.s["interval"] = max(5, int(body["interval"]))
            if "sheets" in body:
                self.s["sheets"] = max(1, int(body["sheets"]))
            if "timer_on" in body:
                self.s["timer_on"] = bool(body["timer_on"])
                if self.s["timer_on"] and self.s["state"] == "running" and not self.cycle_busy():
                    self.s["deadline"] = time.time() + self.s["interval"]
        return {"ok": True}

    def answer(self, action):
        self._need_ready()
        with self.lock:
            att = self.s["attention"]
            if not att:
                raise Busy("nothing is waiting for an answer")
            if action not in [a["id"] for a in att["actions"]]:
                raise ValueError("not an answer to this question")
        if att["kind"] == "first_page":
            return self._answer_first(action)
        with self.lock:
            kind, sheets = att["kind"], self.s["retry_sheets"]
            self.s["attention"] = None
            self.s["unsure"] = 0
            if action == "hold":
                self.s.update(state="paused", deadline=None)
            elif action == "accept":
                self.s["deadline"] = time.time() + self.s["interval"]
        if action in ("retry", "hand"):
            turn = action == "retry" and kind in ("no_turn", "turn_failed") and self.mode() == "arm"
            if turn:
                self._need_arm()
            self._run_cycle(turn=turn, sheets=sheets)
        return {"ok": True}

    def _run_cycle(self, turn, sheets, quiet=False):
        with self.lock:
            if self.cycle_busy():
                raise Busy("a turn or capture is still finishing")
            self.s["deadline"] = None
            self.s["retry_sheets"] = sheets
            self.s["phase"] = "turning" if turn else "capturing"
            self.cycle = threading.Thread(target=self._cycle, args=(turn, sheets, quiet), daemon=True)
            self.cycle.start()

    def _hold(self, kind, rec=None):
        with self.lock:
            self.s["attention"] = attention(kind, rec)
            self.s["deadline"] = None
        self.log("session needs you: %s" % self.s["attention"]["title"])

    def _cycle(self, turn, sheets, quiet=False):
        try:
            if turn and not self._turn():
                return
            if turn or sheets:
                end = time.time() + self.settle_s
                self.s["phase"] = "settling"
                while time.time() < end:
                    if self.latched:
                        return
                    time.sleep(0.05)
            self._capture(sheets, quiet)
        except Exception as e:      # the thread must never die silently with the session running
            self.log("session cycle failed: %s" % e)
            self._hold("camera", {"error": str(e)})
        finally:
            with self.lock:
                self.s["phase"] = "waiting"
                if self.s["state"] == "pausing":
                    self.s.update(state="paused", deadline=None)

    def _turn(self):
        turner = self.get_turner()
        try:
            turner.start()
        except Exception as e:
            self._hold("turn_failed", {"error": str(e)})
            return False
        while turner.running:
            time.sleep(0.05)
        if self.latched:
            return False
        if turner.error or not turner.finished:
            self._hold("turn_failed", {"error": turner.error})
            return False
        end = time.time() + IDLE_WAIT_S
        while self.mega_moving() and time.time() < end:
            time.sleep(0.05)
        return not self.latched

    def _capture(self, sheets, quiet=False):
        self.s["phase"] = "capturing"
        flip = threading.Timer(READING_AFTER_S, self._to_reading)
        flip.daemon = True
        flip.start()
        try:
            rec = self.cam.post("session_turn", {"sheets": sheets}, timeout=CAPTURE_TIMEOUT_S)
        except CamError as e:
            self._hold("camera", {"error": str(e)})
            return
        finally:
            flip.cancel()
        self._record(rec, sheets, quiet)

    def _to_reading(self):
        if self.s["phase"] == "capturing":
            self.s["phase"] = "reading"

    def _record(self, rec, sheets, quiet=False):
        """quiet: a Turn page turn, which only stops for TURN_HOLDS."""
        kind = rec.get("kind")
        ev = rec.get("event") or {}
        with self.lock:
            s = self.s
            if ev.get("left_now") is not None:
                s["left"] = ev["left_now"]
            s["turn"] = rec.get("turn", s["turn"])
            sure = (rec.get("reading") or {}).get("left_src") in ("read", "matched")
            mark = "" if sure else "?"
            pages = "%s%s, %s%s" % (s["left"], mark, s["left"] + 1, mark) if s["left"] is not None else "-"
            s["turns"] = [{"n": s["turn"], "pages": pages, "kind": kind, "flag": kind in FLAG_KINDS,
                           "text": describe(kind, ev, rec.get("seconds"))}] + s["turns"][:7]
            s["unsure"] = s["unsure"] + 1 if kind in REVIEW_KINDS else 0
            if not self.latched and s["state"] != "paused":
                s["deadline"] = time.time() + s["interval"]
        if quiet:
            if kind in TURN_HOLDS:
                self._hold(kind, rec)
            with self.lock:
                self.s["unsure"] = 0
        elif kind in ("no_book", "no_turn", "extra", "backward", "short"):
            self._hold(kind, rec)
        elif self.s["unsure"] >= REVIEW_STREAK:
            self._hold("unsure", rec)

    # ----- background watch -----
    def _watch(self):
        n = 0
        while self.alive:
            time.sleep(0.25)
            n += 1
            try:
                if n % 8 == 1:
                    self.cam_ok = self.cam.ok()
                self._watch_once()
            except Exception as e:
                self.log("watch: %s" % e)

    def _watch_once(self):
        link = self.get_link()
        in_session = self.s["state"] in ("running", "pausing", "paused")
        if link is not self.seen_link:
            again = self.seen_any_link
            self.seen_link, self.seen_reboots = link, link.reboots if link else 0
            self.seen_any_link = again or link is not None
            if link and again and in_session:     # opening the port resets the Mega
                self.doubt = True
                self._hold("mega_reset")
        elif link and link.reboots != self.seen_reboots:
            self.seen_reboots = link.reboots
            if in_session:
                self.doubt = True
                self._hold("mega_reset")
        if not self.session_active() or self.s["attention"]:
            return
        if self.mode() == "arm" and self.link_state() == "lost":
            self._hold("link")
            return
        if self.last_client and time.time() - self.last_client > self.client_timeout_s:
            if self.s["phase"] == "turning":
                self.estop("no screen watching")
            else:
                with self.lock:
                    self.s["state"] = "pausing" if self.cycle_busy() else "paused"
                    self.s["deadline"] = None
                self.log("no screen is watching: session paused")
            return
        with self.lock:
            s = self.s
            due = (s["state"] == "running" and s["timer_on"] and s["deadline"] is not None
                   and time.time() >= s["deadline"] and not self.cycle_busy())
        if due and self.mode() == "arm" and not self.latched and not self.doubt:
            try:
                self._need_arm()
                self._run_cycle(turn=True, sheets=self.s["sheets"])
            except Busy as e:
                self._hold("turn_failed", {"error": str(e)})


def describe(kind, ev, seconds=None):
    n = ev.get("expected_sheets", 1)
    text = {
        "start": "Start", "ok": "Turned %g sheet%s, read" % (n, "" if n == 1 else "s"), "same": "Same page",
        "no_book": "Book not found", "no_turn": "Page did not turn",
        "extra": "Turned %g extra" % (ev.get("extra_sheets") or 0), "backward": "Went back", "short": "Turned too few",
        "suspect": "Number misread, expected number kept", "unread": "Number not read, turn assumed",
        "reanchored": "Page count corrected", "found": "Page number found",
    }.get(kind, kind or "")
    return text + (", %.1f s" % seconds if seconds else "")
