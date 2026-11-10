#!/usr/bin/env python3
"""The safety and session rules, run against the fake Mega and fake camera.

  python3 test_supervisor.py

Nothing here touches hardware. Python 3.6, standard library.
"""
import os
import tempfile
import threading
import time
import unittest

import arm_host
import fake_cam
from supervisor import Busy, CamClient, Supervisor


def wait(cond, seconds=8.0):
    end = time.time() + seconds
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


class Rig(unittest.TestCase):
    with_turn = True

    def setUp(self):
        self.cam = fake_cam.Cam()
        self.cam.capture_s = 0.05
        self.server = fake_cam.serve("127.0.0.1", 0, cam=self.cam)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.dir = tempfile.mkdtemp()
        self.turn_file = os.path.join(self.dir, "turn_path.csv")
        if self.with_turn:
            with open(self.turn_file, "w") as f:
                f.write("60,20\n60,0\n")
        self.lines = []
        self.link = arm_host.MegaLink(fake=True, log=self.lines.append)
        self.runner = arm_host.PathRunner(self.link)
        self.link.set_homed(10.0, 0.0)
        self.link.send("SET_HOMED T 10 R 0")
        self.sup = Supervisor(lambda: self.link, lambda: self.runner,
                              CamClient("http://127.0.0.1:%d" % self.server.server_address[1]),
                              self.lines.append, arm_host.read_path_file, self.turn_file, settle_s=0.05)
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
        self.link.move(100, 0)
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
        with open(self.turn_file, "w") as f:
            f.write("60,20\n")
        real = self.runner.start
        self.runner.start = lambda *a: (_ for _ in ()).throw(arm_host.LinkError("refused"))
        self.sup.next_page()
        self.assertTrue(wait(lambda: self.snap()["session"]["attention"]))
        self.assertTrue(wait(lambda: not self.sup.cycle_busy()))   # let any capture happen before checking
        self.runner.start = real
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

    def test_start_needs_a_starting_page_and_a_homed_arm(self):
        with self.assertRaises(ValueError):
            self.sup.start({})
        self.link.status = dict(self.link.status, homed="none")
        with self.assertRaises(Busy):
            self.sup.start({"first": 2})


class ByHand(Rig):
    with_turn = False

    def test_next_page_only_captures(self):
        self.begin()
        self.assertEqual(self.snap()["session"]["mode"], "hand")
        self.sup.next_page()
        self.assertTrue(wait(lambda: self.snap()["session"]["left"] == 218))
        self.assertEqual(self.runner.total, 0)      # the arm never moved

    def test_timer_never_moves_anything(self):
        self.begin()
        self.sup.s["deadline"] = time.time() - 1
        time.sleep(0.6)
        self.assertEqual(self.snap()["session"]["left"], 216)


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


if __name__ == "__main__":
    unittest.main(verbosity=1)
