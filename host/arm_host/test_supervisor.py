#!/usr/bin/env python3
"""The safety and session rules, run against the fake Mega and fake camera.

  python3 test_supervisor.py

Nothing here touches hardware. Python 3.6, standard library.
"""
import os
import tempfile
import threading
import math
import time
import unittest

import arm_host
import fake_cam
import page_turn
from supervisor import Busy, CamClient, Supervisor

# A short turn around the fake page (its touch switch closes past 118 deg)
FAST_TURN = {"rest_theta": 80, "rest_r": 20, "lift_theta": 90, "lift_r": 10, "search_start_theta": 112,
             "search_r": 10, "search_end_theta": 125, "bulge_dtheta": -2, "bulge_dr": -2, "release_theta": 108,
             "out_r": 20, "pump_wait_s": 0, "release_wait_s": 0}


def wait(cond, seconds=8.0):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


class Stall(unittest.TestCase):
    """Restart on stall: θ falls onto its min switch, the app homes θ and goes back to rest."""

    def setUp(self):
        self.lines = []
        self.state = arm_host.UIState(None, True, "http://127.0.0.1:1")
        self.state.log = self.lines.append
        self.dir = tempfile.mkdtemp()
        self.state.turner = page_turn.TurnRunner(lambda: self.state.link, self.state.log,
                                                 os.path.join(self.dir, "turn.json"))
        self.state.connect()
        self.link = self.state.link
        self.link.tune({"theta_speed": 300, "theta_start": 300, "r_speed": 300, "r_start": 300})
        self.link.home("all")
        self.state.turner.set_params({"restart_on_stall": True, "rest_theta": 20, "rest_r": 50})
        self.assertTrue(wait(lambda: self.link.status.get("homed") == "theta,r", 10))

    def tearDown(self):
        self.state.disconnect(by_user=True)

    def go(self, theta, r):
        self.link.move(theta, r, 100)
        self.assertTrue(wait(lambda: abs(self.link.status.get("theta", 0) - theta) < 0.01, 20))

    def test_an_alarm_on_theta_min_homes_theta_and_goes_to_rest(self):
        self.go(60, 50)
        sent, orig = [], self.link.send
        self.link.send = lambda line, *a, **k: (sent.append(line), orig(line, *a, **k))[1]
        self.state._on_link_event(self.link, "alarm", "theta_min", True)
        self.assertTrue(wait(lambda: self.state.stall["count"] == 1 and not self.state.stall["recovering"], 30),
                        self.state.stall)
        self.assertIn("HOME_T", sent)
        self.assertNotIn("HOME", sent)                          # r keeps its homing
        self.assertTrue(wait(lambda: abs(self.link.status.get("theta", 0) - 20) < 0.01, 20))
        self.assertEqual(self.link.status.get("homed"), "theta,r")

    def test_far_out_it_pulls_r_in_before_homing_theta(self):
        """2026-12-07: stalled at r 160, θ could not lift the arm off its switch."""
        self.state.turner.set_params({"rest_theta": 25, "rest_r": 160})
        self.go(60, 160)
        sent, orig = [], self.link.send
        self.link.send = lambda line, *a, **k: (sent.append(line), orig(line, *a, **k))[1]
        self.state._on_link_event(self.link, "alarm", "theta_min", True)
        self.assertTrue(wait(lambda: self.state.stall["count"] == 1 and not self.state.stall["recovering"], 30),
                        self.state.stall)
        moves = [l.rsplit(" F ", 1)[0] for l in sent if l.startswith(("T ", "R "))]
        self.assertEqual(moves, ["R %.3f" % arm_host.STALL_R_IN_MM, "T 25.000 R %.3f" % arm_host.STALL_R_IN_MM,
                                 "T 25.000 R 160.000"])
        r_in = next(i for i, l in enumerate(sent) if l.startswith("R "))
        self.assertLess(r_in, sent.index("HOME_T"))             # r in before θ homes
        self.assertTrue(wait(lambda: abs(self.link.status.get("r", 0) - 160) < 0.01, 20))

    def test_the_switch_next_to_its_min_is_not_a_stall(self):
        self.go(2.5, 50)
        self.state._on_link_event(self.link, "switch", "theta_min", True)
        time.sleep(0.5)
        self.assertEqual(self.state.stall["count"], 0)
        self.assertIsNone(self.state.stall["note"])

    def test_off_only_says_so(self):
        self.state.turner.set_params({"restart_on_stall": False})
        self.go(60, 50)
        self.state._on_link_event(self.link, "switch", "theta_min", True)
        time.sleep(0.3)
        self.assertEqual(self.state.stall["count"], 0)
        self.assertTrue(any("Restart on stall" in l for l in self.lines))

    def test_gives_up_after_too_many(self):
        self.state.stall_times = [time.time()] * arm_host.STALL_MAX_RESTARTS
        self.state._on_link_event(self.link, "alarm", "theta_min", True)
        self.assertTrue(wait(lambda: self.state.stall["note"] and "not restarting again" in self.state.stall["note"], 5))
        self.assertEqual(self.state.stall["count"], 0)

    def test_no_session_cycle_starts_while_restarting(self):
        self.state.sup.touch()
        self.state.stall["recovering"] = True
        with self.assertRaises(Busy):
            self.state.sup._need_arm()
        self.state.stall["recovering"] = False
        self.state.sup._need_arm()                              # fine again

    def test_restart_on_stall_is_not_in_profiles(self):
        t = self.state.turner
        t.save_profile("p")
        self.assertNotIn("restart_on_stall", t.profiles()["p"])


class Rig(unittest.TestCase):
    with_turn = True

    def setUp(self):
        self.cam = fake_cam.Cam()
        self.cam.capture_s = 0.05
        self.server = fake_cam.serve("127.0.0.1", 0, cam=self.cam)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.dir = tempfile.mkdtemp()
        self.lines = []
        self.link = arm_host.MegaLink(fake=True, log=self.lines.append)
        self.runner = arm_host.PathRunner(self.link)
        self.link.tune({"theta_speed": 300, "theta_start": 300, "r_speed": 300, "r_start": 300})
        self.link.set_homed(10.0, 4.0)
        self.turner = page_turn.TurnRunner(lambda: self.link, self.lines.append, os.path.join(self.dir, "turn.json"))
        self.turner.set_params(dict(FAST_TURN, use_in_session=self.with_turn))
        self.sup = Supervisor(lambda: self.link, lambda: self.runner,
                              CamClient("http://127.0.0.1:%d" % self.server.server_address[1]),
                              self.lines.append, get_turner=lambda: self.turner, settle_s=0.05)
        self.sup.touch()
        self.beat = True
        threading.Thread(target=self._heartbeat, daemon=True).start()
        wait(lambda: self.link.status.get("homed") == "theta,r")

    def _heartbeat(self):
        while self.beat:
            self.sup.touch()
            time.sleep(0.1)

    def tearDown(self):
        self.beat = False
        self.sup.alive = False
        self.link.close()
        self.server.shutdown()

    def begin(self):
        self.sup.start({"first": 216, "interval": 60})
        self.assertTrue(wait(lambda: not self.sup.cycle_busy()))

    def snap(self):
        return self.sup.snapshot()


class Stop(Rig):
    def test_stop_latches_until_released(self):
        self.sup.estop("test")
        with self.assertRaises(Busy):
            self.sup.gate()
        self.sup.release()
        wait(lambda: not self.sup.mega_moving())
        self.sup.gate()

    def test_stop_with_no_link_still_latches(self):
        self.link.close()
        out = self.sup.estop("test")
        self.assertFalse(out["reached"])
        self.assertTrue(self.sup.latched)

    def test_stop_during_turn_stops_arm_and_doubts_position(self):
        self.begin()
        self.sup.next_page()
        self.assertTrue(wait(lambda: self.link.status.get("state") == "run"))
        self.sup.estop("test")
        self.assertTrue(wait(lambda: self.link.status.get("state") == "idle", 2))
        s = self.snap()
        self.assertEqual(s["session"]["state"], "paused")
        self.assertTrue(s["safety"]["doubt"])
        self.assertEqual(self.cam.sheets, [0])       # no capture after a stopped turn
        self.sup.release()
        self.assertTrue(wait(lambda: not self.sup.cycle_busy()))
        with self.assertRaises(Busy):
            self.sup.resume({})                      # position first
        self.sup.confirm_position()
        self.sup.resume({})

    def test_stop_is_not_blocked_by_a_slow_capture(self):
        self.begin()
        self.cam.capture_s = 1.0
        self.sup.next_page()
        self.assertTrue(wait(lambda: self.snap()["session"]["phase"] in ("capturing", "reading")))
        t = time.time()
        self.sup.estop("test")
        self.assertLess(time.time() - t, 0.2)


class Owner(Rig):
    def test_two_clients_one_claim(self):
        got = []

        def try_it():
            try:
                self.sup.gate()
                got.append(1)
            except Busy:
                pass
        threads = [threading.Thread(target=try_it) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(got), 1)

    def test_session_owns_the_arm(self):
        self.begin()
        time.sleep(arm_host_claim())
        with self.assertRaises(Busy):
            self.sup.gate()
        self.sup.pause()
        self.sup.gate()

    def test_moving_arm_refuses(self):
        self.link.tune({"theta_speed": 30})
        self.link.move(100, 4)
        self.assertTrue(wait(lambda: self.link.status.get("state") == "run"))
        time.sleep(arm_host_claim())
        with self.assertRaises(Busy):
            self.sup.gate()


def arm_host_claim():
    return 0.45


class Session(Rig):
    def test_turn_then_capture_advances_the_page(self):
        self.begin()
        self.assertEqual(self.snap()["session"]["left"], 216)
        self.sup.next_page()
        self.assertTrue(wait(lambda: self.snap()["session"]["turn"] == 1))
        self.assertEqual(self.snap()["session"]["left"], 218)
        self.assertEqual(self.cam.sheets, [0, 1])

    def test_timer_turns_on_its_own(self):
        self.begin()
        self.sup.settings({"interval": 5})
        self.sup.s["deadline"] = time.time() + 0.1
        self.assertTrue(wait(lambda: self.snap()["session"]["left"] == 218))

    def test_pause_waits_for_the_turn(self):
        self.begin()
        self.sup.next_page()
        self.sup.pause()
        self.assertEqual(self.snap()["session"]["state"], "pausing")
        self.assertTrue(wait(lambda: self.snap()["session"]["state"] == "paused"))
        self.assertEqual(self.snap()["session"]["left"], 218)

    def test_hand_turns_while_paused_reach_the_tracker(self):
        self.begin()
        self.sup.pause()
        self.sup.resume({"sheets": 3})
        self.assertTrue(wait(lambda: self.snap()["session"]["left"] == 222))
        self.assertEqual(self.cam.sheets[-1], 3)

    def test_no_book_holds_and_retries_the_same_sheets(self):
        self.begin()
        self.cam.script[:] = ["no_book"]
        self.sup.next_page()
        self.assertTrue(wait(lambda: self.snap()["session"]["attention"]))
        self.assertEqual(self.snap()["session"]["attention"]["kind"], "no_book")
        self.assertEqual(self.snap()["session"]["count"], None)   # no turn while it waits
        with self.assertRaises(Busy):
            self.sup.next_page()
        self.sup.answer("retry")
        self.assertTrue(wait(lambda: self.snap()["session"]["left"] == 218))
        self.assertEqual(self.cam.sheets[-2:], [1, 1])

    def test_extra_sheets_names_the_gap(self):
        self.begin()
        self.cam.script[:] = ["extra"]
        self.sup.next_page()
        self.assertTrue(wait(lambda: self.snap()["session"]["attention"]))
        self.assertIn("218 to 221", self.snap()["session"]["attention"]["body"])
        self.sup.answer("accept")
        self.assertIsNone(self.snap()["session"]["attention"])

    def test_unsure_readings_escalate(self):
        self.begin()
        self.cam.script[:] = ["unread", "suspect", "unread"]
        for n in range(3):
            self.assertTrue(wait(lambda: not self.sup.cycle_busy()))
            self.sup.next_page()
        self.assertTrue(wait(lambda: self.snap()["session"]["attention"]))
        self.assertEqual(self.snap()["session"]["attention"]["kind"], "unsure")

    def test_failed_turn_never_captures(self):
        self.begin()
        real = self.turner.start
        self.turner.start = lambda *a: (_ for _ in ()).throw(arm_host.LinkError("refused"))
        self.sup.next_page()
        self.assertTrue(wait(lambda: self.snap()["session"]["attention"]))
        self.assertTrue(wait(lambda: not self.sup.cycle_busy()))   # let any capture happen before checking
        self.turner.start = real
        self.assertEqual(self.snap()["session"]["attention"]["kind"], "turn_failed")
        self.assertEqual(self.cam.sheets, [0])

    def test_no_screen_watching_stops_a_turn(self):
        self.begin()
        self.sup.next_page()
        self.assertTrue(wait(lambda: self.link.status.get("state") == "run"))
        self.beat = False
        self.sup.client_timeout_s = 0.1
        self.assertTrue(wait(lambda: self.sup.latched, 3))

    def test_no_screen_watching_pauses_between_turns(self):
        self.begin()
        self.beat = False
        self.sup.client_timeout_s = 0.1
        self.assertTrue(wait(lambda: self.snap()["session"]["state"] == "paused", 3))

    def test_mega_restart_holds_the_session(self):
        self.begin()
        self.link.reboots += 1
        self.assertTrue(wait(lambda: self.snap()["session"]["attention"], 2))
        self.assertEqual(self.snap()["session"]["attention"]["kind"], "mega_reset")
        self.assertTrue(self.snap()["safety"]["doubt"])

    def test_first_sight_of_the_link_is_not_a_restart(self):
        self.sup.alive = False
        self.sup.seen_link, self.sup.seen_any_link = None, False
        self.begin()
        self.sup._watch_once()
        self.assertFalse(self.snap()["safety"]["doubt"])
        self.assertIsNone(self.snap()["session"]["attention"])

    def test_a_new_link_mid_session_is_a_restart(self):
        self.begin()
        self.assertTrue(wait(lambda: self.sup.seen_any_link, 3))
        self.sup.pause()
        old, self.link = self.link, arm_host.MegaLink(fake=True, log=self.lines.append)
        self.assertTrue(wait(lambda: self.snap()["safety"]["doubt"], 3))
        self.assertEqual(self.snap()["session"]["attention"]["kind"], "mega_reset")
        old.close()

    def test_start_needs_a_homed_arm_even_to_read_the_page(self):
        self.link.status = dict(self.link.status, homed="none")
        with self.assertRaises(Busy):
            self.sup.start({"first": 2})
        with self.assertRaises(Busy):       # checked before the camera reads the starting page
            self.sup.start({})
        self.assertEqual(self.sup.s["state"], "idle")


class ByHand(Rig):
    with_turn = False

    def test_next_page_only_captures(self):
        self.begin()
        self.assertEqual(self.snap()["session"]["mode"], "hand")
        self.sup.next_page()
        self.assertTrue(wait(lambda: self.snap()["session"]["left"] == 218))
        self.assertIsNone(self.turner.started_at)   # the arm never moved

    def test_timer_never_moves_anything(self):
        self.begin()
        self.sup.s["deadline"] = time.time() - 1
        time.sleep(0.6)
        self.assertEqual(self.snap()["session"]["left"], 216)


class Turn(Rig):
    """The staged page turn against the fake Mega."""

    def run_turn(self, **kw):
        self.turner.start(**kw)
        self.assertTrue(wait(lambda: not self.turner.running, 15))
        return self.turner.snapshot()

    def test_turn_touches_pumps_and_comes_to_rest(self):
        pumps = []
        real = self.link.pump
        self.link.pump = lambda on: (pumps.append(on), real(on))
        t = self.run_turn()
        self.assertTrue(t["finished"], t["error"])
        self.assertAlmostEqual(t["touch"][0], 118, delta=1.5)
        self.assertEqual(pumps, [True, False])
        self.assertTrue(wait(lambda: abs(self.link.status.get("theta", 0) - 80) < 0.01))
        self.assertEqual(self.link.status.get("pump"), "off")
        plan = dict((s["key"], s) for s in t["plan"])
        self.assertAlmostEqual(plan["bulge"]["to"][0], t["touch"][0] - 2, places=2)   # from the real touch

    def test_spine_arc_keeps_the_grip_on_a_circle(self):
        self.turner.set_params({"arc_sweep": True, "tool_r0": 100, "spine_x": 0, "spine_y": 40})
        sent = []
        real = self.link.move
        self.link.move = lambda t, r, feed=None, quiet=False: (sent.append((t, r)), real(t, r, feed, quiet))
        t = self.run_turn()
        self.assertTrue(t["finished"], t["error"])
        sweep = [s for s in t["plan"] if s["key"] == "sweep"][0]
        self.assertEqual(sweep["kind"], "path")
        self.assertGreaterEqual(len(sweep["path"]), 3)
        for q in sweep["path"]:
            self.assertIn(tuple(q), sent)
        p = self.turner.params
        dist = [math.hypot(x - p["spine_x"], y - p["spine_y"])
                for x, y in (page_turn.arm_xy(q[0], q[1], p["tool_r0"]) for q in sweep["path"])]
        self.assertLess(max(dist) - min(dist), 0.01)            # every waypoint on one circle
        self.assertAlmostEqual(sweep["path"][-1][0], p["release_theta"], places=2)

    def test_spine_arc_out_of_reach_is_refused_before_moving(self):
        self.turner.set_params({"arc_sweep": True, "tool_r0": 100, "spine_x": 0, "spine_y": -300})
        with self.assertRaises(page_turn.TurnError):
            self.turner.start()

    def test_find_spine_touches_the_right_page_and_sets_the_spine_height(self):
        # the fake right page lies along the theta = 118 ray: at x = -10 that is y = -10 tan(62 deg)
        self.turner.find_spine({"tool_r0": 100, "spine_x": -10, "spine_y": 50, "probe_r1": 40, "probe_r2": 90})
        self.assertTrue(wait(lambda: not self.turner.running, 30))
        res = self.turner.spine_result
        self.assertIsNone(res["error"], res["error"])
        self.assertEqual(len(res["touches"]), 2)
        self.assertAlmostEqual(res["touches"][0][0], 118, delta=1.5)
        self.assertEqual(self.turner.params["spine_x"], -10)                      # measured, kept
        self.assertAlmostEqual(self.turner.params["spine_y"], -10 * math.tan(math.radians(62)), delta=1.5)
        self.assertEqual(page_turn.load(self.turner.path)["spine_x"], self.turner.params["spine_x"])   # saved
        self.assertTrue(wait(lambda: abs(self.link.status.get("theta", 0) - 90) < 0.01))           # back at the lift pose
        self.assertFalse(self.turner.snapshot()["running"])

    def test_find_spine_with_no_page_lifts_off(self):
        self.turner.find_spine({"tool_r0": 100, "search_end_theta": 115})
        self.assertTrue(wait(lambda: not self.turner.running, 30))
        self.assertIn("no right page", self.turner.spine_result["error"])
        self.assertTrue(wait(lambda: abs(self.link.status.get("theta", 0) - 90) < 0.01))

    def test_no_touch_aborts_to_rest_with_the_pump_off(self):
        self.turner.set_params({"search_end_theta": 116})
        t = self.run_turn()
        self.assertFalse(t["finished"])
        self.assertIn("no page found", t["error"])
        self.assertTrue(t["aborted"])
        self.assertTrue(wait(lambda: abs(self.link.status.get("theta", 0) - 80) < 0.01))
        self.assertEqual(self.link.status.get("pump"), "off")

    def test_step_waits_before_each_stage(self):
        self.turner.start(step=True)
        self.assertTrue(wait(lambda: self.turner.waiting))
        self.assertEqual(self.turner.stage, "lift")
        time.sleep(0.3)
        self.assertNotEqual(self.link.status.get("theta"), 90)   # nothing moved yet
        self.turner.step()
        self.assertTrue(wait(lambda: self.turner.waiting and self.turner.stage == "approach"))
        self.assertTrue(wait(lambda: abs(self.link.status.get("theta", 0) - 90) < 0.01))
        self.turner.carry_on()
        self.assertTrue(wait(lambda: not self.turner.running, 15))
        self.assertTrue(self.turner.finished, self.turner.error)

    def test_stop_moves_nothing_more(self):
        self.turner.start(step=True)
        self.assertTrue(wait(lambda: self.turner.waiting))
        self.sup.estop("test")
        self.assertTrue(wait(lambda: not self.turner.running))
        self.assertFalse(self.turner.aborted)
        self.assertFalse(self.turner.finished)

    def test_turn_owns_the_arm(self):
        self.turner.start(step=True)
        self.assertTrue(wait(lambda: self.turner.waiting))
        time.sleep(arm_host_claim())
        with self.assertRaises(Busy):
            self.sup.gate()
        with self.assertRaises(Busy):
            self.sup.pump_gate()
        self.turner.abort()
        self.assertTrue(wait(lambda: not self.turner.running, 15))
        self.assertIn("aborted", self.turner.error)

    def test_park_goes_to_the_maxima_and_turns_the_motors_off(self):
        self.link.pump(True)
        self.turner.park()
        self.assertTrue(self.turner.running)              # owns the arm while parking
        self.assertTrue(wait(lambda: not self.turner.running, 15))
        self.assertTrue(self.turner.parked, self.turner.park_error)
        cfg = self.link.config
        self.assertTrue(wait(lambda: self.link.status.get("motors") == "none"))
        self.assertAlmostEqual(self.link.status.get("theta"), cfg["theta_max"], places=2)
        self.assertAlmostEqual(self.link.status.get("r"), cfg["r_max"], places=2)
        self.assertEqual(self.link.status.get("pump"), "off")
        self.assertFalse(self.turner.snapshot()["running"])  # the Turn view does not show a turn

    def test_park_swings_theta_with_r_in_then_puts_r_out(self):
        moves, real = [], self.turner._move
        self.turner._move = lambda lk, to, feed, now: (moves.append((list(now), list(to))), real(lk, to, feed, now))[1]
        self.turner.park()
        self.assertTrue(wait(lambda: not self.turner.running, 15))
        self.assertTrue(self.turner.parked, self.turner.park_error)
        out_r = self.turner.params["out_r"]
        for a, b in moves:
            if abs(b[0] - a[0]) > 0.001:                   # every θ move happens with r in
                self.assertLessEqual(max(a[1], b[1]), out_r + 0.01, (a, b))
        self.assertAlmostEqual(moves[-1][1][1], self.link.config["r_max"], places=2)

    def test_theta_slows_down_far_out_on_r(self):
        cfg = self.link.config
        self.assertEqual(page_turn.far_r_feed_cap(100, cfg["r_max"]), 100)
        self.assertEqual(page_turn.far_r_feed_cap(cfg["r_max"], cfg["r_max"]), page_turn.FAR_R_FEED_PCT)
        sent, orig = [], self.link.send
        self.link.send = lambda line, *a, **k: (sent.append(line), orig(line, *a, **k))[1]
        st = self.link.status
        self.link.move(st["theta"], cfg["r_max"], 100)      # r alone: full speed
        self.assertTrue(sent[-1].endswith("F 100"), sent[-1])
        self.assertTrue(wait(lambda: abs(self.link.status.get("r", 0) - cfg["r_max"]) < 0.01, 20))
        self.link.move(st["theta"] + 5, cfg["r_max"], 100)  # θ at r max: capped
        self.assertTrue(sent[-1].endswith("F %.0f" % page_turn.FAR_R_FEED_PCT), sent[-1])
        self.assertEqual(self.link.feed_setting, 100)       # the asked-for F is kept for the next move
        self.assertTrue(wait(lambda: abs(self.link.status.get("theta", 0) - st["theta"] - 5) < 0.01, 20))
        self.link.move(st["theta"] + 5, 100, None)           # r in: no θ, no cap
        self.assertTrue(sent[-1].endswith("F 100"), sent[-1])
        self.assertTrue(wait(lambda: abs(self.link.status.get("r", 0) - 100) < 0.01, 20))
        self.link.move(st["theta"], 100, None)               # θ close in: the asked-for F again
        self.assertTrue(sent[-1].endswith("F 100"), sent[-1])

    def test_search_goes_fast_to_near_the_last_touch(self):
        self.turner.set_params({"search_slow_deg": 3})     # the fake page is at θ 118
        p = self.turner.params
        self.turner.last_touch = (118, p["search_r"])
        moves, real = [], self.turner._move
        self.turner._move = lambda lk, to, feed, now: (moves.append((list(to), feed)), real(lk, to, feed, now))[1]
        now = self.turner._fast_search(self.link, p, [p["search_start_theta"], p["search_r"]])
        fast_to = 118 - 3
        self.assertEqual(moves, [([fast_to, p["search_r"]], p["search_speed"])])
        self.assertAlmostEqual(now[0], fast_to)
        moves.clear()
        self.turner.last_touch = (124, p["search_r"])       # the page came closer than last time
        self.turner._move(self.link, [p["search_start_theta"], p["search_r"]], 100, now)
        now = self.turner._fast_search(self.link, p, [p["search_start_theta"], p["search_r"]])
        self.assertEqual([m[0] for m in moves[1:]], [[121, p["search_r"]], [p["search_start_theta"], p["search_r"]]])
        moves.clear()
        self.turner.last_touch = (118, p["search_r"] + 30)   # touched at another r: no shortcut
        self.turner._fast_search(self.link, p, now)
        self.assertEqual(moves, [])

    def test_right_rest(self):
        self.turner.set_params({"rest_right": True, "right_rest_theta": 130, "right_rest_r": 150})
        stages = dict((s["key"], s) for s in page_turn.plan(self.turner.params))
        self.assertEqual(stages["rest_return"]["to"], [130, 150])
        self.turner.go_rest()
        self.assertTrue(wait(lambda: abs(self.link.status.get("theta", 0) - 130) < 0.01
                             and abs(self.link.status.get("r", 0) - 150) < 0.01, 20))
        self.turner.set_params({"rest_right": False})
        self.assertEqual(page_turn.rest_pose(self.turner.params),
                         [self.turner.params["rest_theta"], self.turner.params["rest_r"]])

    def test_one_axis_moves_alone(self):
        sent, orig = [], self.link.send
        self.link.send = lambda line, *a, **k: (sent.append(line), orig(line, *a, **k))[1]
        st = dict(self.link.status)
        self.link.move(None, st["r"] + 10, 100)
        self.assertTrue(sent[-1].startswith("R ") and "T " not in sent[-1], sent[-1])
        self.assertTrue(wait(lambda: abs(self.link.status.get("r", 0) - st["r"] - 10) < 0.01, 20))
        self.assertAlmostEqual(self.link.status.get("theta"), st["theta"], places=2)
        self.link.move(st["theta"] + 3, None)
        self.assertTrue(sent[-1].startswith("T ") and " R " not in sent[-1], sent[-1])
        self.assertTrue(wait(lambda: abs(self.link.status.get("theta", 0) - st["theta"] - 3) < 0.01, 20))
        self.assertAlmostEqual(self.link.status.get("r"), st["r"] + 10, places=2)
        with self.assertRaises(Exception):
            self.link.move(None, None)

    def test_profiles_save_load_and_delete(self):
        t = self.turner
        t.set_params({"use_in_session": True, "rest_r": 110})
        before = t.params["search_r"]
        self.assertEqual(t.save_profile("  Thick   book ", {"search_r": 70}), "Thick book")
        self.assertEqual(t.params["search_r"], before)        # saving a profile alone leaves the current settings
        t.set_params({"rest_r": 90, "search_r": 50, "use_in_session": False})
        params = t.load_profile("Thick book")
        self.assertEqual((params["rest_r"], params["search_r"]), (110, 70))
        self.assertFalse(params["use_in_session"], "a profile does not switch session turns on or off")
        self.assertEqual(page_turn.load(t.path)["rest_r"], 110)  # loaded = saved as current
        snap = t.snapshot()
        self.assertEqual((snap["profiles"], snap["profile"]), (["Thick book"], "Thick book"))
        again = page_turn.TurnRunner(lambda: self.link, self.lines.append, t.path)
        self.assertIn("Thick book", again.profiles())           # kept on disk
        with self.assertRaises(page_turn.TurnError):
            t.save_profile("   ")
        with self.assertRaises(page_turn.TurnError):
            t.load_profile("nope")
        t.delete_profile("Thick book")
        self.assertEqual(t.snapshot()["profiles"], [])

    def test_stop_while_parking_leaves_the_motors_on(self):
        self.turner.park()
        self.sup.estop("test")
        self.assertTrue(wait(lambda: not self.turner.running))
        self.assertFalse(self.turner.parked)
        self.assertEqual(self.turner.park_error, "stopped")
        self.assertTrue(wait(lambda: self.link.status.get("motors") == "theta,r"))

    def test_pump_on_needs_the_stop_released(self):
        self.sup.pump_gate()
        self.sup.estop("test")
        with self.assertRaises(Busy):
            self.sup.pump_gate()

    def test_bad_settings_are_named_before_anything_moves(self):
        self.turner.set_params({"release_theta": 115})
        with self.assertRaises(page_turn.TurnError):
            self.turner.start()
        self.turner.set_params({"release_theta": 108, "search_end_theta": 150})
        with self.assertRaises(page_turn.TurnError):
            self.turner.start()
        with self.assertRaises(page_turn.TurnError):
            self.turner.set_params({"search_speed": 0})


class Screens(unittest.TestCase):
    """The HTTP rules for the console and the view-only display."""

    def setUp(self):
        self.camsrv = fake_cam.serve("127.0.0.1", 0)
        threading.Thread(target=self.camsrv.serve_forever, daemon=True).start()
        self.state = arm_host.UIState(None, True, "http://127.0.0.1:%d" % self.camsrv.server_address[1])
        self.state.connect()
        arm_host.Handler.state = self.state
        self.servers = arm_host.make_servers("127.0.0.1", 0, lambda m: None)
        threading.Thread(target=self.servers[0].serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.servers[0].server_address[1]

    def tearDown(self):
        self.servers[0].shutdown()
        self.state.sup.alive = False
        self.state.disconnect()
        self.camsrv.shutdown()

    def call(self, path, body=None, client=None):
        import urllib.error
        import urllib.request
        data = None if body is None else b"{}"
        req = urllib.request.Request(self.base + path, data=data, headers={"X-Client": client} if client else {})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    def test_display_does_not_count_as_watching(self):
        sup = self.state.sup
        sup.last_client = 0.0
        self.assertEqual(self.call("/api/state?client=display"), 200)
        self.assertEqual(sup.last_client, 0.0)
        self.call("/api/state?client=console")
        self.assertGreater(sup.last_client, 0.0)

    def test_display_cannot_send_anything(self):
        for path in ("/api/stop", "/api/release", "/api/session/next", "/api/goto"):
            self.assertEqual(self.call(path, {}, "display"), 403, path)
        self.assertFalse(self.state.sup.latched)

    def test_console_can_stop(self):
        self.assertEqual(self.call("/api/stop", {}, "console"), 200)
        self.assertTrue(self.state.sup.latched)

    def test_camera_found_on_its_second_address(self):
        port = self.camsrv.server_address[1]
        cam = CamClient("http://127.0.0.1:1,http://127.0.0.1:%d" % port)
        self.assertTrue(cam.ok())
        self.assertEqual(cam.base, "http://127.0.0.1:%d" % port)

    def test_missing_address_is_skipped(self):
        servers = arm_host.make_servers("127.0.0.1,192.0.2.99", 0, lambda m: None)
        self.assertEqual(len(servers), 1)
        servers[0].server_close()


class Reconnect(unittest.TestCase):
    """The Mega drops off USB (a brown-out): the app finds it again by itself."""

    def setUp(self):
        self.state = arm_host.UIState(None, True, "http://127.0.0.1:1", reconnect_period=0.1)
        self.state.log = lambda text: None
        self.state.connect()
        self.state.start_reconnect_watch()

    def tearDown(self):
        self.state.disconnect(by_user=True)

    def test_a_lost_link_comes_back_by_itself(self):
        old = self.state.link
        old.alive = False                                   # as the reader does when the port vanishes
        self.assertTrue(wait(lambda: self.state.link is not old and self.state.link is not None
                             and self.state.link.alive, 5))
        self.assertEqual(self.state.link.status.get("homed", "none"), "none")   # a new Mega: home again

    def test_disconnect_pressed_stays_disconnected(self):
        self.state.disconnect(by_user=True)
        time.sleep(0.5)
        self.assertIsNone(self.state.link)

    def test_connect_after_disconnect_watches_again(self):
        self.state.disconnect(by_user=True)
        self.state.connect()
        old = self.state.link
        old.alive = False
        self.assertTrue(wait(lambda: self.state.link is not old and self.state.link is not None, 5))


if __name__ == "__main__":
    unittest.main(verbosity=1)
