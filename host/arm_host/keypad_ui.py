"""The keypad and the display on the machine. Python 3.6, standard library.

keypad.py reads the USB keypad and sends every key here (POST /api/key). This
module turns keys into actions and keeps the screen's state: which screen is
showing, where the cursor is, values being set. The display page (/panel)
only draws what snapshot() returns, so the keys keep working whatever the
browser does, and a reload never loses your place.

The keys, with the label printed for each:

  0      STOP        emergency stop, one press, from anywhere
  .      RELEASE     hold 2 s to release the stop
  Enter  START/PAUSE start (opens the settings first), pause, resume
  +      NEXT PAGE   turn the page now
  -      TIMER       timer on or off
  *      FINISH      hold 2 s to finish the session
  /      HELP        the key map, on screen
  8 2 4 6            arrows: move, change values
  5      OK          select, confirm
  7      BACK        back
  9      MENU        the menu
  1      CAMERA      live camera view
  3      TURNS       recent turns

Each key is matched in both Num Lock states (KP8 or UP, and so on), because
some keypads switch codes by themselves. Anything this can do, the console
can do too: start, pause, resume, next page, finish, answer a question, the
stop and its release, and saying the position is right after a stop. Setup,
homing and tuning stay on the main screen.
"""
import threading
import time

from supervisor import Busy, CamError

# What each key means, from its Linux name (both Num Lock states)
KEYS = {
    "KP0": "stop", "INSERT": "stop",
    "KPDOT": "release", "DELETE": "release",
    "KPENTER": "play", "ENTER": "play",
    "KPPLUS": "next",
    "KPMINUS": "timer",
    "KPASTERISK": "finish",
    "KPSLASH": "help",
    "KP8": "up", "UP": "up", "KP2": "down", "DOWN": "down",
    "KP4": "left", "LEFT": "left", "KP6": "right", "RIGHT": "right",
    "KP5": "ok",
    "KP7": "back", "HOME": "back", "BACKSPACE": "back", "ESC": "back",
    "KP9": "menu", "PAGEUP": "menu",
    "KP1": "camera", "END": "camera",
    "KP3": "turns", "PAGEDOWN": "turns",
}
# The key map, in keypad order: (key, label, what it does)
LEGEND = [
    ("NumLock", "", "not used"), ("/", "HELP", "this key map"), ("*", "FINISH", "hold 2 s: finish the session"),
    ("-", "TIMER", "timer on or off"),
    ("7", "BACK", "back"), ("8", "UP", "up"), ("9", "MENU", "the menu"), ("+", "NEXT PAGE", "turn the page now"),
    ("4", "LEFT", "less"), ("5", "OK", "select, confirm"), ("6", "RIGHT", "more"),
    ("1", "CAMERA", "live camera"), ("2", "DOWN", "down"), ("3", "TURNS", "recent turns"),
    ("Enter", "START / PAUSE", "start, pause, resume"),
    ("0", "STOP", "emergency stop"), (".", "RELEASE", "hold 2 s: release the stop"),
]
HOLD_S = 2.0
TOAST_S = 4.0
CONNECTED_S = 5.0      # a keypad heard from in this long counts as connected
FAST_AFTER_S = 1.0     # holding an arrow this long changes page numbers by 10

MENU = [("setup", "Session settings"), ("camera", "Camera view"), ("turns", "Recent turns"),
        ("arm", "Arm status"), ("display", "Display"), ("keytest", "Key test"), ("home", "Back to status")]
SCREENS = [m[0] for m in MENU] + ["menu"]


class KeypadUI:
    def __init__(self, ui):
        self.ui = ui                      # arm_host.UIState: sup, link, turner
        self.lock = threading.RLock()
        self.screen = "home"
        self.cursor = 0
        self.answer = 0                   # which answer to a question is chosen
        self.help = False
        self.toast_text, self.toast_until = "", 0.0
        self.held = {}                    # meaning -> (time pressed, fired)
        self.arrow_down = {}              # meaning -> time pressed, for fast change
        self.keytest = None
        self.seen = 0.0                   # last key or heartbeat from the keypad
        self.theme = "light"
        self.camera_home = False
        self.draft = {"first": 1, "last": 0, "interval": 45, "sheets": 1, "timer_on": True, "hand": 0}
        self.alive = True
        threading.Thread(target=self._tick_loop, daemon=True).start()

    # ----- what the session is doing -----
    def _sup(self):
        return self.ui.sup

    def _session(self):
        return self._sup().s

    def _state(self):
        return self._session()["state"]

    def _active(self):
        return self._state() in ("running", "pausing")

    def toast(self, text):
        self.toast_text, self.toast_until = text, time.time() + TOAST_S

    def _try(self, fn, *args):
        """Run an action; a refusal shows on the screen instead of failing."""
        try:
            fn(*args)
            return True
        except (Busy, ValueError, CamError) as e:
            self.toast(_sentence(str(e)))
        except Exception as e:   # anything else: still never take the keypad down
            self.toast(_sentence("that didn't work: %s" % e))
        return False

    # ----- keys -----
    def handle(self, key, event):
        """key: the Linux key name (KP5, UP, ...); event: down, up, repeat or heartbeat."""
        now = time.time()
        with self.lock:
            self.seen = now
            self._sup().touch()            # a working keypad is a way to stop the arm
            if event == "heartbeat":
                return
            meaning = KEYS.get(key)
            if event == "up":
                self.held.pop(meaning, None)
                self.arrow_down.pop(meaning, None)
                return
            if meaning == "stop" and event == "down":   # first, whatever else is going on
                self._sup().estop("keypad")
                self.help = False
                return
            if self.screen == "keytest" and event == "down":
                self.keytest = {"key": key, "meaning": meaning, "label": _label(meaning), "time": now}
                if meaning == "back":
                    self._go("menu")
                return
            if meaning is None:
                if event == "down":
                    self.toast("That key does nothing (%s)." % key)
                return
            if event == "down":
                if meaning in ("release", "finish"):
                    self.held[meaning] = (now, False)
                    return
                if meaning in ("left", "right", "up", "down"):
                    self.arrow_down[meaning] = now
            if event == "repeat" and meaning not in ("left", "right", "up", "down"):
                return
            self._press(meaning, event == "repeat", now)

    def _press(self, meaning, repeat, now):
        sup, s = self._sup(), self._session()
        if meaning == "help":
            self.help = not self.help
            return
        if self.help:                      # any other key closes the key map
            self.help = False
            if meaning in ("back", "ok"):
                return
        if sup.latched:
            self.toast("Stopped. Hold RELEASE (.) for 2 s to release.")
            return
        if sup.doubt:
            if meaning == "ok":
                self._try(sup.confirm_position)
            else:
                self.toast("Check the arm, then press OK if the position is right.")
            return
        att = s.get("attention")
        if att:
            n = len(att["actions"])
            if meaning == "up":
                self.answer = (self.answer - 1) % n
            elif meaning == "down":
                self.answer = (self.answer + 1) % n
            elif meaning == "ok":
                choice = att["actions"][min(self.answer, n - 1)]["id"]
                self.answer = 0
                self._try(sup.answer, choice)
            elif meaning in ("camera", "turns", "menu", "back"):
                self._screen_key(meaning, repeat, now)
            else:
                self.toast("Answer the question first: up or down, then OK.")
            return
        if meaning == "play":
            self._play()
        elif meaning == "next":
            if self._state() == "paused":
                self.toast("Paused. Press START/PAUSE to resume first.")
            elif not self._active():
                self.toast("No session is running. Press START/PAUSE to begin one.")
            else:
                self._try(sup.next_page)
        elif meaning == "timer":
            if self._active() or self._state() == "paused":
                on = not s["timer_on"]
                if self._try(sup.settings, {"timer_on": on}):
                    self.toast("Timer %s." % ("on" if on else "off"))
            else:
                self.draft["timer_on"] = not self.draft["timer_on"]
                self.toast("Timer %s." % ("on" if self.draft["timer_on"] else "off"))
        else:
            self._screen_key(meaning, repeat, now)

    def _play(self):
        sup, state = self._sup(), self._state()
        if self._active():
            self._try(sup.pause)
        elif state == "paused":
            hand = int(self.draft.get("hand") or 0)
            if self._try(sup.resume, {"sheets": hand}):
                self.draft["hand"] = 0
                self._go("home")
        elif self.screen != "setup":
            self._go("setup")
            self.toast("Set the starting page, then press START again.")
        else:
            self._start()

    def _start(self):
        d = self.draft
        body = {"first": d["first"], "last": d["last"] or None, "interval": d["interval"], "sheets": d["sheets"]}
        if self._try(self._sup().start, body):
            if not d["timer_on"]:
                self._try(self._sup().settings, {"timer_on": False})
            self._go("home")

    def _go(self, screen):
        self.screen = screen if screen in SCREENS else "home"
        self.cursor = 0

    # ----- the screens -----
    def _screen_key(self, meaning, repeat, now):
        if meaning == "menu":
            self._go("home" if self.screen == "menu" else "menu")
            if self.screen == "menu":
                self.cursor = 0
            return
        if meaning == "back":
            self._go("menu" if self.screen not in ("home", "menu") else "home")
            return
        if meaning in ("camera", "turns"):
            self._go("home" if self.screen == meaning else meaning)
            return
        if self.screen == "menu":
            if meaning in ("up", "down"):
                self.cursor = (self.cursor + (1 if meaning == "down" else -1)) % len(MENU)
            elif meaning in ("ok", "right"):
                self._go(MENU[self.cursor][0])
            return
        if self.screen in ("setup", "display"):
            rows = self.fields() if self.screen == "setup" else self._display_rows()
            if meaning in ("up", "down"):
                self.cursor = (self.cursor + (1 if meaning == "down" else -1)) % len(rows)
            elif meaning in ("left", "right"):
                held = now - self.arrow_down.get(meaning, now)
                self._change(rows[self.cursor]["key"], 1 if meaning == "right" else -1, held)
            elif meaning == "ok":
                key = rows[self.cursor]["key"]
                if key == "start":
                    self._start()
                elif key == "resume":
                    self._play()
                elif key in ("timer_on", "theme", "camera_home"):
                    self._change(key, 1, 0)
                else:
                    self.cursor = (self.cursor + 1) % len(rows)
            return
        if self.screen == "turns" and meaning in ("up", "down"):
            n = len(self._session()["turns"])
            self.cursor = max(0, min(max(0, n - 1), self.cursor + (1 if meaning == "down" else -1)))

    def _display_rows(self):
        return [{"key": "theme", "label": "Colours", "text": "Dark" if self.theme == "dark" else "Light"},
                {"key": "camera_home", "label": "Camera on the status screen", "text": "On" if self.camera_home else "Off"}]

    def fields(self):
        """The rows of the settings screen, for what the session is doing now."""
        d, s, state = self.draft, self._session(), self._state()
        live = state in ("running", "pausing", "paused")
        src = s if live else d
        rows = []
        if not live:
            rows += [{"key": "first", "label": "Starting page", "text": str(d["first"])},
                     {"key": "last", "label": "Last page", "text": str(d["last"]) if d["last"] else "Not set"}]
        rows += [{"key": "interval", "label": "Seconds a page", "text": "%d s" % src["interval"]},
                 {"key": "sheets", "label": "Sheets each turn", "text": str(src["sheets"])},
                 {"key": "timer_on", "label": "Timer", "text": "On" if src["timer_on"] else "Off"}]
        if state == "paused":
            rows += [{"key": "hand", "label": "Sheets turned by hand", "text": str(d["hand"])},
                     {"key": "resume", "label": "Resume the session", "action": True}]
        elif not live:
            rows += [{"key": "start", "label": "Start the session", "action": True}]
        return rows

    def _change(self, key, sign, held):
        d, sup = self.draft, self._sup()
        live = self._state() in ("running", "pausing", "paused")
        if key in ("first", "last"):
            step = 10 if held >= FAST_AFTER_S else 1
            d[key] = max(0 if key == "last" else 1, min(9999, d[key] + sign * step))
        elif key == "interval":
            cur = (self._session() if live else d)["interval"]
            new = max(5, min(600, cur + sign * 5))
            self._try(sup.settings, {"interval": new}) if live else d.update(interval=new)
        elif key == "sheets":
            cur = (self._session() if live else d)["sheets"]
            new = max(1, min(5, cur + sign))
            self._try(sup.settings, {"sheets": new}) if live else d.update(sheets=new)
        elif key == "timer_on":
            cur = (self._session() if live else d)["timer_on"]
            self._try(sup.settings, {"timer_on": not cur}) if live else d.update(timer_on=not cur)
        elif key == "hand":
            d["hand"] = max(-20, min(20, d["hand"] + sign))
        elif key == "theme":
            self.theme = "light" if self.theme == "dark" else "dark"
        elif key == "camera_home":
            self.camera_home = not self.camera_home

    # ----- holds and time -----
    def _tick_loop(self):
        while self.alive:
            time.sleep(0.1)
            try:
                self.tick()
            except Exception as e:
                self.ui.log("keypad: %s" % e)

    def tick(self):
        now, sup = time.time(), self._sup()
        with self.lock:
            for meaning, (since, fired) in list(self.held.items()):
                if fired or now - since < HOLD_S:
                    continue
                self.held[meaning] = (since, True)
                if meaning == "release":
                    if not sup.latched:
                        self.toast("The stop is not on.")
                    elif self._try(sup.release):
                        self.toast("Released. Check the arm before going on.")
                elif meaning == "finish":
                    if sup.latched:
                        self.toast("Stopped. Release the stop first.")
                    elif self._try(sup.finish):
                        self._go("home")
                        self.toast("Session finished. The scan is under Results.")
            # a question that went away resets its cursor
            if not self._session().get("attention"):
                self.answer = 0
            # the last-page setting follows the starting page when a session ends
            if self._state() in ("idle", "finished") and self._session().get("left") is not None:
                nxt = self._session()["left"] + 2
                if self.draft.get("_after") != self._session().get("name"):
                    self.draft["first"], self.draft["_after"] = nxt, self._session().get("name")

    def connected(self):
        return time.time() - self.seen < CONNECTED_S

    # ----- what the display draws -----
    def snapshot(self):
        now = time.time()
        with self.lock:
            hold = None
            for meaning, (since, fired) in self.held.items():
                if not fired:
                    hold = {"label": _label(meaning), "pct": min(100, int((now - since) / HOLD_S * 100))}
            return {
                "screen": self.screen, "cursor": self.cursor, "answer": self.answer, "help": self.help,
                "menu": [label for _, label in MENU],
                "fields": self.fields() if self.screen == "setup" else self._display_rows() if self.screen == "display" else [],
                "hold": hold, "toast": self.toast_text if now < self.toast_until else "",
                "keytest": self.keytest, "theme": self.theme, "camera_home": self.camera_home,
                "connected": self.connected(), "hints": self._hints(), "legend": LEGEND,
            }

    def _hints(self):
        """The keys that do something right now, for the bar along the bottom."""
        sup, s, state = self._sup(), self._session(), self._state()
        if self.help:
            return [("/", "Close")]
        if sup.latched:
            return [(".", "Hold: release the stop")]
        if sup.doubt:
            return [("5", "The position is right"), ("0", "Stop")]
        if s.get("attention"):
            return [("8 2", "Choose"), ("5", "OK"), ("1", "Camera"), ("0", "Stop")]
        if self.screen == "menu":
            return [("8 2", "Choose"), ("5", "Open"), ("7", "Back"), ("0", "Stop")]
        if self.screen in ("setup", "display"):
            go = [("Enter", "Start")] if self.screen == "setup" and state in ("idle", "finished") else \
                 [("Enter", "Resume")] if state == "paused" else []
            return [("8 2", "Row"), ("4 6", "Change")] + go + [("7", "Back")]
        if self.screen == "keytest":
            return [("7", "Back"), ("0", "Still stops")]
        if self.screen in ("camera", "turns", "arm"):
            return [("7", "Back"), ("9", "Menu"), ("0", "Stop")]
        if state in ("running", "pausing"):
            return [("+", "Next page"), ("Enter", "Pause"), ("-", "Timer"), ("0", "Stop")]
        if state == "paused":
            return [("Enter", "Resume"), ("*", "Hold: finish"), ("9", "Menu"), ("0", "Stop")]
        return [("Enter", "Start"), ("9", "Menu"), ("1", "Camera"), ("/", "Help")]


def _label(meaning):
    for key, label, _ in LEGEND:
        if KEYS.get({"0": "KP0", ".": "KPDOT", "Enter": "KPENTER", "+": "KPPLUS", "-": "KPMINUS",
                     "*": "KPASTERISK", "/": "KPSLASH"}.get(key, "KP" + key)) == meaning:
            return label
    return meaning or ""


def _sentence(text):
    text = text.strip()
    return (text[:1].upper() + text[1:]).rstrip(".") + "." if text else ""
