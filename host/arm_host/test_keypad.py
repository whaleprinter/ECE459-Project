#!/usr/bin/env python3
"""The number pad and the display on the machine, against the fake Mega and
fake camera.

  python3 test_keypad.py

Nothing here touches hardware. Python 3.6, standard library.
"""
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

import arm_host
import fake_cam
import keypad
import keypad_ui
import page_turn


def wait(cond, seconds=8.0):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


class Rig(unittest.TestCase):
    def setUp(self):
        self.cam = fake_cam.Cam()
        self.cam.capture_s = 0.05
        self.camsrv = fake_cam.serve("127.0.0.1", 0, cam=self.cam)
        threading.Thread(target=self.camsrv.serve_forever, daemon=True).start()
        self.ui = arm_host.UIState(None, True, "http://127.0.0.1:%d" % self.camsrv.server_address[1])
        self.ui.log = lambda m: None
        self.ui.connect()
        self.ui.sup.settle_s = 0.05
        # hand mode, whatever turn_params.json next to the app says, and any save goes to a scratch file
        self.ui.turner.path = os.path.join(tempfile.mkdtemp(), "turn_params.json")
        self.ui.turner.params = dict(self.ui.turner.params, use_in_session=False)
        self.ui.link.tune({"theta_speed": 300, "theta_start": 300, "r_speed": 300, "r_start": 300})
        self.ui.link.set_homed(10.0, 4.0)
        self.assertTrue(wait(lambda: self.ui.link.status.get("homed") == "theta,r"))
        self.kp = self.ui.keypad
        self.sup = self.ui.sup
        self.sup.save_dir = tempfile.mkdtemp()     # saved PDFs go to a scratch folder

    def tearDown(self):
        self.kp.alive = False
        self.sup.alive = False
        self.ui.link.close()
        self.camsrv.shutdown()

    def press(self, *keys):
        for k in keys:
            self.kp.handle(k, "down")
            self.kp.handle(k, "up")

    def hold(self, key, seconds):
        """Hold a key for this long, without waiting: the hold is backdated."""
        meaning = keypad_ui.KEYS[key]
        self.kp.handle(key, "down")
        since, fired = self.kp.held[meaning]
        self.kp.held[meaning] = (since - seconds, fired)
        self.kp.tick()
        self.kp.handle(key, "up")

    def start_session(self, first=216):
        """The flow on the keypad: Enter (settings), Enter (type), the page, Enter (save), Enter (start)."""
        self.press("KPENTER")                    # opens the settings, on Starting page
        self.assertEqual(self.kp.screen, "setup")
        self.press("KPENTER", *["KP" + d for d in str(first)])
        self.press("KPENTER")                    # saves; the cursor moves to Start the session
        self.assertEqual(self.kp.draft["first"], first)
        self.press("KPENTER")                    # starts
        self.assertTrue(wait(lambda: self.sup.s["state"] == "running" and not self.sup.cycle_busy()))


class Stop(Rig):
    def test_stop_from_every_screen(self):
        for screen in keypad_ui.SCREENS:
            self.kp.screen = screen
            self.press("KP0")
            self.assertTrue(self.sup.latched, screen)
            self.sup.release()

    def test_stop_works_in_either_num_lock_state(self):
        self.press("INSERT")
        self.assertTrue(self.sup.latched)

    def test_release_needs_a_two_second_hold(self):
        self.press("KP0")
        self.press("KPDOT")
        self.kp.tick()
        self.assertTrue(self.sup.latched, "a tap must not release")
        self.hold("KPDOT", 1.5)
        self.assertTrue(self.sup.latched, "1.5 s must not release")
        self.hold("KPDOT", 2.1)
        self.assertFalse(self.sup.latched)

    def test_actions_are_refused_while_stopped(self):
        self.start_session()
        self.press("KP0")
        before = list(self.cam.sheets)
        self.press("KPPLUS", "KPENTER")
        time.sleep(0.3)
        self.assertEqual(self.cam.sheets, before)
        self.assertIn("RELEASE", self.kp.snapshot()["toast"])

    def test_position_check_after_a_stop_mid_move(self):
        self.ui.link.move(100, 4, 5)                # slow, so it is still moving at the stop
        self.assertTrue(wait(lambda: self.ui.link.status.get("state") == "run"))
        self.press("KP0")
        self.assertTrue(wait(lambda: self.ui.link.status.get("state") == "idle", 3))
        self.hold("KPDOT", 2.1)
        self.assertTrue(self.sup.doubt)
        self.press("KPPLUS")
        self.assertTrue(self.sup.doubt, "only OK answers the position check")
        self.press("KP5")
        self.assertFalse(self.sup.doubt)


class Session(Rig):
    def test_start_from_the_keypad(self):
        self.kp.draft["first"] = 1
        self.press("KPENTER")
        self.assertEqual(self.kp.screen, "setup")
        self.press("KP6", "KP6", "KP4")            # starting page 1 -> 2
        self.assertEqual(self.kp.draft["first"], 2)
        self.kp.handle("KP6", "down")              # the press adds 1, then held a while: tens
        self.kp.arrow_down["right"] = time.time() - 1.5
        self.kp.handle("KP6", "repeat")
        self.kp.handle("KP6", "up")
        self.assertEqual(self.kp.draft["first"], 13)
        self.kp.cursor = [r["key"] for r in self.kp.fields()].index("start")
        self.press("KPENTER")
        self.assertTrue(wait(lambda: self.sup.s["state"] == "running"))
        self.assertEqual(self.sup.s["first"], 13)
        self.assertEqual(self.kp.screen, "home")

    def test_start_row_and_ok_start_too(self):
        self.press("KP9", "KP5")                  # menu, Session settings
        self.assertEqual(self.kp.screen, "setup")
        rows = self.kp.fields()
        for _ in range(len(rows) - 1):
            self.press("KP2")
        self.assertEqual(rows[self.kp.cursor]["key"], "start")
        self.press("KP5")
        self.assertTrue(wait(lambda: self.sup.s["state"] == "running"))

    def test_next_pause_resume_finish(self):
        self.start_session()
        self.press("KPPLUS")
        self.assertTrue(wait(lambda: self.sup.s["left"] == 218 and not self.sup.cycle_busy()))
        self.press("KPENTER")
        self.assertTrue(wait(lambda: self.sup.s["state"] == "paused"))
        self.press("KPENTER")
        self.assertEqual(self.sup.s["state"], "running")
        self.press("KPASTERISK")
        self.kp.tick()
        self.assertEqual(self.sup.s["state"], "running", "a tap must not finish")
        self.hold("KPASTERISK", 2.1)
        self.assertEqual(self.sup.s["state"], "finished")

    def test_hand_sheets_on_resume(self):
        self.start_session()
        self.press("KPENTER")                      # pause
        self.assertTrue(wait(lambda: self.sup.s["state"] == "paused"))
        self.press("KP9", "KP5")                   # menu, settings
        rows = self.kp.fields()
        self.kp.cursor = [r["key"] for r in rows].index("hand")
        self.press("KPENTER", "KP2", "KPENTER")    # type 2; the cursor moves to Resume
        self.press("KPENTER")                      # resume
        self.assertTrue(wait(lambda: self.sup.s["left"] == 220 and not self.sup.cycle_busy()))
        self.assertEqual(self.cam.sheets[-1], 2)

    def test_timer_key(self):
        self.start_session()
        self.press("KPMINUS")
        self.assertFalse(self.sup.s["timer_on"])
        self.assertIn("off", self.kp.snapshot()["toast"])
        self.press("KPMINUS")
        self.assertTrue(self.sup.s["timer_on"])

    def test_answer_a_question(self):
        self.start_session()
        self.cam.script[:] = ["no_book"]
        self.press("KPPLUS")
        self.assertTrue(wait(lambda: self.sup.s["attention"]))
        self.press("KPPLUS")                       # anything else is refused while it asks
        self.assertIn("Answer", self.kp.snapshot()["toast"])
        self.press("KP2")                          # down to "Hold here"
        self.assertEqual(self.kp.answer, 1)
        self.press("KP8", "KP5")                   # back up to "Capture again", OK
        self.assertTrue(wait(lambda: self.sup.s["left"] == 218 and not self.sup.cycle_busy()))
        self.assertIsNone(self.sup.s["attention"])


class Screens(Rig):
    def test_menu_and_back(self):
        self.press("KP9")
        self.assertEqual(self.kp.screen, "menu")
        self.press("KP2", "KP5")
        self.assertEqual(self.kp.screen, keypad_ui.MENU[1][0])
        self.press("KP7")
        self.assertEqual(self.kp.screen, "menu")
        self.press("KP7")
        self.assertEqual(self.kp.screen, "home")

    def test_arrow_codes_from_num_lock_off(self):
        self.press("PAGEUP", "DOWN")
        self.assertEqual((self.kp.screen, self.kp.cursor), ("menu", 1))

    def test_camera_and_turns_toggle(self):
        self.press("KP1")
        self.assertEqual(self.kp.screen, "camera")
        self.press("KP1")
        self.assertEqual(self.kp.screen, "home")
        self.press("KP3")
        self.assertEqual(self.kp.screen, "turns")

    def test_key_test_does_nothing_but_show(self):
        self.start_session()
        self.kp.screen = "keytest"
        self.press("KPPLUS")
        time.sleep(0.2)
        self.assertEqual(self.sup.s["left"], 216, "keys must not act in the key test")
        self.assertEqual(self.kp.snapshot()["keytest"]["label"], "NEXT PAGE")
        self.press("KP0")
        self.assertTrue(self.sup.latched, "STOP still stops in the key test")

    def test_unknown_key_says_so(self):
        self.press("CALC")
        self.assertIn("CALC", self.kp.snapshot()["toast"])

    def test_display_settings(self):
        self.kp.screen = "display"
        self.press("KP6")
        self.assertEqual(self.kp.theme, "dark")
        self.press("KP2", "KP5")
        self.assertTrue(self.kp.camera_home)

    def test_help_opens_and_closes(self):
        self.press("KPSLASH")
        self.assertTrue(self.kp.snapshot()["help"])
        self.press("KP7")
        self.assertFalse(self.kp.snapshot()["help"])
        self.assertEqual(self.kp.screen, "home", "the key that closes help does nothing else")

    def test_every_legend_key_has_a_job_but_numlock(self):
        for key, label, _ in keypad_ui.LEGEND:
            if key == "NumLock":
                continue
            self.assertTrue(label, key)

    def test_hints_change_with_the_state(self):
        self.assertIn(("Enter", "Start"), self.kp.snapshot()["hints"])
        self.start_session()
        self.assertIn(("+", "Turn page"), self.kp.snapshot()["hints"])
        self.press("KP0")
        self.assertEqual(self.kp.snapshot()["hints"], [(".", "Hold: release the stop")])


class Machine(Rig):
    def row(self, key):
        self.kp.screen = "machine"
        self.kp.cursor = [r["key"] for r in self.kp.machine_rows()].index(key)

    def test_moves_need_ok_twice(self):
        self.ui.link.set_motors(False)             # un-homes both axes
        self.assertTrue(wait(lambda: self.ui.link.status.get("homed") == "none"))
        self.row("home_all")
        self.press("KP5")
        time.sleep(0.3)
        self.assertEqual(self.ui.link.status.get("homed"), "none", "one OK must not move the arm")
        self.assertIn("again", self.kp.snapshot()["toast"])
        self.press("KP5")
        self.assertTrue(wait(lambda: self.ui.link.status.get("homed") == "theta,r", 15), "homed from motors off")
        self.assertTrue(wait(lambda: "done" in self.kp.snapshot()["toast"]))

    def test_another_key_cancels_the_second_ok(self):
        self.ui.link.set_motors(False)
        self.row("home_all")
        self.press("KP5", "KP2", "KP8", "KP5")     # OK, move away and back, OK: that's a first OK again
        time.sleep(0.3)
        self.assertIsNone(self.kp.job)
        self.assertEqual(self.ui.link.status.get("homed"), "none")

    def test_second_ok_too_late(self):
        self.row("rest")
        self.press("KP5")
        self.kp.confirm = (self.kp.confirm[0], time.time() - 5)
        self.press("KP5")
        self.assertIsNone(self.kp.job)

    def test_refused_while_a_session_runs(self):
        self.start_session()
        self.row("home_all")
        self.press("KP5", "KP5")
        self.assertTrue(wait(lambda: "session" in self.kp.snapshot()["toast"].lower()))
        self.assertEqual(self.sup.s["state"], "running")

    def test_refused_while_stopped(self):
        self.press("KP0")
        self.kp.screen = "machine"
        self.press("KP5", "KP5")
        self.assertIsNone(self.kp.job)
        self.assertIn("RELEASE", self.kp.snapshot()["toast"])

    def test_motors_off_needs_ok_twice(self):
        self.row("motors_off")
        self.press("KP5")
        time.sleep(0.3)
        self.assertEqual(self.ui.link.status.get("motors"), "theta,r")
        self.press("KP5")
        self.assertTrue(wait(lambda: self.ui.link.status.get("motors") == "none"))
        self.assertEqual(self.kp.machine_rows()[5]["key"], "motors_on")

    def test_stop_stops_homing(self):
        self.ui.link.set_motors(False)
        self.row("home_all")
        self.press("KP5", "KP5")
        self.assertTrue(wait(lambda: self.ui.link.status.get("state") == "homing", 5))
        self.press("KP0")
        self.assertTrue(self.sup.latched)
        self.assertTrue(wait(lambda: not self.kp.job.is_alive(), 10))
        self.assertNotEqual(self.ui.link.status.get("homed"), "theta,r")


class TurnOnce(Rig):
    def setUp(self):
        super().setUp()
        from test_supervisor import FAST_TURN
        # set, not saved: turn_params.json next to the app stays as it is
        self.ui.turner.params = dict(self.ui.turner.params, use_in_session=False, **FAST_TURN)

    def test_one_press_turns_the_page(self):
        self.press("KPPLUS")
        self.assertTrue(wait(lambda: self.ui.turner.finished, 30), self.kp.snapshot()["toast"])
        self.assertTrue(wait(lambda: "Turn one page: done" in self.kp.snapshot()["toast"]))
        self.assertEqual(self.cam.sheets, [], "no session: nothing is captured")

    def test_a_second_press_while_turning_does_not_start_another(self):
        self.press("KPPLUS")
        self.assertTrue(wait(lambda: self.ui.turner.running, 5))
        first = self.kp.job
        self.press("KPPLUS")
        self.assertIs(self.kp.job, first)
        self.assertIn("busy", self.kp.snapshot()["toast"].lower())

    def test_stop_stops_the_turn(self):
        self.press("KPPLUS")
        self.assertTrue(wait(lambda: self.ui.turner.running, 5))
        self.press("KP0")
        self.assertTrue(self.sup.latched)
        self.assertTrue(wait(lambda: not self.kp.job.is_alive(), 15))
        self.assertFalse(self.ui.turner.finished)
        self.assertIn("stopped", self.kp.snapshot()["toast"].lower())


class TurnStep(TurnOnce):
    def open(self):
        self.kp._go("turnstep")

    def rows(self):
        return [r["key"] for r in self.kp.turn_rows()]

    def test_start_needs_two_oks_then_waits_each_stage(self):
        self.open()
        self.press("KP5")
        time.sleep(0.3)
        self.assertFalse(self.ui.turner.running, "one OK must not move the arm")
        self.press("KP5")
        t = self.ui.turner
        self.assertTrue(wait(lambda: t.waiting and t.stage == "lift", 5))
        self.assertEqual(self.rows(), ["tnext", "tcarry", "tabort"])
        self.press("KP5")                          # run the lift
        self.assertTrue(wait(lambda: t.waiting and t.stage == "approach", 10))
        stages = self.kp.snapshot()["turnstep"]["stages"]
        self.assertEqual((stages[0]["state"], stages[1]["state"]), ("done", "next"))
        self.press("KP2", "KP5")                   # run the rest
        self.assertTrue(wait(lambda: t.finished, 30), t.error)

    def test_abort_goes_back_to_rest(self):
        self.open()
        self.press("KP5", "KP5")
        t = self.ui.turner
        self.assertTrue(wait(lambda: t.waiting, 5))
        self.press("KP2", "KP2", "KP5")            # Abort
        self.assertTrue(wait(lambda: not t.running, 15))
        self.assertFalse(t.finished)
        self.assertEqual(t.error, "aborted")

    def test_change_a_setting(self):
        self.open()
        self.kp.cursor = self.rows().index("lift_speed")
        before = self.ui.turner.params["lift_speed"]
        self.press("KP6")
        self.assertEqual(self.ui.turner.params["lift_speed"], before + 5)
        with open(self.ui.turner.path) as f:
            self.assertEqual(json.load(f)["lift_speed"], before + 5, "saved")
        self.kp.cursor = self.rows().index("lift_speed")
        for _ in range(40):
            self.press("KP6")
        self.assertEqual(self.ui.turner.params["lift_speed"], 100, "kept within its limit")
        self.kp.cursor = self.rows().index("arc_sweep")
        was = self.ui.turner.params["arc_sweep"]
        self.press("KP5")
        self.assertEqual(self.ui.turner.params["arc_sweep"], not was)

    def test_nothing_starts_while_stopped(self):
        self.press("KP0")
        self.open()
        self.press("KP5", "KP5")
        time.sleep(0.3)
        self.assertFalse(self.ui.turner.running)

    def test_stop_stops_a_stepped_turn(self):
        self.open()
        self.press("KP5", "KP5")
        t = self.ui.turner
        self.assertTrue(wait(lambda: t.waiting, 5))
        self.press("KP5")
        self.press("KP0")
        self.assertTrue(wait(lambda: not t.running, 10))
        self.assertFalse(t.finished)
        self.assertTrue(self.sup.latched)


class Park(TurnOnce):
    def park_via_keypad(self):
        self.kp._go("machine")
        self.kp.cursor = [r["key"] for r in self.kp.machine_rows()].index("park")
        self.press("KP5", "KP5")
        self.assertTrue(wait(lambda: self.kp.job and not self.kp.job.is_alive(), 30))

    def test_park_turns_both_motors_off(self):
        self.park_via_keypad()
        self.assertTrue(wait(lambda: self.ui.link.status.get("motors") == "none"))
        self.assertIn("Park, then motors off: done", self.kp.snapshot()["toast"])

    def test_theta_max_switch_on_the_way_still_parks(self):
        """The switch trips before theta max: that is the end of the sweep, so motors off anyway."""
        t, link = self.ui.turner, self.ui.link
        real = t._move

        def move(lk, to, feed, now):
            if t.parking == "park_theta":
                link.alarm = "theta_max"        # as the Mega reports ALARM limit theta_max
                raise page_turn.TurnError("limit switch alarm: theta_max")
            return real(lk, to, feed, now)
        t._move = move
        sent = []
        orig_send = link.send
        link.send = lambda line, *a, **k: (sent.append(line), orig_send(line, *a, **k))[1]
        self.park_via_keypad()
        self.assertIn("CLEAR", sent, "the alarm is cleared so homing works next time")
        self.assertTrue(wait(lambda: link.status.get("motors") == "none"))
        self.assertTrue(t.parked)
        self.assertIn("Sweep max", self.kp.snapshot()["toast"])

    def test_other_failures_keep_the_motors_on(self):
        t, link = self.ui.turner, self.ui.link

        def move(lk, to, feed, now):
            raise page_turn.TurnError("the arm did not finish the move in time")
        t._move = move
        self.park_via_keypad()
        self.assertEqual(link.status.get("motors"), "theta,r", "no dropping the arm on an unknown failure")
        self.assertIn("Park:", self.kp.snapshot()["toast"])


class Typing(Rig):
    def on(self, key):
        self.kp._go("setup")
        self.kp.cursor = [r["key"] for r in self.kp.fields()].index(key)

    def test_type_the_starting_page(self):
        self.on("first")
        self.press("KPENTER")
        self.assertIsNotNone(self.kp.entry)
        self.press("KP2", "KP1", "KP6")
        self.assertEqual(self.kp.entry["buf"], "216")
        self.press("KPENTER")
        self.assertIsNone(self.kp.entry)
        self.assertEqual(self.kp.draft["first"], 216)
        rows = [r["key"] for r in self.kp.fields()]
        self.assertEqual(rows[self.kp.cursor], "start", "the next Enter starts the session")
        self.press("KP2")                          # the keypad is back to normal: 2 is down again
        self.assertEqual(self.kp.cursor, (rows.index("start") + 1) % len(rows))

    def test_zero_is_a_digit_while_typing(self):
        self.on("first")
        self.press("KPENTER", "KP1", "KP0", "KP0", "KPENTER")
        self.assertFalse(self.sup.latched)
        self.assertEqual(self.kp.draft["first"], 100)
        self.press("KP0")                          # and STOP again afterwards
        self.assertTrue(self.sup.latched)

    def test_ok_starts_typing_too_and_star_cancels(self):
        self.on("last")
        self.press("KP5", "KP4", "KP2", "KPASTERISK")
        self.assertIsNone(self.kp.entry)
        self.assertEqual(self.kp.draft["last"], 0, "cancel keeps the old value")
        self.assertIn("kept", self.kp.snapshot()["toast"])

    def test_slash_deletes(self):
        self.on("first")
        self.press("KPENTER", "KP1", "KP2", "KPSLASH", "KP3", "KPENTER")
        self.assertEqual(self.kp.draft["first"], 13)

    def test_out_of_range_is_refused(self):
        self.on("sheets")
        self.press("KPENTER", "KP9", "KPENTER")
        self.assertIsNotNone(self.kp.entry, "stays in number mode to type it again")
        self.assertIn("1 to 5", self.kp.snapshot()["toast"])
        self.press("KP3", "KPENTER")
        self.assertEqual(self.kp.draft["sheets"], 3)

    def test_movement_ends_number_mode_and_zero_stops(self):
        """The key itself checks, not only the 10-a-second tick: with the tick off, 0 must still stop."""
        self.kp.alive = False
        time.sleep(0.25)                           # the tick thread has ended
        self.on("first")
        self.press("KPENTER", "KP4")
        self.ui.link.move(100, 4, 5)
        self.assertTrue(wait(lambda: self.ui.link.status.get("state") == "run"))
        self.press("KP0")
        self.assertIsNone(self.kp.entry)
        self.assertTrue(self.sup.latched, "0 stopped the arm")

    def test_movement_ends_number_mode_without_a_key(self):
        self.on("first")
        self.press("KPENTER")
        self.ui.link.move(100, 4, 5)
        self.assertTrue(wait(lambda: self.kp.entry is None, 3))
        self.assertIn("STOP again", self.kp.snapshot()["toast"])

    def test_no_typing_while_moving(self):
        self.ui.link.move(100, 4, 5)
        self.assertTrue(wait(lambda: self.ui.link.status.get("state") == "run"))
        self.on("first")
        self.press("KPENTER")
        self.assertIsNone(self.kp.entry)

    def test_turn_setting_with_point_and_minus(self):
        self.kp._go("turnstep")
        self.kp.cursor = [r["key"] for r in self.kp.turn_rows()].index("bulge_dtheta")
        self.press("KPENTER", "KPMINUS", "KP2", "KPDOT", "KP5", "KPENTER")
        self.assertEqual(self.ui.turner.params["bulge_dtheta"], -2.5)

    def test_turns_setting(self):
        self.on("turns")
        was = self.ui.turner.enabled()
        self.press("KP6")
        self.assertEqual(self.ui.turner.enabled(), not was)
        self.assertEqual(self.sup.mode(), "arm" if not was else "hand")


class Looking(Rig):
    def test_switch_test_counts_and_clears(self):
        self.ui.link.switch_test["theta_min"].update(presses=2, releases=2)
        self.kp.screen = "switches"
        rows = self.kp.snapshot()["switches"]["rows"]
        self.assertTrue(rows[0]["pass"])
        self.press("KP5")
        self.assertFalse(self.kp.snapshot()["switches"]["rows"][0]["pass"])
        self.assertEqual([r["label"] for r in rows], ["θ min", "θ max", "r min", "Touch (boom)"])

    def test_diagnostics(self):
        self.kp.screen = "diag"
        diag = self.kp.snapshot()["diag"]
        names = [(sec, k) for sec, k, _ in diag]
        for want in [("Mega", "Link"), ("Mega", "Homed"), ("Camera", "Camera"), ("Keypad", "Keypad"), ("Jetson", "Disk free")]:
            self.assertIn(want, names)
        self.press("KP2")
        self.assertEqual(self.kp.cursor, min(8, len(diag) - 1))
        self.press("KP8")
        self.assertEqual(self.kp.cursor, 0)


class Watching(Rig):
    def test_heartbeat_counts_as_watching(self):
        self.sup.last_client = 0.0
        self.kp.handle("", "heartbeat")
        self.assertGreater(self.sup.last_client, 0.0)
        self.assertTrue(self.kp.snapshot()["connected"])

    def test_no_heartbeat_means_not_connected(self):
        self.kp.seen = time.time() - 10
        self.assertFalse(self.kp.snapshot()["connected"])


class Http(Rig):
    def setUp(self):
        super().setUp()
        arm_host.Handler.state = self.ui
        self.servers = arm_host.make_servers("127.0.0.1", 0, lambda m: None)
        threading.Thread(target=self.servers[0].serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.servers[0].server_address[1]

    def tearDown(self):
        self.servers[0].shutdown()
        super().tearDown()

    def call(self, path, body=None, client=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, headers={"X-Client": client} if client else {})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, None

    def test_save_pdf_endpoint(self):
        self.start_session()
        self.sup.finish()
        code, out = self.call("/api/save_pdf", {"session": "fake"}, "main")
        self.assertEqual(code, 200)
        self.assertEqual(out["path"], os.path.join(self.sup.save_dir, "fake-2.pdf"))
        self.assertEqual(self.call("/api/save_pdf", {"session": "fake"}, "console")[0], 403)
        self.cam.pdf = None
        self.assertEqual(self.call("/api/save_pdf", {"session": "fake"}, "main")[0], 409)

    def test_turn_page_with_no_session(self):
        from test_supervisor import FAST_TURN
        self.ui.turner.params = dict(self.ui.turner.params, **FAST_TURN)
        self.assertEqual(self.call("/api/turn_page", {}, "main")[0], 200)
        self.assertTrue(wait(lambda: self.ui.turner.finished, 30))
        self.assertEqual(self.cam.sheets, [])

    def test_turn_page_in_a_hand_session_turns_by_arm_then_captures(self):
        from test_supervisor import FAST_TURN
        self.ui.turner.params = dict(self.ui.turner.params, use_in_session=False, **FAST_TURN)
        self.start_session()
        self.assertEqual(self.sup.mode(), "hand")
        self.assertEqual(self.call("/api/turn_page", {}, "console")[0], 200)
        self.assertTrue(wait(lambda: self.sup.s["left"] == 218 and not self.sup.cycle_busy(), 30))
        self.assertTrue(self.ui.turner.finished, "the arm turned it")
        self.assertEqual(self.cam.sheets, [0, 1])

    def test_turn_page_refused_while_paused(self):
        self.start_session()
        self.sup.pause()
        self.assertEqual(self.call("/api/turn_page", {}, "main")[0], 409)

    def test_keys_over_http(self):
        self.assertEqual(self.call("/api/key", {"key": "KP0", "event": "down"}, "keypad")[0], 200)
        self.assertTrue(self.sup.latched)

    def test_keypad_sends_only_keys(self):
        self.assertEqual(self.call("/api/stop", {}, "keypad")[0], 403)
        self.assertEqual(self.call("/api/goto", {"theta": 20, "r": 0}, "keypad")[0], 403)

    def test_only_the_keypad_sends_keys(self):
        for client in ("main", "console", "display"):
            self.assertEqual(self.call("/api/key", {"key": "KP0", "event": "down"}, client)[0], 403, client)
        self.assertFalse(self.sup.latched)

    def test_panel_page_and_state(self):
        code, _ = self.call("/api/state?client=display")
        self.assertEqual(code, 200)
        with urllib.request.urlopen(self.base + "/panel", timeout=5) as r:
            self.assertIn(b"panel.js", r.read())
        _, st = self.call("/api/state?client=display")
        self.assertIn("keypad", st)
        self.assertEqual(st["keypad"]["screen"], "home")


class Reader(unittest.TestCase):
    """keypad.py: raw Linux input events in, keys out."""

    def test_decode(self):
        ev = keypad.EVENT
        buf = (ev.pack(0, 0, 4, 4, 458850) + ev.pack(0, 0, keypad.EV_KEY, 82, 1) + ev.pack(0, 0, 0, 0, 0) +
               ev.pack(0, 0, keypad.EV_KEY, 82, 2) + ev.pack(0, 0, keypad.EV_KEY, 82, 0) +
               ev.pack(0, 0, keypad.EV_KEY, 999, 1))
        self.assertEqual(keypad.decode(buf), [("KP0", "down"), ("KP0", "repeat"), ("KP0", "up"), ("KEY_999", "down")])
        self.assertEqual(keypad.decode(buf[:10]), [])

    def test_every_mapped_key_has_a_code(self):
        names = set(keypad.NAMES.values())
        for key in keypad_ui.KEYS:
            self.assertIn(key, names, key)

    def test_from_device_to_app(self):
        """Events written into a pipe come out at an app as keys."""
        got = []

        class Handler(arm_host.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode())
                got.append((self.headers.get("X-Client"), body["key"], body["event"]))
                self.send_response(200)
                self.end_headers()

        srv = arm_host.ThreadingServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        fifo = os.path.join(tempfile.mkdtemp(), "event0")
        os.mkfifo(fifo)
        args = type("A", (), {"app": "http://127.0.0.1:%d" % srv.server_address[1], "match": "", "device": fifo,
                              "no_grab": True, "verbose": False})()
        threading.Thread(target=keypad.run, args=(args, lambda m: None), daemon=True).start()
        with open(fifo, "wb", buffering=0) as w:
            ev = keypad.EVENT
            w.write(ev.pack(0, 0, keypad.EV_KEY, 78, 1) + ev.pack(0, 0, keypad.EV_KEY, 78, 0) +
                    ev.pack(0, 0, keypad.EV_KEY, 69, 1))          # NumLock is swallowed
            self.assertTrue(wait(lambda: ("keypad", "KPPLUS", "up") in got, 5))
        keys = [g for g in got if g[2] != "heartbeat"]
        self.assertEqual(keys, [("keypad", "KPPLUS", "down"), ("keypad", "KPPLUS", "up")])
        self.assertIn(("keypad", "", "heartbeat"), got)
        srv.shutdown()


class CameraStart(Rig):
    """Starting page 0: the camera reads it. Finish saves the PDF to the scans folder."""
    def start_by_camera(self):
        self.assertEqual(self.kp.draft["first"], 0)
        self.assertEqual(self.kp.fields()[0]["text"], "Read by the camera")
        self.press("KPENTER")                                     # the settings
        self.kp.cursor = [r["key"] for r in self.kp.fields()].index("start")
        self.press("KPENTER")

    def test_a_sure_reading_starts_there(self):
        self.start_by_camera()
        self.assertTrue(wait(lambda: self.sup.s["state"] == "running"))
        self.assertEqual(self.sup.s["first"], 100)
        self.assertEqual(self.sup.s["left"], 100)
        self.assertTrue(self.cam.reads[0].get("cold"))

    def unsure(self, guesses=(352, 362), result="not sure"):
        self.cam.read_reply = {"result": result, "guesses": [{"left": g} for g in guesses],
                               "reading": {"left": None, "left_src": None, "right_src": None}}

    def test_unsure_asks_with_the_guesses(self):
        self.unsure()
        self.start_by_camera()
        self.assertTrue(wait(lambda: self.sup.s.get("attention")))
        att = self.sup.s["attention"]
        self.assertEqual(att["kind"], "first_page")
        self.assertEqual([a["id"] for a in att["actions"]], ["first:352", "first:362", "type", "again", "cancel"])
        self.assertEqual(self.sup.s["state"], "idle")
        self.press("KP5")                                         # OK on the first guess
        self.assertTrue(wait(lambda: self.sup.s["state"] == "running"))
        self.assertEqual(self.sup.s["first"], 352)

    def test_a_reading_of_one_side_only_is_not_sure(self):
        self.cam.read_reply = {"result": "x", "guesses": [{"left": 40}],
                               "reading": {"left": 40, "right": 41, "left_src": "read", "right_src": "inferred"}}
        self.start_by_camera()
        self.assertTrue(wait(lambda: self.sup.s.get("attention")))
        self.assertEqual(self.sup.s["attention"]["actions"][0]["id"], "first:40")

    def test_type_the_page_opens_number_entry(self):
        self.unsure()
        self.start_by_camera()
        self.assertTrue(wait(lambda: self.sup.s.get("attention")))
        self.press("KP2", "KP2", "KP5")                           # down to Type the page, OK
        self.kp.tick()
        self.assertEqual(self.kp.screen, "setup")
        self.assertEqual(self.kp.entry and self.kp.entry["key"], "first")
        self.press("KP2", "KP1", "KP6", "KPENTER", "KPENTER")     # 216, save, start
        self.assertTrue(wait(lambda: self.sup.s["state"] == "running"))
        self.assertEqual(self.sup.s["first"], 216)

    def test_no_book_and_cancel(self):
        self.unsure(guesses=(), result="no book: too dark")
        self.start_by_camera()
        self.assertTrue(wait(lambda: self.sup.s.get("attention")))
        self.assertIn("cannot see the book", self.sup.s["attention"]["body"])
        self.sup.answer("cancel")
        self.assertIsNone(self.sup.s["attention"])
        self.assertEqual(self.sup.s["state"], "idle")

    def test_nothing_else_starts_while_reading(self):
        self.unsure()
        gate = threading.Event()
        real = self.sup.cam.post
        def slow(action, body=None, timeout=None):
            if action == "read":
                gate.wait(5)
            return real(action, body, timeout or 5)
        self.sup.cam.post = slow
        self.sup.start({"first": None})
        self.assertEqual(self.sup.s["state"], "starting")
        with self.assertRaises(Exception):
            self.sup.start({"first": None})
        with self.assertRaises(Exception):
            self.sup.gate()
        gate.set()
        self.assertTrue(wait(lambda: self.sup.s.get("attention")))

    def test_finish_saves_the_pdf_and_never_overwrites(self):
        self.start_session()
        self.hold("KPASTERISK", 2.1)
        self.assertEqual(self.sup.s["state"], "finished")
        path = os.path.join(self.sup.save_dir, "fake.pdf")
        with open(path, "rb") as f:
            self.assertEqual(f.read(), self.cam.pdf)
        self.assertEqual(self.sup.s["saved"], path)
        self.assertIn(path, self.kp.toast_text)
        again = self.sup.save_pdf("fake")
        self.assertEqual(again["path"], os.path.join(self.sup.save_dir, "fake-2.pdf"))

    def test_finish_without_a_pdf_still_finishes(self):
        self.cam.pdf = None
        self.start_session()
        self.hold("KPASTERISK", 2.1)
        self.assertEqual(self.sup.s["state"], "finished")
        self.assertIn("not saved", self.kp.toast_text)
        self.assertEqual(os.listdir(self.sup.save_dir), [])


class PlusTurns(Rig):
    """+ in a session: the arm turns the page and it is captured, whatever the
    page numbers say."""
    def setUp(self):
        super().setUp()
        from test_supervisor import FAST_TURN
        self.ui.turner.params = dict(self.ui.turner.params, use_in_session=False, **FAST_TURN)

    def plus(self):
        self.press("KPPLUS")
        self.assertTrue(wait(lambda: self.ui.turner.finished and not self.sup.cycle_busy(), 30))

    def test_plus_turns_by_arm_even_in_a_hand_session(self):
        self.start_session()
        self.assertEqual(self.sup.mode(), "hand")
        self.plus()
        self.assertEqual(self.sup.s["left"], 218)
        self.assertEqual(self.cam.sheets, [0, 1])

    def test_a_question_about_the_numbers_steps_aside(self):
        self.start_session()
        self.sup._hold("extra", {"event": {"extra_sheets": 1, "missing_pages": [218, 219]}})
        self.assertIn(("+", "Turn anyway"), self.kp.snapshot()["hints"])
        self.plus()
        self.assertIsNone(self.sup.s["attention"])
        self.assertEqual(self.cam.sheets, [0, 1])

    def test_a_turn_by_plus_does_not_stop_for_the_numbers(self):
        self.start_session()
        self.cam.script = ["extra"]
        self.plus()
        self.assertIsNone(self.sup.s["attention"])
        self.assertEqual(self.sup.s["state"], "running")

    def test_it_still_stops_when_the_page_image_did_not_change(self):
        self.start_session()
        self.cam.script = ["no_turn"]
        self.plus()
        self.assertEqual(self.sup.s["attention"]["kind"], "no_turn")
        self.plus()                                   # + again: try the turn again
        self.assertIsNone(self.sup.s["attention"])

    def test_no_book_still_needs_an_answer(self):
        self.start_session()
        self.sup._hold("no_book")
        self.press("KPPLUS")
        self.assertEqual(self.sup.s["attention"]["kind"], "no_book")
        self.assertIn("Answer the question", self.kp.toast_text)


if __name__ == "__main__":
    unittest.main(verbosity=1)
