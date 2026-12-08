"""The page turn: a right page is lifted with the roller and suction and laid
over to the left. Python 3.6, standard library.

The Jetson runs the turn one stage at a time; the Mega only moves, searches
and switches the pump:

  1 lift      from rest (low theta, r out) up to the middle, r in
  2 approach  over to the right, to where the search starts
  3 search    TOUCH: theta on to the right and down, slowly, until the touch
              switch on the boom closes (the roller is on the page). No touch
              by the "give up" angle: abort to rest
  4 bulge     from the touch point, r in and theta a little left, so the
              page bulges up
  5 pump on   then wait for the suction to build
  6 sweep     slowly left, pump still on, to the pump-off angle (85 deg)
  7 pump off  then wait for the page to let go
  8 out       r out, theta held
  9 rest      down to the rest pose

Every number is a parameter in turn_params.json, set from the Turn screen.
Speeds are percent of the axis top speed (the Mega's F). The touch search
never runs faster than the start speed (theta 3 deg/s unless tuned), so the
Mega can stop it dead on the switch.

Spine arc (the "spine" settings, off until the spine and the pivot-to-roller
distance are measured): the page is a flap hinged at the spine S, so during
the sweep the grip point G should stay on a circle around S. The arm moves G
on circles around its own pivot instead, which pushes G toward the spine and
scrunches the page. With the arc on, the sweep is planned in the page angle
phi: G(phi) = S + (rho - slack)(cos phi, sin phi), rho = |G - S| at the bulge
point, phi from the bulge point upward over the spine, a waypoint every
arc_step degrees, until theta reaches the pump-off angle (the last point is
placed exactly on it). Each waypoint becomes theta = atan2, r = |G - O| - r0.
The Mega joins the waypoints into one move without stopping (its queue is
planned as a whole). Coordinates: pivot O at (0, 0), x to the right, y up;
theta 0 points left, 90 up, 180 right, as on the screen.

Find spine (its own button): the roller can't reach the spine, and it is
fixed at an angle on the boom so it can only touch the right page. The book
sits in a cradle that keeps the spine at one x (spine_x, measured once).
The arm touches the right page at r1 and r2 (searching from
search_start_theta toward search_end_theta, as a turn does), lifting back
to the search start angle between touches. The two touches give a line along
the page; the spine is on that line at x = spine_x, which sets spine_y (so
it follows the book's thickness and the stack height). It is saved to the
parameters. It needs tool_r0 measured: the touches are placed with it. Measured 2026-11-30: 4.5 in
(114.3 mm) and 2.5 in (63.5 mm), so a = 95.0 mm at r = 0.

Park (its own button): pump off, r out to r max where the arm is, theta to
theta max, then both motors off. The arm rests there without power; turn the
motors on and home before moving again.

Abort (no touch, a refused move, Abort pressed): pump off, r out where the
arm is (skipped if r is already out), then straight to rest. The emergency stop moves nothing: `!` stops the arm and the
Mega turns the pump off itself.
"""
import json
import math
import os
import threading
import time


class TurnError(Exception):
    pass


class Stopped(Exception):
    """The emergency stop, or the link went: nothing more may move."""


# (group, key, label, unit, default, low, high). The Turn screen draws its
# fields from this list, so a new parameter only needs a line here.
PARAMS = [
    ("rest", "rest_right", "Rest on the right (off: the left rest)", "", False, None, None),
    ("rest", "rest_theta", "Left rest θ", "°", 10.0, 0, 180),
    ("rest", "rest_r", "Left rest r", "mm", 120.0, 0, 300),
    ("rest", "right_rest_theta", "Right rest θ", "°", 130.0, 0, 180),
    ("rest", "right_rest_r", "Right rest r (r max − 40)", "mm", 153.5, 0, 300),
    ("lift", "lift_theta", "θ", "°", 90.0, 0, 180),
    ("lift", "lift_r", "r", "mm", 40.0, 0, 300),
    ("lift", "lift_speed", "Speed", "%", 50.0, 1, 100),
    ("approach", "search_start_theta", "Search from θ", "°", 100.0, 0, 180),
    ("approach", "search_r", "r", "mm", 60.0, 0, 300),
    ("approach", "approach_speed", "Speed", "%", 50.0, 1, 100),
    ("search", "search_end_theta", "Give up at θ", "°", 135.0, 0, 180),
    ("search", "search_speed", "Fast part speed", "%", 50.0, 1, 100),
    ("search", "search_slow_deg", "Slow for the last (before the last touch)", "°", 6.0, 0, 90),
    ("bulge", "bulge_dtheta", "θ change (− = left)", "°", -2.0, -45, 45),
    ("bulge", "bulge_dr", "r change (− = in)", "mm", -5.0, -100, 100),
    ("bulge", "bulge_speed", "Speed", "%", 10.0, 1, 100),
    ("pump_on", "pump_wait_s", "Wait after pump on", "s", 0.5, 0, 10),
    ("sweep", "release_theta", "Pump off below θ", "°", 85.0, 0, 180),
    ("sweep", "sweep_dr", "r change on the way (− = in)", "mm", 0.0, -100, 100),
    ("sweep", "sweep_speed", "Speed", "%", 15.0, 1, 100),
    ("spine", "arc_sweep", "Sweep on a circle around the spine", "", False, None, None),
    ("spine", "spine_x", "Spine x, right of the pivot (measure once)", "mm", 0.0, -500, 500),
    ("spine", "spine_y", "Spine y, above the pivot (Find spine sets it)", "mm", -100.0, -500, 500),
    ("spine", "tool_r0", "Pivot to roller at r = 0", "mm", 0.0, 0, 1000),
    ("spine", "arc_slack", "Slack (radius shorter by)", "mm", 2.0, 0, 50),
    ("spine", "arc_step", "Waypoint every", "°", 5.0, 0.5, 30),
    ("find_spine", "probe_r1", "First r", "mm", 40.0, 0, 300),
    ("find_spine", "probe_r2", "Second r", "mm", 90.0, 0, 300),
    ("pump_off", "release_wait_s", "Wait after pump off", "s", 0.3, 0, 10),
    ("out", "out_r", "r out to", "mm", 120.0, 0, 300),
    ("out", "out_speed", "Speed", "%", 50.0, 1, 100),
    ("rest_return", "return_speed", "Speed", "%", 50.0, 1, 100),
]
DEFAULTS = dict((p[1], p[4]) for p in PARAMS)
# Machine settings kept with the turn settings but not shown in the turn
# form, and not part of a profile
DEFAULTS["use_in_session"] = False
DEFAULTS["restart_on_stall"] = False
NOT_IN_PROFILES = ("use_in_session", "restart_on_stall")
BOOL_KEYS = set(list(NOT_IN_PROFILES) + [p[1] for p in PARAMS if isinstance(p[4], bool)])


def rest_pose(p):
    """The rest the turn starts from and goes back to: the left one, or with
    rest_right the right one (2026-12-07: θ stalls on the left side, where
    the arm hangs toward the θ min switch; on the right it holds)."""
    if p.get("rest_right"):
        return [p["right_rest_theta"], p["right_rest_r"]]
    return [p["rest_theta"], p["rest_r"]]

STAGES = [
    ("lift", "Lift to the middle"),
    ("approach", "Over to the search start"),
    ("search", "Search down for the page"),
    ("bulge", "Bulge the page"),
    ("pump_on", "Pump on"),
    ("sweep", "Sweep left with suction"),
    ("pump_off", "Pump off"),
    ("out", "r out"),
    ("rest_return", "Down to rest"),
]
LIMIT_TOL = 0.01
PROFILE_NAME_MAX = 40   # characters in a turn profile's name


def load(path):
    params = dict(DEFAULTS)
    try:
        with open(path) as f:
            saved = json.load(f)
        for k in DEFAULTS:
            if k in saved:
                params[k] = bool(saved[k]) if k in BOOL_KEYS else float(saved[k])
    except (IOError, OSError, ValueError, TypeError):
        pass
    return params


def save(path, params):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(params, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


def clean(body, base):
    """Merges the fields of a request into base; numbers only, in range."""
    out = dict(base)
    for k, v in (body or {}).items():
        if k not in DEFAULTS:
            raise TurnError("unknown parameter: %s" % k)
        if k in BOOL_KEYS:
            out[k] = bool(v)
            continue
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise TurnError("%s must be a number" % k)
        lo, hi = [(p[5], p[6]) for p in PARAMS if p[1] == k][0]
        if not (math.isfinite(v) and lo <= v <= hi):
            raise TurnError("%s must be %g to %g" % (k, lo, hi))
        out[k] = v
    return out


def arm_xy(t, r, r0):
    """(theta, r) to (x, y) mm around the pivot."""
    R = r0 + r
    return -R * math.cos(math.radians(t)), R * math.sin(math.radians(t))


def arm_tr(x, y, r0):
    t = math.degrees(math.atan2(y, -x))
    if t < -90:
        t += 360
    return t, math.hypot(x, y) - r0


def arc_points(p, start):
    """The sweep waypoints on the circle around the spine, from the bulge
    point to the pump-off angle. Raises TurnError if it can't be done."""
    r0, sx, sy = p["tool_r0"], p["spine_x"], p["spine_y"]
    gx, gy = arm_xy(start[0], start[1], r0)
    rho = math.hypot(gx - sx, gy - sy) - p["arc_slack"]
    if rho < 5:
        raise TurnError("Spine arc: the bulge point is within %.0f mm of the spine" % (rho + p["arc_slack"]))
    phi0 = math.degrees(math.atan2(gy - sy, gx - sx))
    at = lambda phi: arm_tr(sx + rho * math.cos(math.radians(phi)), sy + rho * math.sin(math.radians(phi)), r0)
    first = at(phi0)
    if first[0] <= p["release_theta"]:
        raise TurnError("Spine arc: the bulge point is already left of the pump-off θ")
    pts, phi, last = [first], phi0, phi0
    while True:
        phi = min(phi + p["arc_step"], phi0 + 270.0)
        t, r = at(phi)
        if t <= p["release_theta"]:
            lo, hi = last, phi              # the crossing, placed on the pump-off angle
            for _ in range(40):
                mid = (lo + hi) / 2.0
                if at(mid)[0] > p["release_theta"]:
                    lo = mid
                else:
                    hi = mid
            pts.append(at(hi))
            break
        if phi >= phi0 + 270.0:
            raise TurnError("Spine arc: the circle never reaches the pump-off θ")
        pts.append((t, r))
        last = phi
    return [[round(t, 3), round(r, 3)] for t, r in pts]


def spine_from_touches(p, touches):
    """touches: the right page at r1 and r2, as (theta, r). The spine is on
    the line through them, at x = spine_x."""
    (x1, y1), (x2, y2) = [arm_xy(t, r, p["tool_r0"]) for t, r in touches]
    if abs(x2 - x1) < 1.0:
        raise TurnError("Find spine: the two touches are straight above each other, so the page's slope is unknown")
    y = y1 + (p["spine_x"] - x1) * (y2 - y1) / (x2 - x1)
    return p["spine_x"], y


def plan(p, touch=None):
    """The stages with their targets. Before a search has run, the touch
    point is a guess (the last touch, or the middle of the search)."""
    if touch is None:
        touch = ((p["search_start_theta"] + p["search_end_theta"]) / 2.0, p["search_r"])
    bulge = [touch[0] + p["bulge_dtheta"], touch[1] + p["bulge_dr"]]
    sweep_end = [p["release_theta"], bulge[1] + p["sweep_dr"]]
    to = {
        "lift": ([p["lift_theta"], p["lift_r"]], p["lift_speed"]),
        "approach": ([p["search_start_theta"], p["search_r"]], p["approach_speed"]),
        "search": ([p["search_end_theta"], p["search_r"]], p["search_speed"]),
        "bulge": (bulge, p["bulge_speed"]),
        "sweep": (sweep_end, p["sweep_speed"]),
        "out": ([p["release_theta"], p["out_r"]], p["out_speed"]),
        "rest_return": (rest_pose(p), p["return_speed"]),
    }
    out = []
    for key, label in STAGES:
        st = {"key": key, "label": label}
        if key in ("pump_on", "pump_off"):
            st.update(kind="pump", on=key == "pump_on", wait=p["pump_wait_s" if key == "pump_on" else "release_wait_s"])
        else:
            st.update(kind="touch" if key == "search" else "move", to=[round(to[key][0][0], 3), round(to[key][0][1], 3)],
                      feed=to[key][1])
        if key == "sweep" and p.get("arc_sweep"):
            try:
                st["path"] = arc_points(p, bulge)
                st["to"] = st["path"][-1]
                st["kind"] = "path"
            except TurnError as e:
                st["arc_error"] = str(e)
        out.append(st)
    return out


def problems(p, cfg):
    """Everything that would stop the turn, before anything moves."""
    out = []

    def inside(name, t, r):
        if not cfg["theta_min"] - LIMIT_TOL <= t <= cfg["theta_max"] + LIMIT_TOL:
            out.append("%s: θ %.1f° is outside %.1f to %.1f°" % (name, t, cfg["theta_min"], cfg["theta_max"]))
        if not cfg["r_min"] - LIMIT_TOL <= r <= cfg["r_max"] + LIMIT_TOL:
            out.append("%s: r %.1f mm is outside %.1f to %.1f mm" % (name, r, cfg["r_min"], cfg["r_max"]))

    inside("Right rest" if p.get("rest_right") else "Left rest", *rest_pose(p))
    inside("Lift", p["lift_theta"], p["lift_r"])
    inside("Search start", p["search_start_theta"], p["search_r"])
    inside("Search give-up", p["search_end_theta"], p["search_r"])
    inside("r out", p["release_theta"], p["out_r"])
    if p["search_end_theta"] <= p["search_start_theta"]:
        out.append("The search goes right: give up at a larger θ than it starts from")
    # the touch can come anywhere in the search: check both ends
    for name, t in (("search start", p["search_start_theta"]), ("give-up angle", p["search_end_theta"])):
        b = plan(p, (t, p["search_r"]))
        stage = dict((s["key"], s) for s in b)
        inside("Bulge after a touch at the %s" % name, *stage["bulge"]["to"])
        sw = stage["sweep"]
        if sw.get("arc_error"):
            out.append("%s (touch at the %s)" % (sw["arc_error"], name))
        elif sw.get("path"):
            bad = [q for q in sw["path"] if not (cfg["theta_min"] - LIMIT_TOL <= q[0] <= cfg["theta_max"] + LIMIT_TOL
                                                 and cfg["r_min"] - LIMIT_TOL <= q[1] <= cfg["r_max"] + LIMIT_TOL)]
            if bad:
                out.append("Spine arc after a touch at the %s: θ %.1f°, r %.1f mm is out of reach (move the spine or set the pivot distance)"
                           % (name, bad[0][0], bad[0][1]))
        else:
            inside("Sweep end after a touch at the %s" % name, *sw["to"])
    if p["search_start_theta"] + p["bulge_dtheta"] <= p["release_theta"]:
        out.append("The bulge must stay right of the pump-off θ, or there is nothing to sweep")
    return out


# θ slows down when r is far out: the arm is heavier on the θ motor there
# (2026-12-04, after r was extended from 144.59 to 193.5 mm, θ dropped more
# often at the far end). Up to FAR_R_FROM_MM a θ move runs at the speed asked
# for; beyond, the speed is capped, falling in a straight line to
# FAR_R_FEED_PCT percent at r max.
FAR_R_FROM_MM = 100.0      # was 145 / 50 %: θ still stalled at r 160 on the left (2026-12-07)
FAR_R_FEED_PCT = 40.0


def far_r_feed_cap(r, r_max):
    """The highest feed (percent) for a θ move that reaches out to r."""
    if r <= FAR_R_FROM_MM or r_max <= FAR_R_FROM_MM:
        return 100.0
    share = min(1.0, (r - FAR_R_FROM_MM) / (r_max - FAR_R_FROM_MM))
    return 100.0 - share * (100.0 - FAR_R_FEED_PCT)


def capped_feed(cfg, a, b, feed):
    """The feed a move from a to b really gets (see far_r_feed_cap)."""
    if abs(b[0] - a[0]) < 0.001:
        return feed
    return min(feed, far_r_feed_cap(max(a[1], b[1]), cfg["r_max"]))


def move_seconds(cfg, a, b, feed, theta_cap=None):
    """Rough time for one move, for timeouts and the estimate on screen."""
    feed = capped_feed(cfg, a, b, feed)
    ts = cfg["theta_speed"] * feed / 100.0
    rs = cfg["r_speed"] * feed / 100.0
    if theta_cap:   # a touch search: capped by the Mega (older firmware: at the start speed)
        ts = min(ts, cfg.get("theta_touch", cfg["theta_start"]))
        rs = min(rs, cfg.get("r_touch", cfg["r_start"]))
    return max(abs(b[0] - a[0]) / max(ts, 1e-6), abs(b[1] - a[1]) / max(rs, 1e-6))


class TurnRunner:
    """Runs the stages in a thread. step=True stops before each stage until
    step() (one more), carry_on() (the rest) or abort()."""

    def __init__(self, get_link, log, path):
        self.get_link, self.log, self.path = get_link, log, path
        self.params = load(path)
        self.thread = None
        self.lock = threading.Lock()
        self.go = threading.Event()
        self._reset()
        self.last_touch = self._load_last_touch()   # (theta, r) of the last real touch, kept across restarts
        self.history = []           # the last few turns: time, touch, result
        self.profile = None         # the profile last loaded or saved (its name)
        self.parking = None         # the park stage while parking
        self.probing = None         # the Find spine stage while it runs
        self.spine_result = None    # the last Find spine: touches, spine or error
        self.park_error = None
        self.park_note = None        # a park that ended on the theta_max switch says so here
        self.parked = False

    def _reset(self):
        self.stage = None
        self.stepping = False
        self.waiting = False
        self.stop_requested = False
        self.abort_requested = False
        self.touch = None
        self.error = None
        self.finished = False
        self.aborted = False
        self.started_at = None
        self.ended_at = None
        self.plan = None

    @property
    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def enabled(self):
        return bool(self.params.get("use_in_session"))

    # ----- parameters -----
    def set_params(self, body):
        if self.running:
            raise TurnError("a turn is running")
        self.params = clean(body, self.params)
        save(self.path, self.params)
        return self.params

    # ----- the last touch, kept so the first search after a restart can go fast too -----
    def _touch_path(self):
        return os.path.join(os.path.dirname(os.path.abspath(self.path)), "turn_last_touch.json")

    def _load_last_touch(self):
        try:
            with open(self._touch_path()) as f:
                t = json.load(f)
            return (float(t[0]), float(t[1]))
        except (IOError, OSError, ValueError, TypeError, IndexError):
            return None

    def _save_last_touch(self):
        try:
            save(self._touch_path(), list(self.last_touch))
        except (IOError, OSError):
            pass

    # ----- named profiles: sets of turn settings saved under a name -----
    # They live in turn_profiles.json beside turn_params.json. "Use for
    # session turns" is not part of a profile: loading one leaves it as it is.
    def _profiles_path(self):
        return os.path.join(os.path.dirname(os.path.abspath(self.path)), "turn_profiles.json")

    def profiles(self):
        try:
            with open(self._profiles_path()) as f:
                saved = json.load(f)
            return saved if isinstance(saved, dict) else {}
        except (IOError, OSError, ValueError):
            return {}

    @staticmethod
    def _profile_name(name):
        name = " ".join(str(name or "").split())
        if not name:
            raise TurnError("give the profile a name")
        if len(name) > PROFILE_NAME_MAX:
            raise TurnError("profile names are at most %d characters" % PROFILE_NAME_MAX)
        return name

    def save_profile(self, name, body=None):
        """Saves the settings (body merged over the current ones, as Save
        would) under name, replacing a profile of that name."""
        name = self._profile_name(name)
        values = clean(body, self.params) if body else dict(self.params)
        for k in NOT_IN_PROFILES:
            values.pop(k, None)
        allp = self.profiles()
        allp[name] = values
        save(self._profiles_path(), allp)
        self.profile = name
        return name

    def load_profile(self, name):
        """Makes a profile the current settings (and saves them as such)."""
        name = self._profile_name(name)
        allp = self.profiles()
        if name not in allp:
            raise TurnError("no profile named \"%s\"" % name)
        values = {k: v for k, v in allp[name].items() if k in DEFAULTS and k not in NOT_IN_PROFILES}
        if self.running:
            raise TurnError("a turn is running")
        self.params = clean(values, self.params)
        save(self.path, self.params)
        self.profile = name
        return self.params

    def delete_profile(self, name):
        name = self._profile_name(name)
        allp = self.profiles()
        if allp.pop(name, None) is None:
            raise TurnError("no profile named \"%s\"" % name)
        save(self._profiles_path(), allp)
        if self.profile == name:
            self.profile = None

    def check(self):
        link = self.get_link()
        if not link:
            raise TurnError("not connected")
        bad = problems(self.params, link.config)
        if bad:
            raise TurnError("; ".join(bad))
        if "touch" not in str(link.config.get("features", "")):
            raise TurnError("the Mega's firmware has no touch search: flash the current j_mega")

    # ----- running -----
    def start(self, step=False, params=None):
        if self.running:
            raise TurnError("a turn is already running")
        if params:
            self.set_params(params)
        self.check()
        link = self.get_link()
        if link.status.get("homed") != "theta,r":
            raise TurnError("the arm is not homed")
        if "touch" in str(link.status.get("inputs", "")).split(","):
            raise TurnError("the touch switch is pressed before the turn: check the roller")
        self._reset()
        self.stepping = step
        self.started_at = time.time()
        self.plan = plan(self.params, self.last_touch)
        self.thread = threading.Thread(target=self._run, args=(dict(self.params),), daemon=True)
        self.thread.start()

    def step(self):
        if self.parking or self.probing:
            raise TurnError("the arm is parking or finding the spine")
        if not self.waiting:
            raise TurnError("the turn is not waiting for a step")
        self.go.set()

    def carry_on(self):
        if self.parking or self.probing:
            raise TurnError("the arm is parking or finding the spine")
        if not self.running:
            raise TurnError("no turn is running")
        self.stepping = False
        self.go.set()

    def abort(self):
        """Pump off, r out where the arm is, then rest."""
        if self.parking or self.probing:
            raise TurnError("the arm is parking or finding the spine")
        if not self.running:
            raise TurnError("no turn is running")
        self.abort_requested = True
        self.go.set()

    def stop(self):
        """The emergency stop: `!` at once, nothing more moves."""
        self.stop_requested = True
        self.go.set()
        link = self.get_link()
        if link and link.alive:
            link.stop()

    def _gate(self, key):
        """Before a stage: wait for Step while stepping."""
        self.stage = key
        if self.stop_requested:
            raise Stopped()
        if self.abort_requested:
            raise TurnError("aborted")
        if not self.stepping:
            return
        self.waiting = True
        self.go.clear()
        while not self.go.wait(0.1):
            if self.stop_requested:
                break
        self.waiting = False
        if self.stop_requested:
            raise Stopped()
        if self.abort_requested:
            raise TurnError("aborted")

    def _wait_done(self, link, before, alarms, seconds):
        deadline = time.time() + seconds * 2 + 10
        while link.done_count == before:
            if self.stop_requested:
                raise Stopped()
            if not link.alive:
                raise Stopped()
            if link.alarm_count != alarms:
                raise TurnError("limit switch alarm: %s" % link.alarm)
            if time.time() > deadline:
                raise TurnError("the arm did not finish the move in time")
            time.sleep(0.02)

    def _move(self, link, to, feed, now):
        if abs(to[0] - now[0]) < 0.001 and abs(to[1] - now[1]) < 0.001:
            return list(to)               # already there: a zero move may never answer "done"
        before, alarms = link.done_count, link.alarm_count
        link.move(to[0], to[1], feed)
        self._wait_done(link, before, alarms, move_seconds(link.config, now, to, feed))
        return list(to)

    def _path(self, link, pts, feed, now):
        """Streams waypoints; the Mega joins them into one move. Waits until
        the arm stands at the last one."""
        before, alarms = link.done_count, link.alarm_count
        seconds, a = 0.0, now
        for q in pts:
            seconds += move_seconds(link.config, a, q, feed)
            a = q
        for q in pts:
            if self.stop_requested:
                raise Stopped()
            link.move(q[0], q[1], feed, quiet=True)
        end = list(pts[-1])
        deadline = time.time() + seconds * 2 + 10
        while True:   # a "done" alone could come early if the queue ran dry: also be at the last point
            if self.stop_requested or not link.alive:
                raise Stopped()
            if link.alarm_count != alarms:
                raise TurnError("limit switch alarm: %s" % link.alarm)
            st = link.status
            if (link.done_count != before and abs(st.get("theta", 1e9) - end[0]) < 0.02
                    and abs(st.get("r", 1e9) - end[1]) < 0.02):
                return end
            if time.time() > deadline:
                raise TurnError("the arm did not finish the spine arc in time")
            time.sleep(0.02)

    def _fast_search(self, link, p, now):
        """The touch search itself can only run at the θ start speed (it has
        to stop dead on the switch), whatever F it is given. So when the page
        was touched before at this r, go there quickly at search_speed with a
        plain move, stopping search_slow_deg short of that touch; the slow
        search does only the rest. Returns where the arm is."""
        last = self.last_touch
        margin = p["search_slow_deg"]
        if not last or margin <= 0 or abs(last[1] - p["search_r"]) > 1.0:
            return now
        fast_to = min(last[0] - margin, p["search_end_theta"])
        if fast_to <= now[0] + 0.5:
            return now
        now = self._move(link, [fast_to, p["search_r"]], p["search_speed"], now)
        link.log("fast search to θ %.1f° (%.1f° short of the last touch), then slowly" % (fast_to, margin))
        t0 = time.time()                  # a status from after the move, not one from before it ended
        while getattr(link, "status_time", t0 + 1) <= t0 and time.time() - t0 < 1.0:
            time.sleep(0.02)
        if "touch" in str(link.status.get("inputs", "")).split(","):
            # the page is closer than last time: back to the search start and search the whole way
            back = p["search_start_theta"]
            link.log("the page is already touched: back to θ %.1f° and search from there" % back)
            now = self._move(link, [back, p["search_r"]], p["search_speed"], now)
            deadline = time.time() + 3
            while "touch" in str(link.status.get("inputs", "")).split(","):
                if time.time() > deadline:
                    raise TurnError("the touch switch stays pressed after backing off")
                time.sleep(0.05)
        return now

    def _run(self, p):
        link = self.get_link()
        stages = dict((s["key"], s) for s in self.plan)
        try:
            st = link.status
            now = [st.get("theta", 0.0), st.get("r", 0.0)]
            link.log("page turn%s" % (", step by step" if self.stepping else ""))
            for key in ("lift", "approach"):
                self._gate(key)
                now = self._move(link, stages[key]["to"], stages[key]["feed"], now)

            self._gate("search")
            s = stages["search"]
            now = self._fast_search(link, p, now)
            before, alarms = link.done_count, link.alarm_count
            link.touch_result = None
            link.touch_search(s["to"][0], s["to"][1], s["feed"])
            self._wait_done(link, before, alarms, move_seconds(link.config, now, s["to"], s["feed"], True))
            res = link.touch_result
            if not res or not res.get("hit"):
                raise TurnError("no page found by θ %.1f°" % p["search_end_theta"])
            self.touch = self.last_touch = (res["theta"], res["r"])
            self._save_last_touch()
            link.log("touch at θ %.2f°, r %.2f mm" % self.touch)
            self.plan = plan(p, self.touch)          # the rest follows from the real touch
            stages = dict((x["key"], x) for x in self.plan)
            now = list(self.touch)

            self._gate("bulge")
            now = self._move(link, stages["bulge"]["to"], stages["bulge"]["feed"], now)
            self._gate("pump_on")
            link.pump(True)
            self._sleep(p["pump_wait_s"])
            self._gate("sweep")
            sw = stages["sweep"]
            if sw.get("arc_error"):
                raise TurnError(sw["arc_error"])
            if sw.get("path"):
                now = self._path(link, sw["path"], sw["feed"], now)
            else:
                now = self._move(link, sw["to"], sw["feed"], now)
            self._gate("pump_off")
            link.pump(False)
            self._sleep(p["release_wait_s"])
            for key in ("out", "rest_return"):
                self._gate(key)
                now = self._move(link, stages[key]["to"], stages[key]["feed"], now)
            self.finished = True
            self.stage = None
            link.log("page turn done in %.1f s" % (time.time() - self.started_at))
        except Stopped:
            link.log("page turn stopped at %s" % self.stage)
        except Exception as e:      # TurnError, LinkError: pump off, go back to rest
            self.error = str(e)
            link.log("page turn: %s, going back to rest" % e)
            self._back_to_rest(link, p)
        finally:
            self.waiting = False
            self.ended_at = time.time()
            self.history = [{"time": time.strftime("%H:%M:%S"), "touch": self.touch,
                             "result": "done" if self.finished else self.error or "stopped",
                             "seconds": round(self.ended_at - self.started_at, 1)}] + self.history[:9]

    def _sleep(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            if self.stop_requested:
                raise Stopped()
            time.sleep(0.02)

    def _back_to_rest(self, link, p):
        try:
            link.pump(False)
        except Exception as e:
            link.log("pump off failed: %s" % e)
        if self.stop_requested or not link.alive:
            return
        try:
            if link.alarm_count and str(link.status.get("alarm", "none")) != "none":
                link.log("not moving back: clear the alarm and home first")
                return
            st = link.status
            now = [st.get("theta", 0.0), st.get("r", 0.0)]
            self.aborted = True
            # r out where it is first (as the normal "out" stage does), so the
            # roller leaves the page, then straight down to rest
            moves = []
            if now[1] < p["out_r"] - 0.5:
                moves.append(("abort_out", [now[0], p["out_r"]], p["out_speed"]))
            moves.append(("abort_rest", rest_pose(p), p["return_speed"]))
            for key, to, feed in moves:
                self.stage = key
                now = self._move(link, to, feed, now)
            self.stage = None
        except Stopped:
            pass
        except Exception as e:
            link.log("could not go back to rest: %s" % e)

    # ----- finding the spine -----
    def find_spine(self, params=None):
        """Touches both pages twice and sets the spine where their lines meet."""
        if self.running:
            raise TurnError("a turn, park or spine search is running")
        if params:
            self.set_params(params)
        link = self.get_link()
        if not link or not link.alive:
            raise TurnError("not connected")
        if link.status.get("homed") != "theta,r":
            raise TurnError("the arm is not homed")
        if "touch" not in str(link.config.get("features", "")):
            raise TurnError("the Mega's firmware has no touch search: flash the current j_mega")
        if "touch" in str(link.status.get("inputs", "")).split(","):
            raise TurnError("the touch switch is pressed: check the roller")
        p, cfg = self.params, link.config
        bad = []
        if abs(p["probe_r2"] - p["probe_r1"]) < 10:
            bad.append("the two r values must be at least 10 mm apart")
        if p["search_end_theta"] <= p["search_start_theta"]:
            bad.append("the right page search goes right: give up at a larger θ")
        for t in (p["search_start_theta"], p["search_end_theta"], p["lift_theta"]):
            for r in (p["probe_r1"], p["probe_r2"]):
                if not (cfg["theta_min"] - LIMIT_TOL <= t <= cfg["theta_max"] + LIMIT_TOL and cfg["r_min"] - LIMIT_TOL <= r <= cfg["r_max"] + LIMIT_TOL):
                    bad.append("θ %.1f°, r %.1f mm is out of reach" % (t, r))
        if bad:
            raise TurnError("Find spine: " + "; ".join(sorted(set(bad))))
        self.stop_requested = False
        self.probing = "up to the lift pose"
        self.spine_result = {"touches": [], "spine": None, "error": None}
        self.thread = threading.Thread(target=self._find_spine, args=(dict(p),), daemon=True)
        self.thread.start()

    def _find_spine(self, p):
        link = self.get_link()
        res = self.spine_result
        st = link.status
        now = [st.get("theta", 0.0), st.get("r", 0.0)]
        up = None                   # where to lift back to if something fails
        try:
            link.pump(False)
            link.log("finding the spine: two touches on the right page")
            now = self._move(link, [p["lift_theta"], p["lift_r"]], p["lift_speed"], now)
            probes = [("right", p["search_start_theta"], p["search_end_theta"], p["probe_r1"]),
                      ("right", p["search_start_theta"], p["search_end_theta"], p["probe_r2"])]
            for i, (side, start, end, r) in enumerate(probes):
                self.probing = "%s page, r %.0f mm" % (side, r)
                up = [start, r]
                now = self._move(link, [start, now[1]], p["approach_speed"], now)   # θ first: off the page
                now = self._move(link, up, p["approach_speed"], now)
                before, alarms = link.done_count, link.alarm_count
                link.touch_result = None
                link.touch_search(end, r, p["search_speed"])
                self._wait_done(link, before, alarms, move_seconds(link.config, now, [end, r], p["search_speed"], True))
                hit = link.touch_result
                if not hit or not hit.get("hit"):
                    raise TurnError("no %s page found at r %.0f mm by θ %.1f°" % (side, r, end))
                res["touches"].append([round(hit["theta"], 3), round(hit["r"], 3)])
                link.log("spine probe %d: %s page at θ %.2f°, r %.2f mm" % (i + 1, side, hit["theta"], hit["r"]))
                now = [hit["theta"], hit["r"]]
                now = self._move(link, up, p["approach_speed"], now)               # lift off
            sx, sy = spine_from_touches(p, res["touches"])
            res["spine"] = [round(sx, 1), round(sy, 1)]
            self.params = clean({"spine_y": res["spine"][1]}, self.params)
            save(self.path, self.params)
            link.log("spine found at x %.1f mm, y %.1f mm from the pivot (saved)" % (sx, sy))
            self.probing = "back to the lift pose"
            now = self._move(link, [p["lift_theta"], p["lift_r"]], p["lift_speed"], now)
        except Stopped:
            res["error"] = "stopped"
            link.log("spine search stopped")
        except Exception as e:
            res["error"] = str(e)
            link.log("spine search: %s" % e)
            if up and not self.stop_requested and link.alive and not (link.alarm_count and str(link.status.get("alarm", "none")) != "none"):
                try:   # lift off the page, then to the lift pose
                    st = link.status
                    now = self._move(link, up, p["approach_speed"], [st.get("theta", 0.0), st.get("r", 0.0)])
                    self._move(link, [p["lift_theta"], p["lift_r"]], p["lift_speed"], now)
                except Exception as e2:
                    link.log("could not lift back: %s" % e2)
        finally:
            self.probing = None

    # ----- parking -----
    def park(self):
        """Pump off, r out to r max, theta to theta max, then both motors off."""
        if self.running:
            raise TurnError("a turn or park is running")
        link = self.get_link()
        if not link or not link.alive:
            raise TurnError("not connected")
        if link.status.get("homed") != "theta,r":
            raise TurnError("the arm is not homed")
        self.stop_requested = False
        self.park_error, self.parked = None, False
        self.parking = "park_r"
        self.thread = threading.Thread(target=self._park, args=(dict(self.params),), daemon=True)
        self.thread.start()

    def _park(self, p):
        link = self.get_link()
        try:
            link.pump(False)
            cfg, st = link.config, link.status
            now = [st.get("theta", 0.0), st.get("r", 0.0)]
            link.log("parking: r to the out position, theta to its max, then r out and motors off")
            # Swing θ with r no further out than out_r (the turn's own
            # travelling radius), then put r out at the end of the sweep: a θ
            # swing at r max needed more torque than the θ motor has
            # (2026-12-04). r first, where the arm is, so the roller leaves
            # the page before θ moves.
            swing_r = min(max(p["out_r"], cfg["r_min"]), cfg["r_max"])
            now = self._move(link, [now[0], swing_r], p["return_speed"], now)
            self.parking = "park_theta"
            self.park_note = None
            tripped = False
            try:
                now = self._move(link, [cfg["theta_max"], swing_r], p["return_speed"], now)
            except TurnError:
                # The theta_max switch is the end of the sweep: tripping it on
                # the way to theta max puts the arm where a park means to, so
                # clear the alarm (homing needs it clear) and carry on to
                # motors off. Anything else, or a stop, still ends the park
                # with the motors on, so the arm is not dropped in mid air.
                if self.stop_requested or link.alarm != "theta_max":
                    raise
                link.send("CLEAR")
                self.park_note = ("theta_max tripped before the θ maximum (%.2f°): run Sweep max to set it"
                                  % cfg["theta_max"])
                link.log("parking: " + self.park_note)
                tripped = True
            if self.stop_requested:
                raise Stopped()
            if not tripped:
                # after an alarm the Mega takes no moves until it is homed again,
                # so r stays where it is then
                self.parking = "park_r_out"
                now = self._move(link, [cfg["theta_max"], cfg["r_max"]], p["return_speed"], now)
            if self.stop_requested:
                raise Stopped()
            self.parking = "park_off"
            link.set_motors(False)
            self.parked = True
            link.log("parked at r %.2f mm, θ at its end, motors off" % now[1])
        except Stopped:
            self.park_error = "stopped"
            link.log("parking stopped")
        except Exception as e:
            self.park_error = str(e)
            link.log("parking: %s" % e)
        finally:
            self.parking = None

    def go_rest(self):
        """Moves to the rest pose (the arm must be free)."""
        link = self.get_link()
        p = self.params
        to = rest_pose(p)
        link.move(to[0], to[1], p["return_speed"])

    def snapshot(self):
        cfg = self.get_link().config if self.get_link() else None
        preview = self.plan if self.running and self.plan else plan(self.params, self.touch or self.last_touch)
        secs = None
        if cfg:
            secs, now = 0.0, rest_pose(self.params)
            for s in preview:
                if s["kind"] == "pump":
                    secs += s["wait"]
                elif s.get("path"):
                    for q in s["path"]:
                        secs += move_seconds(cfg, now, q, s["feed"])
                        now = q
                else:
                    secs += move_seconds(cfg, now, s["to"], s["feed"], s["kind"] == "touch")
                    now = s["to"]
        end = self.ended_at or time.time()
        return {
            "params": self.params, "defaults": DEFAULTS,
            "profiles": sorted(self.profiles(), key=lambda n: n.lower()), "profile": self.profile,
            "schema": [{"group": g, "key": k, "label": l, "unit": u, "low": lo, "high": hi, "bool": isinstance(d, bool)}
                       for g, k, l, u, d, lo, hi in PARAMS],
            "stages": [{"key": k, "label": l} for k, l in STAGES], "plan": preview,
            "problems": problems(self.params, cfg) if cfg else [], "estimate_s": round(secs, 1) if secs else None,
            "running": self.running and not self.parking and not self.probing, "parking": self.parking,
            "probing": self.probing, "spine_result": self.spine_result,
            "park_error": self.park_error, "park_note": self.park_note, "parked": self.parked, "stage": self.stage, "stepping": self.stepping, "waiting": self.waiting,
            "touch": self.touch, "last_touch": self.last_touch, "error": self.error, "finished": self.finished,
            "aborted": self.aborted, "seconds": round(end - self.started_at, 1) if self.started_at else None,
            "history": self.history,
        }
