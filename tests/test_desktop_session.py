"""Synthetic GUI freezes and page failures; no Qt, network, audio or personal data."""
import unittest

from sjtu_course_watch.desktop_session import DesktopSession, GAP_MESSAGE
from sjtu_course_watch.version import PROTOCOL, VERSION
from test_product import CONTEXT, directory, row
from test_server import Clock, Peer, SilentNotifier


class DesktopRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.wall, self.mono = Clock(), Clock()
        self.c = DesktopSession(clock=self.wall, monotonic=self.mono, notifier=SilentNotifier())
        self.addCleanup(self.c.close)
        self.peer = Peer()
        self.c.connect(self.peer, "native-desktop", PROTOCOL, VERSION)
        self.c.catalog.context = CONTEXT.copy()
        self.c.catalog.merge(directory(), self.wall())
        self.c.session.update(status="valid", contextKey=CONTEXT["key"])
        self.c.set_targets({"categoryIds": [], "classIds": [row()["id"]]})

    def sample(self):
        self.c.start()
        self.c.tick()
        return self.c.pending["id"]

    def result(self, command, available=True):
        return {"id": command, "context": CONTEXT, "completionReason": "complete",
                "observations": [{"id": row()["id"], "selectionAt": self.wall(), "categoryId": "tab-a",
                                  "selection": 19 if available else 20, "capacity": 20,
                                  "displayState": "numeric" if available else "full"}]}

    def test_portal_login_redirect_stops_reader_and_preserves_catalog(self):
        command = self.sample()
        self.c.school_interrupted("学校页面要求登录", login_required=True)
        self.assertEqual(self.c.session["status"], "expired")
        self.assertIsNone(self.c.session["contextKey"])
        self.assertTrue(self.c.auth_paused)
        self.assertFalse(self.c.running)
        self.assertEqual(self.c.last_error["kind"], "auth")
        self.assertFalse(self.c.receive_result(self.peer, self.result(command)))
        self.assertEqual(self.c.targets["resolvedCount"], 1)
        self.assertEqual(self.c.catalog.context, CONTEXT)

    def assert_interrupted(self):
        self.assertFalse(self.c.running)
        self.assertIsNone(self.c.pending)
        self.assertFalse(self.c.observations)
        self.assertEqual(self.c.session["status"], "connection_error")
        self.assertEqual(self.c.targets["resolvedCount"], 1)
        self.assertFalse(self.c.state()["monitorTimer"]["active"])
        self.assertFalse(self.peer.closed)

    def recheck(self):
        if self.c.alarm["active"]:
            self.c.acknowledge()
        self.c.check_session()
        self.c.tick()
        self.c.receive_result(self.peer, {"id": self.c.pending["id"], "context": CONTEXT,
                                          "completionReason": "complete"})
        self.assertEqual(self.c.session["status"], "valid")
        self.assertFalse(self.c.running)

    def test_crash_between_cycles_stops_instead_of_retrying_a_dead_document(self):
        self.c.receive_result(self.peer, self.result(self.sample(), False))
        self.assertTrue(self.c.observations)
        self.c.school_interrupted("模拟窗口中断")
        self.assert_interrupted()
        self.assertEqual(self.c.alarm["kind"], "disconnected")
        self.mono.advance(20)
        self.c.tick()
        self.assertEqual(len(self.peer.samples()), 1)
        self.recheck()
        self.assertTrue(self.sample())

    def test_stall_detected_by_scheduler_keeps_peer_and_discards_late_reply(self):
        command = self.sample()
        self.mono.advance(61)
        self.wall.advance(61)
        self.c.tick()
        self.assert_interrupted()
        self.assertEqual(self.c.session["message"], GAP_MESSAGE)
        for _ in range(5):
            self.c.tick()
        self.assertEqual(len(self.c.notifier.calls), 1)
        self.assertEqual(len(self.peer.samples()), 1)
        self.c.heartbeat(self.peer)
        self.assertFalse(self.c.receive_result(self.peer, self.result(command)))
        self.recheck()

    def test_first_heartbeat_after_sleep_cannot_hide_wall_clock_gap(self):
        command = self.sample()
        self.wall.advance(600)
        self.c.heartbeat(self.peer)
        self.assert_interrupted()
        self.assertFalse(self.c.receive_progress(self.peer, self.result(command)))
        self.recheck()

    def test_reply_before_first_tick_after_sleep_never_alarms_as_available(self):
        command = self.sample()
        self.wall.advance(65)
        self.assertFalse(self.c.receive_progress(self.peer, self.result(command)))
        self.assert_interrupted()
        self.assertNotEqual(self.c.alarm.get("kind"), "availability")

    def test_clock_rollback_rejects_reply_even_within_reading_tolerance(self):
        command = self.sample()
        delayed = self.result(command)
        self.mono.advance(1)
        self.wall.advance(-2)
        self.assertFalse(self.c.receive_result(self.peer, delayed))
        self.assert_interrupted()
        self.assertNotEqual(self.c.alarm.get("kind"), "availability")
        self.c.heartbeat(self.peer)
        self.assertFalse(self.c.receive_progress(self.peer, delayed))
        self.assertFalse(self.c.observations)
        self.recheck()

    def test_login_marker_clears_on_cancel_and_only_valid_result_restores_selection(self):
        self.c.check_session("open")
        self.c.tick()
        old = self.c.pending["id"]
        self.assertTrue(self.c.await_login(old))
        self.assertEqual(self.c.state()["workPage"], {"state": "login"})
        self.c.stop()
        self.assertIsNone(self.c.state()["workPage"])
        self.c.check_session("open")
        self.c.tick()
        self.assertTrue(self.c.await_login(self.c.pending["id"]))
        self.c.check_session()
        self.assertIsNone(self.c.state()["workPage"])
        self.c.tick()
        self.assertFalse(self.c.receive_result(self.peer, self.result(old)))
        self.assertIsNone(self.c.state()["workPage"])
        self.assertTrue(self.c.receive_result(self.peer, {"id": self.c.pending["id"],
            "context": CONTEXT, "completionReason": "complete"}))
        self.assertEqual(self.c.session["status"], "valid")
        self.assertEqual(self.c.state()["workPage"], {"state": "selection"})
        self.assertEqual(self.c.session["checkedAt"], self.wall())

    def test_resume_focuses_existing_login_without_restarting_the_check(self):
        self.c.check_session()
        self.c.tick()
        self.c.await_login(self.c.pending["id"])
        run = self.c.session_run_id
        self.c.check_session("resume")
        self.assertEqual(self.peer.sent[-1], {"type": "focus_login", "run": run})
        self.c.tick()
        self.assertEqual(len(self.peer.samples()), 1)
        self.assertIsNone(self.c.pending)
        self.assertEqual(self.c.session["status"], "awaiting_login")
        self.c.stop()
        count = len(self.peer.sent)
        self.c.check_session("resume")
        self.assertEqual(len(self.peer.sent), count)
        self.assertEqual(self.c.session["status"], "unknown")

    def test_idle_sleep_does_not_ring_or_interrupt_manual_login(self):
        self.c.check_session()
        self.c.tick()
        self.c.await_login(self.c.pending["id"])
        self.wall.advance(600)
        self.c.heartbeat(self.peer)
        self.assertEqual(self.c.session["status"], "awaiting_login")
        self.assertFalse(self.c.alarm["active"])
        self.assertIsNone(self.c.pending)
        self.assertFalse(self.peer.closed)

    def test_catalog_crash_rejects_old_completion_and_retains_queue(self):
        self.c.sync_catalog()
        self.c.tick()
        command = self.c.pending["id"]
        self.c.school_interrupted("模拟窗口中断")
        self.assert_interrupted()
        self.assertEqual(self.c.catalog.status, "error")
        self.assertFalse(self.c.receive_result(self.peer, {"id": command, "context": CONTEXT,
                                                          "catalog": directory()}))
        self.recheck()
        with self.assertRaises(ValueError):
            self.c.start()
        self.c.sync_catalog()

    def test_open_selection_requires_current_event_and_only_dispatches_once(self):
        self.c.receive_result(self.peer, self.result(self.sample()))
        event = self.c.alarm["eventId"]
        for wrong in (None, "", "old-event"):
            with self.assertRaises(ValueError):
                self.c.acknowledge_and_open(wrong)
        self.assertTrue(self.c.alarm["active"])
        self.c.acknowledge_and_open(event)
        self.c.acknowledge_and_open(event)
        self.assertEqual([m for m in self.peer.sent if m["type"] == "open_selection"],
                         [{"type": "open_selection", "eventId": event}])
        self.assertFalse(self.c.alarm["active"])
        self.assertFalse(self.c.running)
        self.assertEqual(self.c.targets["resolvedCount"], 1)

    def test_real_alert_evidence_survives_page_loss_until_confirmation(self):
        self.c.receive_result(self.peer, self.result(self.sample()))
        event = self.c.alarm["eventId"]
        self.c.school_interrupted("模拟窗口中断")
        self.assertEqual(self.c.alarm["eventId"], event)
        self.assertEqual(self.c.alarm["kind"], "availability")
        self.c.acknowledge(event)
        self.assertFalse(self.c.alarm["active"])
        self.assert_interrupted()

    def test_short_network_failure_retries_without_reusing_old_result(self):
        command = self.sample()
        self.c.receive_result(self.peer, {"id": command, "errors": [{"kind": "network","message": "模拟超时"}]})
        self.assertTrue(self.c.running)
        self.assertFalse(self.c.alarm["active"])
        self.mono.advance(16)
        self.wall.advance(16)
        self.c.tick()
        self.assertNotEqual(self.c.pending["id"], command)
        self.assertFalse(self.c.receive_result(self.peer, self.result(command)))
        self.assertTrue(self.c.receive_result(self.peer, self.result(self.c.pending["id"], False)))
        self.assertTrue(self.c.running)
        self.assertIsNone(self.c.last_error)

    def test_notification_click_opens_selection_for_active_availability_alert(self):
        self.assertEqual(self.c.handle_notification_click(), "focused_dashboard")
        self.assertEqual([m for m in self.peer.sent if m["type"] == "open_selection"], [])
        self.c.receive_result(self.peer, self.result(self.sample()))
        event = self.c.alarm["eventId"]
        self.assertEqual(self.c.handle_notification_click(), "opened_selection")
        self.assertEqual([m for m in self.peer.sent if m["type"] == "open_selection"],
                         [{"type": "open_selection", "eventId": event}])
        self.assertFalse(self.c.alarm["active"])
        self.assertEqual(self.c.handle_notification_click(), "focused_dashboard")
