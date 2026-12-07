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
some keypads switch codes by themselves. A session runs from here: start,
pause, resume, next page, finish, answer a question, the stop and its
release, and saying the position is right after a stop. The Machine screen
homes the arm, goes to rest, parks, switches the motors and clears an alarm;
each goes through the same check as the main screen's buttons (need_idle),
and anything that moves the arm or turns the motors off takes OK twice. The
Switch test and Diagnostics screens only look. Tuning, the turn settings and
raw commands stay on the main screen.
"""
import threading
import time

from supervisor import TURN_CLEARS, Busy, CamError

CONFIRM_S = 4.0        # a move asks for OK twice, the second within this long
# The switch inputs, as the Mega Shield labels their connectors
SWITCHES = [("theta_min", "θ min", "J202"), ("theta_max", "θ max", "J203"), ("r_min", "r min", "J302"),
            ("touch", "Touch (boom)", "J303")]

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
# Number mode: on a number setting, Enter (or OK) makes the keys plain digits
# until Enter saves it or * cancels it. Both Num Lock states again.
DIGITS = {"KP0": "0", "INSERT": "0", "KP1": "1", "END": "1", "KP2": "2", "DOWN": "2", "KP3": "3",
          "PAGEDOWN": "3", "KP4": "4", "LEFT": "4", "KP5": "5", "KP6": "6", "RIGHT": "6", "KP7": "7",
          "HOME": "7", "KP8": "8", "UP": "8", "KP9": "9", "PAGEUP": "9"}
# Session settings that take a typed number: (lowest, highest, minus sign allowed).
# Starting page 0: the camera reads it.
SETUP_NUMBERS = {"first": (0, 9999, False), "last": (0, 9999, False), "interval": (5, 600, False),
                 "sheets": (1, 5, False), "hand": (-20, 20, True)}

# The key map, in keypad order: (key, label, what it does)
LEGEND = [
    ("NumLock", "", "not used"), ("/", "HELP", "this key map"), ("*", "FINISH", "hold 2 s: finish and save the PDF"),
    ("-", "TIMER", "timer on or off"),
    ("7", "BACK", "back"), ("8", "UP", "up"), ("9", "MENU", "the menu"), ("+", "NEXT PAGE", "turn the page now, by the arm"),
    ("4", "LEFT", "less"), ("5", "OK", "select, confirm"), ("6", "RIGHT", "more"),
    ("1", "CAMERA", "live camera"), ("2", "DOWN", "down"), ("3", "TURNS", "recent turns"),
    ("Enter", "START / PAUSE", "start, pause, resume"),
    ("0", "STOP", "emergency stop"), (".", "RELEASE", "hold 2 s: release the stop"),
]
HOLD_S = 2.0
TOAST_S = 4.0
CONNECTED_S = 5.0      # a keypad heard from in this long counts as connected
FAST_AFTER_S = 1.0     # holding an arrow this long changes page numbers by 10

MENU = [("setup", "Session settings"), ("machine", "Machine: home, rest, park, motors"),
        ("turnstep", "Page turn, step by step"), ("switches", "Switch test"),
        ("diag", "Diagnostics"), ("camera", "Camera view"), ("turns", "Recent turns"), ("display", "Display"),
        ("keytest", "Key test"), ("home", "Back to status")]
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
        self.draft = {"first": 0, "last": 0, "interval": 45, "sheets": 1, "timer_on": True, "hand": 0}
        self.confirm = None               # (machine row, time) waiting for its second OK
        self.entry = None                 # number mode: what is being typed, see _start_entry
        self.last_result = None            # what the last _try returned
        self.job = None                   # the machine action running now, a thread
        self.job_label = ""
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
            out = fn(*args)
            self.last_result = out
            return True
        except Exception as e:   # a refusal or a failure: say it, never take the keypad down
            self.toast(_sentence(str(e) or type(e).__name__))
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
            if self.entry and event in ("down", "repeat"):
                if self._moving_now():
                    # Something moves: 0 must be STOP again. The key keeps its normal meaning.
                    self._cancel_entry("Number entry stopped: the arm is moving. 0 is STOP again.")
                else:
                    if event == "down":
                        self._entry_key(key)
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
        if self.confirm and not ((meaning == "ok" and self.screen in ("machine", "turnstep")) or
                                 (meaning == "next" and self.confirm[0] == "turn_once")):
            self.confirm = None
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
        if att and meaning == "next" and att["kind"] in TURN_CLEARS and self._state() == "running":
            att = None          # + turns the page whatever the page numbers said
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
        if meaning in ("play", "ok") and self._entry_target():
            self._start_entry()
        elif meaning == "play":
            self._play()
        elif meaning == "next":
            if self._state() == "paused":
                self.toast("Paused. Press START/PAUSE to resume first.")
            elif not self._active():
                self._turn_once(now)            # no session: one page turn by the arm, nothing captured
            elif self._try(sup.turn_page):      # a session: the arm turns it, then it is captured
                self.answer = 0
                self.toast("Turning the page.")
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

    def _turn_once(self, now):
        """NEXT PAGE with no session: the arm turns one page, at once. Nothing is captured."""
        self.confirm = None
        self.toast_until = 0.0
        self._run_job("Turn one page", "turn_once")

    # ----- number mode -----
    def _entry_target(self):
        """The number setting under the cursor, as {key, label, low, high, signed, decimal, unit}, or None."""
        if self.screen == "setup":
            rows = self.fields()
            row = rows[min(self.cursor, len(rows) - 1)]
            if row["key"] in SETUP_NUMBERS:
                low, high, signed = SETUP_NUMBERS[row["key"]]
                return {"key": row["key"], "label": row["label"], "low": low, "high": high, "signed": signed,
                        "decimal": False, "unit": "", "screen": "setup"}
        if self.screen == "turnstep" and not self.ui.turner.running:
            rows = self.turn_rows()
            row = rows[min(self.cursor, len(rows) - 1)]
            if not row.get("action") and not row.get("bool") and row.get("low") is not None:
                return {"key": row["key"], "label": row["label"], "low": row["low"], "high": row["high"],
                        "signed": row["low"] < 0, "decimal": True, "unit": row["unit"], "screen": "turnstep"}
        return None

    def _moving_now(self):
        t, sup = self.ui.turner, self._sup()
        return bool(sup.mega_moving() or t.running or t.parking or sup.cycle_busy()
                    or (self.job and self.job.is_alive()))

    def _start_entry(self):
        target = self._entry_target()
        if self._moving_now():
            self.toast("Wait until the arm stops: while typing, 0 is a digit, not STOP.")
            return
        self.entry = dict(target, buf="")
        self.toast_until = 0.0

    def _cancel_entry(self, why):
        self.entry = None
        self.toast(why)

    def _entry_key(self, key):
        e = self.entry
        ch = DIGITS.get(key)
        if ch is not None:
            if len(e["buf"].lstrip("-")) < 7:
                e["buf"] += ch
        elif key in ("KPDOT", "DELETE"):
            if e["decimal"] and "." not in e["buf"]:
                e["buf"] += "0." if e["buf"] in ("", "-") else "."
        elif key == "KPMINUS":
            if e["signed"]:
                e["buf"] = e["buf"][1:] if e["buf"].startswith("-") else "-" + e["buf"]
        elif key in ("KPSLASH", "BACKSPACE"):
            e["buf"] = e["buf"][:-1]
        elif key in ("KPASTERISK", "ESC"):
            self._cancel_entry("Cancelled: %s kept as it was." % e["label"].lower())
        elif key in ("KPENTER", "ENTER"):
            self._save_entry()
        else:
            self.toast("Typing a number: Enter saves, * cancels.")

    def _save_entry(self):
        e = self.entry
        if e["buf"] in ("", "-", "0.", "-0."):
            self._cancel_entry("Nothing typed: %s kept as it was." % e["label"].lower())
            return
        try:
            v = float(e["buf"])
        except ValueError:
            self.toast("That is not a number.")
            return
        if not e["decimal"]:
            v = int(round(v))
        if not e["low"] <= v <= e["high"]:
            self.toast("%s must be from %s to %s. Type it again." % (e["label"], _num(e["low"]), _num(e["high"])))
            e["buf"] = ""
            return
        key, ok = e["key"], True
        if e["screen"] == "turnstep":
            ok = self._try(self.ui.turner.set_params, {key: round(v, 3)})
        elif key in ("interval", "sheets") and self._state() in ("running", "pausing", "paused"):
            ok = self._try(self._sup().settings, {key: v})
        else:
            self.draft[key] = v
        self.entry = None
        if ok:
            self.toast("%s: %s%s." % (e["label"], _num(v), (" " + e["unit"]) if e["unit"] else ""))
            # the next Enter starts or resumes the session
            nxt = {"first": ("start", "Starting page %s. Press Enter to start the session." if v
                             else "The camera will read the starting page%.0s. Press Enter to start."),
                   "hand": ("resume", "%s sheets turned by hand. Press Enter to resume.")}.get(key)
            keys = [r["key"] for r in self.fields()] if e["screen"] == "setup" else []
            if nxt and nxt[0] in keys:
                self.cursor = keys.index(nxt[0])
                self.toast(nxt[1] % _num(v))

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
            self.toast("Set the starting page (0: the camera reads it), then press START again.")
        else:
            self._start()

    def _start(self):
        d = self.draft
        body = {"first": d["first"] or None, "last": d["last"] or None, "interval": d["interval"], "sheets": d["sheets"]}
        if self._try(self._sup().start, body):
            if not d["first"]:
                self.toast("Reading the page number. The session starts when it is sure.")
            if not d["timer_on"]:
                self._try(self._sup().settings, {"timer_on": False})
            self._go("home")

    def _go(self, screen):
        self.screen = screen if screen in SCREENS else "home"
        self.cursor = 0
        if self.screen == "turnstep":      # which rows it opened with, so the cursor resets only when they change
            self._turn_mode = "run" if self.ui.turner.running else "idle"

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
                elif key in ("timer_on", "turns", "theme", "camera_home"):
                    self._change(key, 1, 0)
                else:
                    self.cursor = (self.cursor + 1) % len(rows)
            return
        if self.screen == "machine":
            rows = self.machine_rows()
            if meaning in ("up", "down"):
                self.cursor = (self.cursor + (1 if meaning == "down" else -1)) % len(rows)
            elif meaning == "ok":
                self._machine_ok(rows[self.cursor], now)
            return
        if self.screen == "turnstep":
            self._turnstep_key(meaning, now)
            return
        if self.screen == "switches" and meaning == "ok":
            if self._try(lambda: self.ui.need_link().reset_switch_test()):
                self.toast("Counts cleared. Press and release each switch by hand.")
            return
        if self.screen == "diag" and meaning in ("up", "down"):
            n = len(self.diagnostics())
            self.cursor = max(0, min(max(0, n - 1), self.cursor + (8 if meaning == "down" else -8)))
            return
        if self.screen == "turns" and meaning in ("up", "down"):
            n = len(self._session()["turns"])
            self.cursor = max(0, min(max(0, n - 1), self.cursor + (1 if meaning == "down" else -1)))

    # ----- the machine screen -----
    def _link_status(self):
        link = self.ui.link
        return (link.status if link and link.alive else {}) or {}

    def machine_rows(self):
        st = self._link_status()
        motors = st.get("motors")
        both_on = motors in (None, "theta,r")
        alarm = st.get("alarm") not in (None, "none") or bool(self.ui.link and self.ui.link.alarm)
        return [
            {"key": "home_all", "label": "Home both axes", "move": True,
             "text": {"theta,r": "Homed", "none": "Not homed"}.get(st.get("homed"), "Part homed") if st else "—"},
            {"key": "home_r", "label": "Home r only", "move": True},
            {"key": "home_t", "label": "Home θ only", "move": True},
            {"key": "rest", "label": "Go to rest", "move": True},
            {"key": "park", "label": "Park, then motors off", "move": True},
            {"key": "motors_off" if both_on else "motors_on", "label": "Motors off" if both_on else "Motors on",
             "move": both_on, "text": "On" if both_on else ("Off" if motors == "none" else motors)},
            {"key": "clear", "label": "Clear the alarm", "move": False, "text": "Alarm" if alarm else "None"},
        ]

    WARN = {"home_all": "r goes in to its switch, then θ to its left switch.",
            "home_r": "r goes in to its switch.", "home_t": "θ goes to its left switch.",
            "rest": "The arm goes to its rest pose.", "park": "θ swings to its max with r in, then r goes out and the motors go off.",
            "motors_off": "The arm may drop when the motors go off. Hold it."}

    def _machine_ok(self, row, now):
        key = row["key"]
        if row.get("move") and not (self.confirm and self.confirm[0] == key and now - self.confirm[1] < CONFIRM_S):
            self.confirm = (key, now)
            self.toast("Press OK again to %s. %s Keep clear." % (row["label"].lower(), self.WARN.get(key, "")))
            return
        self.confirm = None
        self.toast_until = 0.0            # the "press OK again" note gives way to the working line
        self._run_job(row["label"], key)

    def _run_job(self, label, key):
        if self.job and self.job.is_alive():
            self.toast("Still busy: %s." % self.job_label)
            return
        ui = self.ui

        def motors_on(link, axis=None):
            # Always: the status report can be 0.25 s old, and j_mega skips a motor that is already on
            link.set_motors(True, axis)

        def act():
            link = ui.need_idle()            # the same check as the main screen: stop, session, moving
            if key == "home_all":
                motors_on(link)
                link.home("all")
            elif key in ("home_r", "home_t"):
                axis = "R" if key == "home_r" else "T"
                motors_on(link, axis)
                link.home(axis)
            elif key == "rest":
                ui.turner.go_rest()
            elif key == "park":
                turner = ui.turner
                turner.park()
                while turner.parking:              # the park runs in its own thread; report how it ended
                    time.sleep(0.1)
                if turner.park_error:
                    raise RuntimeError("park: %s" % turner.park_error)
                if turner.park_note:
                    notes.append(turner.park_note)
            elif key == "motors_off":
                link.set_motors(False)
            elif key == "motors_on":
                link.set_motors(True)
            elif key == "clear":
                reply = link.send("CLEAR")
                if reply != "ok":
                    raise RuntimeError(reply)
            elif key == "turn_once":
                turner = ui.turner
                turner.start()
                while turner.running:              # the turn runs in its own thread; report how it ended
                    time.sleep(0.1)
                if turner.error:
                    raise RuntimeError("the turn did not finish: %s" % turner.error)
                if not turner.finished:
                    raise RuntimeError("the turn was stopped")

        notes = []

        def run():
            if self._try(act):
                self.toast("%s: done.%s" % (label, " " + _sentence(notes[0]) if notes else ""))
            self.job_label = ""

        self.job_label = label
        self.job = threading.Thread(target=run, daemon=True)
        self.job.start()

    # ----- the page turn, step by step -----
    TURN_ACTIONS = [("tstart_step", "Start, one stage at a time"), ("tstart_all", "Turn without stopping")]
    RUN_ACTIONS = [("tnext", "Run the next stage"), ("tcarry", "Run the rest without stopping"),
                   ("tabort", "Abort: pump off, back to rest")]

    def turn_rows(self):
        """The rows of the step-by-step screen: actions, then (before a turn) every turn setting."""
        from page_turn import PARAMS, STAGES
        t = self.ui.turner
        if t.running:
            return [{"key": k, "label": l, "action": True} for k, l in self.RUN_ACTIONS]
        names = dict(STAGES)
        names.update({"rest": "Rest", "spine": "Spine arc", "find_spine": "Find spine", "rest_return": "Back to rest"})
        rows = [{"key": k, "label": l, "move": True, "action": True} for k, l in self.TURN_ACTIONS]
        for group, key, label, unit, default, low, high in PARAMS:
            v = t.params.get(key, default)
            text = ("On" if v else "Off") if isinstance(default, bool) else "%s %s" % (_num(v), unit)
            rows.append({"key": key, "label": "%s: %s" % (names.get(group, group), label), "text": text.strip(),
                         "low": low, "high": high, "unit": unit, "bool": isinstance(default, bool)})
        return rows

    def stage_list(self):
        from page_turn import STAGES
        t = self.ui.turner
        keys = [k for k, _ in STAGES]
        cur = t.stage if t.running else None
        i = keys.index(cur) if cur in keys else -1
        out = []
        for n, (k, label) in enumerate(STAGES):
            state = "done" if i >= 0 and n < i else ("next" if t.waiting else "now") if n == i else ""
            out.append({"key": k, "label": label, "state": state})
        return out

    def _turnstep_key(self, meaning, now):
        t, sup = self.ui.turner, self._sup()
        rows = self.turn_rows()
        mode = "run" if t.running else "idle"
        if getattr(self, "_turn_mode", None) != mode:     # the rows changed under the cursor
            self._turn_mode, self.cursor = mode, 0
        self.cursor = min(self.cursor, len(rows) - 1)
        if meaning in ("up", "down"):
            self.cursor = (self.cursor + (1 if meaning == "down" else -1)) % len(rows)
            return
        row = rows[self.cursor]
        if mode == "run":
            if meaning != "ok":
                return
            if sup.session_active() and row["key"] != "tabort":
                self.toast("The session runs this turn.")
                return
            if row["key"] == "tnext" and not t.waiting:
                self.toast("Still moving: wait for this stage to finish.")
                return
            fn = {"tnext": t.step, "tcarry": t.carry_on, "tabort": t.abort}[row["key"]]
            if self._try(fn) and row["key"] == "tabort":
                self.toast("Aborting: pump off, r out, back to rest.")
            return
        if row.get("action"):
            if meaning != "ok":
                return
            if not (self.confirm and self.confirm[0] == row["key"] and now - self.confirm[1] < CONFIRM_S):
                self.confirm = (row["key"], now)
                self.toast("Press OK again to %s. The arm moves: keep clear." % row["label"].lower())
                return
            self.confirm = None
            self.toast_until = 0.0
            if row["key"] == "tstart_all":
                self._run_job("Turn one page", "turn_once")
            elif self._try(self._start_stepping):
                self._turn_mode, self.cursor = "run", 0
                self.toast("Stepping. Press OK to run each stage.")
            return
        # a setting: left and right change it, OK toggles an on/off one
        if row["bool"] and meaning in ("ok", "left", "right"):
            self._try(t.set_params, {row["key"]: not t.params.get(row["key"])})
        elif meaning in ("left", "right"):
            held = now - self.arrow_down.get(meaning, now)
            step = {"°": 0.5, "mm": 1.0, "%": 5.0, "s": 0.1}.get(row["unit"], 1.0) * (10 if held >= FAST_AFTER_S else 1)
            v = float(t.params.get(row["key"], 0)) + (step if meaning == "right" else -step)
            if row["low"] is not None:
                v = max(row["low"], min(row["high"], v))
            self._try(t.set_params, {row["key"]: round(v, 3)})

    def _start_stepping(self):
        self.ui.need_idle()                   # the same check as the main screen: stop, session, moving
        self.ui.turner.start(step=True)

    # ----- what the switch test and diagnostics show -----
    def switch_rows(self):
        link = self.ui.link
        st = self._link_status()
        cfg = link.config if link else {}
        live = st.get("inputs")
        live = live.split(",") if isinstance(live, str) else None
        seen = link.switch_test if link else {}
        rows = []
        for key, label, port in SWITCHES:
            pin = cfg.get("pin_" + key)
            fitted = pin is None or (isinstance(pin, (int, float)) and pin >= 0)
            c = seen.get(key) or {"presses": 0, "releases": 0}
            rows.append({"label": label, "port": port if pin is None else ("%s, D%d" % (port, pin) if fitted else "Not fitted"),
                         "now": "—" if not fitted or live is None else ("Pressed" if key in live else "Released"),
                         "down": bool(live and key in live), "taps": c.get("presses", 0),
                         "pass": c.get("presses", 0) > 0 and c.get("releases", 0) > 0})
        return {"rows": rows, "live": live is not None, "connected": bool(link and link.alive)}

    def diagnostics(self):
        """[section, name, value] rows for the Diagnostics screen."""
        ui, sup, link = self.ui, self._sup(), self.ui.link
        st = self._link_status()
        out = []
        add = lambda sec, k, v: out.append([sec, k, "—" if v in (None, "") else str(v)])
        add("Mega", "Link", {"good": "Good", "stale": "Slow", "lost": "Lost"}.get(sup.link_state(), sup.link_state()))
        if link:
            stats = link.stats
            add("Mega", "Port", link.port.path)
            add("Mega", "State", st.get("state"))
            add("Mega", "Homed", st.get("homed"))
            if isinstance(st.get("theta"), (int, float)):
                add("Mega", "Position", "θ %.2f°, r %.2f mm" % (st["theta"], st["r"]))
            add("Mega", "Motors", st.get("motors"))
            add("Mega", "Pump", st.get("pump"))
            add("Mega", "Alarm", link.alarm or st.get("alarm"))
            add("Mega", "Switches", st.get("limits"))
            add("Mega", "Inputs", st.get("inputs"))
            add("Mega", "Restarts", link.reboots)
            add("Mega", "Lines", "%s sent, %s received" % (stats.get("sent"), stats.get("received")))
            add("Mega", "Replies", "%s ok, %s err" % (stats.get("ok"), stats.get("err")))
            if stats.get("last_reply_ms") is not None:
                add("Mega", "Reply time", "%s ms, max %s ms" % (stats["last_reply_ms"], stats["max_reply_ms"]))
            micro = [l for l in link.firmware if l.startswith("microstepping")]
            add("Mega", "Firmware", micro[0].replace("microstepping: ", "") if micro else "j_mega" if link.config_from_mega else None)
            add("Mega", "Last event", link.last_event)
        add("Session", "State", sup.s["state"])
        add("Session", "Turns", "By the arm" if sup.mode() == "arm" else "By hand")
        add("Session", "Stop", "On" if sup.latched else "Off")
        add("Camera", "Camera", "Answering" if sup.cam_ok else "Not answering")
        add("Keypad", "Keypad", "Connected" if self.connected() else "Not heard from")
        try:
            j = ui.jetson.snapshot()
            add("Jetson", "Temperature", "%s °C" % j.get("hottest_c") if j.get("hottest_c") is not None else None)
            add("Jetson", "CPU", "%s%%" % j.get("cpu_percent") if j.get("cpu_percent") is not None else None)
            mem = j.get("memory") or {}
            add("Jetson", "Memory", "%s of %s MB" % (mem.get("used_mb"), mem.get("total_mb")) if mem else None)
            add("Jetson", "Disk free", "%s GB" % j.get("disk_free_gb"))
            add("Jetson", "Addresses", ", ".join(j.get("addresses") or []))
        except Exception as e:
            add("Jetson", "Health", "unreadable: %s" % e)
        with ui.log_lock:
            tail = list(ui.log_lines[-6:])
        for line in tail:
            add("Log", "", line)
        return out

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
            rows += [{"key": "first", "label": "Starting page", "text": str(d["first"]) if d["first"] else "Read by the camera"},
                     {"key": "last", "label": "Last page", "text": str(d["last"]) if d["last"] else "Not set"}]
        rows += [{"key": "interval", "label": "Seconds a page", "text": "%d s" % src["interval"]},
                 {"key": "sheets", "label": "Sheets each turn", "text": str(src["sheets"])},
                 {"key": "timer_on", "label": "Timer", "text": "On" if src["timer_on"] else "Off"},
                 {"key": "turns", "label": "Turns", "text": "By the arm" if self.ui.turner.enabled() else "By hand"}]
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
            d[key] = max(0, min(9999, d[key] + sign * step))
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
        elif key == "turns":
            t = self.ui.turner
            if self._try(t.set_params, {"use_in_session": not t.enabled()}):
                self.toast("Turns: %s." % ("by the arm" if t.enabled() else "by hand: Next page captures"))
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
                        out = self.last_result or {}
                        self.toast("Session finished. Saved to %s." % out["saved"] if out.get("saved")
                                   else "Session finished, not saved: %s. The scan is under Results."
                                   % (out.get("save_error") or "no PDF"))
            # "Type the page" was chosen: open the starting page for typing
            if sup.take_want_first():
                self._go("setup")
                keys = [r["key"] for r in self.fields()]
                if "first" in keys:
                    self.cursor = keys.index("first")
                    self._start_entry()
            if self.entry and self._moving_now():
                self._cancel_entry("Number entry stopped: the arm is moving. 0 is STOP again.")
            # a question that went away resets its cursor
            if not self._session().get("attention"):
                self.answer = 0
            # the last-page setting follows the starting page when a session ends
            if self._state() in ("idle", "finished") and self._session().get("left") is not None:
                nxt = self._session()["left"] + 2
                if self.draft.get("_after") != self._session().get("name"):
                    self.draft["first"], self.draft["_after"] = nxt, self._session().get("name")

    def _busy_text(self):
        if not (self.job and self.job.is_alive()):
            return ""
        stage = getattr(self.ui.turner, "stage", None) if self.job_label == "Turn one page" else None
        return "%s (%s)" % (self.job_label, stage) if stage else self.job_label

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
                "entry": dict(self.entry) if self.entry else None,
                "keytest": self.keytest, "theme": self.theme, "camera_home": self.camera_home,
                "connected": self.connected(), "hints": self._hints(), "legend": LEGEND,
                "machine": self.machine_rows() if self.screen == "machine" else [],
                "busy": self._busy_text(),
                "confirm": self.confirm[0] if self.confirm and now - self.confirm[1] < CONFIRM_S else "",
                "switches": self.switch_rows() if self.screen == "switches" else None,
                "diag": self.diagnostics() if self.screen == "diag" else [],
                "turnstep": {"rows": self.turn_rows(), "stages": self.stage_list(), "running": self.ui.turner.running,
                             "waiting": self.ui.turner.waiting, "stage": self.ui.turner.stage,
                             "error": self.ui.turner.error, "finished": self.ui.turner.finished,
                             "touch": self.ui.turner.touch} if self.screen == "turnstep" else None,
            }

    def _hints(self):
        """The keys that do something right now, for the bar along the bottom."""
        sup, s, state = self._sup(), self._session(), self._state()
        if self.entry:
            e = self.entry
            return ([("0-9", "Digits")] + ([(".", "Point")] if e["decimal"] else []) + ([("-", "Minus")] if e["signed"] else [])
                    + [("/", "Delete"), ("*", "Cancel"), ("Enter", "Save")])
        if self.help:
            return [("/", "Close")]
        if sup.latched:
            return [(".", "Hold: release the stop")]
        if sup.doubt:
            return [("5", "The position is right"), ("0", "Stop")]
        if s.get("attention"):
            turn = [("+", "Turn anyway")] if s["attention"]["kind"] in TURN_CLEARS and state == "running" else []
            return [("8 2", "Choose"), ("5", "OK")] + turn + [("1", "Camera"), ("0", "Stop")]
        if self.screen == "menu":
            return [("8 2", "Choose"), ("5", "Open"), ("7", "Back"), ("0", "Stop")]
        if self.screen in ("setup", "display"):
            if self._entry_target():
                return [("8 2", "Row"), ("Enter", "Type a number"), ("4 6", "Change"), ("7", "Back")]
            go = [("Enter", "Start")] if self.screen == "setup" and state in ("idle", "finished") else \
                 [("Enter", "Resume")] if state == "paused" else []
            return [("8 2", "Row"), ("4 6", "Change")] + go + [("7", "Back")]
        if self.screen == "keytest":
            return [("7", "Back"), ("0", "Still stops")]
        if self.screen == "machine":
            if self.confirm and time.time() - self.confirm[1] < CONFIRM_S:
                return [("5", "Again: do it"), ("7", "Cancel"), ("0", "Stop")]
            return [("8 2", "Choose"), ("5", "Do it (moves: twice)"), ("7", "Back"), ("0", "Stop")]
        if self.screen == "switches":
            return [("5", "Clear the counts"), ("7", "Back"), ("0", "Stop")]
        if self.screen == "turnstep":
            if self.ui.turner.running:
                return [("8 2", "Choose"), ("5", "Do it"), ("0", "Stop")]
            if self.confirm and time.time() - self.confirm[1] < CONFIRM_S:
                return [("5", "Again: start"), ("7", "Cancel"), ("0", "Stop")]
            if self._entry_target():
                return [("8 2", "Row"), ("Enter", "Type a number"), ("4 6", "Change"), ("7", "Back"), ("0", "Stop")]
            return [("8 2", "Row"), ("5", "Start (twice)"), ("7", "Back"), ("0", "Stop")]
        if self.screen == "diag":
            return [("8 2", "Scroll"), ("7", "Back"), ("0", "Stop")]
        if self.screen in ("camera", "turns"):
            return [("7", "Back"), ("9", "Menu"), ("0", "Stop")]
        if state in ("running", "pausing"):
            return [("+", "Turn page"), ("Enter", "Pause"), ("-", "Timer"), ("0", "Stop")]
        if state == "paused":
            return [("Enter", "Resume"), ("*", "Hold: finish"), ("9", "Menu"), ("0", "Stop")]
        if self.confirm and self.confirm[0] == "turn_once" and time.time() - self.confirm[1] < CONFIRM_S:
            return [("+", "Again: turn one page"), ("0", "Stop")]
        return [("Enter", "Start"), ("+", "Turn one page"), ("9", "Menu"), ("1", "Camera"), ("/", "Help")]


def _label(meaning):
    for key, label, _ in LEGEND:
        if KEYS.get({"0": "KP0", ".": "KPDOT", "Enter": "KPENTER", "+": "KPPLUS", "-": "KPMINUS",
                     "*": "KPASTERISK", "/": "KPSLASH"}.get(key, "KP" + key)) == meaning:
            return label
    return meaning or ""


def _num(v):
    v = float(v)
    return ("%d" % v) if v == int(v) else ("%.1f" % v if abs(v * 10 - round(v * 10)) < 1e-6 else "%.2f" % v)


def _sentence(text):
    text = text.strip()
    return (text[:1].upper() + text[1:]).rstrip(".") + "." if text else ""
