"""Run: python3 -m unittest discover -s tests -p 'test_server.py' -v"""
import base64
import copy
import http.client
import io
import json
from pathlib import Path
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from sjtu_course_watch.server import (
    BRIDGE_PROTOCOL, VERSION, Controller, DEFAULT_CONFIG, MAX_BODY, MAX_FRAME,
    MAX_OBSERVATIONS, NativeAlarm, WatchServer, apply_jitter, in_quiet_hours, validate_config,
)


class SilentNotifier:
    def __init__(self):
        self.calls = []
        self.acknowledged = 0
        self.active = False
        self.volume = 80
        self.muted = False
        self.repeat_count = 0
        self.system_notification = True
        self.resumed = 0
        self.sound_error = None

    def activate(self, title, message):
        self.calls.append((title, message))
        self.active = True

    def acknowledge(self):
        self.acknowledged += 1
        self.active = False

    def pause(self):
        self.active = False

    def resume(self):
        self.active = True
        self.resumed += 1

    def set_volume(self, volume):
        self.volume = volume

    def status(self):
        return {"sounding": self.active and self.volume > 0 and self.sound_error is None, "soundError": self.sound_error}

    def close(self):
        pass


class Clock:
    def __init__(self):
        self.value = 1000.0

    def __call__(self):
        return self.value

    def advance(self, value):
        self.value += value


class Peer:
    def __init__(self):
        self.sent = []
        self.closed = False

    def send_json(self, value):
        if self.closed:
            raise OSError("closed")
        self.sent.append(value)

    def close(self, *args):
        self.closed = True

    def samples(self):
        return [row for row in self.sent if row["type"] == "sample"]


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.notifier = SilentNotifier()
        self.controller = Controller(notifier=self.notifier, clock=self.clock, monotonic=self.clock, rng=lambda a, b: 0)
        self.peer = Peer()

    def tearDown(self):
        self.controller.close()

    def start(self):
        self.controller.connect(self.peer, "a" * 32, BRIDGE_PROTOCOL)
        self.controller.start()
        self.controller.tick()

    def rows(self, selections=(10, 20, 30)):
        return [{"id": f"{index + 1:032X}", "code": f"TEST{index}",
                 "className": f"(2026-2027-1)-TEST{index}-01", "name": f"测试课程{index}",
                 "selection": selection, "selectionAt": self.clock(), "category": "公共选修课"}
                for index, selection in enumerate(selections)]

    def result(self, **patch):
        value = {"type": "sample_result", "id": self.controller.pending["id"],
                 "startedAt": self.clock(), "finishedAt": self.clock(), "observations": self.rows(), "errors": [],
                 "scope": {"categories": ["公共选修课"], "rowsSeen": 3, "enrolledExcluded": 0, "partial": False}}
        value.update(patch)
        return value

    def test_explicit_start_and_no_overlapping_samples(self):
        self.controller.connect(self.peer, "a" * 32, BRIDGE_PROTOCOL)
        self.controller.tick()
        self.assertFalse(self.peer.samples())
        self.controller.start()
        self.controller.tick()
        self.clock.advance(8)
        self.controller.tick()
        self.assertEqual(1, len(self.peer.samples()))
        self.controller.receive_result(self.peer, self.result())
        self.clock.advance(4)
        self.controller.tick()
        self.assertEqual(1, len(self.peer.samples()))
        self.clock.advance(1)
        self.controller.tick()
        self.assertEqual(2, len(self.peer.samples()))

    def test_start_requires_bridge(self):
        with self.assertRaises(ValueError):
            self.controller.start()

    def test_transient_page_loading_retries_before_sounding_failure_alarm(self):
        self.start()
        error = [{'kind':'dom','message':'查询按钮尚未就绪'}]
        self.controller.receive_result(self.peer, self.result(observations=[], errors=error))
        self.assertFalse(self.controller.alarm['active'])
        self.assertEqual('dom', self.controller.last_error['kind'])
        self.clock.advance(15)
        self.controller.tick()
        self.controller.receive_result(self.peer, self.result(observations=[], errors=error))
        self.assertTrue(self.controller.alarm['active'])
        self.assertEqual('dom', self.controller.alarm['kind'])

    def test_stop_cancels_old_cycle_and_busy_restart_does_not_alarm(self):
        self.start()
        old_result = self.result()
        old_id = self.controller.pending['id']
        self.controller.stop()
        self.assertEqual({'type': 'cancel', 'id': old_id}, self.peer.sent[-1])
        self.controller.start()
        self.controller.tick()
        self.assertFalse(self.controller.receive_result(self.peer, old_result))
        self.controller.receive_result(self.peer, self.result(observations=[], errors=[{'kind':'busy', 'message':'上一轮正在结束'}]))
        self.assertFalse(self.controller.alarm['active'])
        self.assertEqual(0, self.controller.failures)
        self.assertEqual(self.clock() + 2, self.controller.next_sample)
        self.clock.advance(2)
        self.controller.tick()
        self.controller.receive_result(self.peer, self.result())
        self.assertEqual(self.clock(), self.controller.last_success)

    def test_persistent_busy_eventually_pauses_instead_of_waiting_forever(self):
        self.start()
        self.controller.receive_result(self.peer, self.result(observations=[], errors=[{'kind':'busy'}]))
        self.clock.advance(181)
        self.controller.heartbeat(self.peer)
        self.controller.tick()
        self.controller.receive_result(self.peer, self.result(observations=[], errors=[{'kind':'busy'}]))
        self.assertFalse(self.controller.running)
        self.assertEqual('timeout', self.controller.alarm['kind'])

    def test_stale_or_wrong_connection_result_cannot_complete_cycle(self):
        self.start()
        wrong = self.result(id="wrong-id")
        self.assertFalse(self.controller.receive_result(self.peer, wrong))
        self.assertFalse(self.controller.receive_result(Peer(), self.result()))
        self.assertIsNotNone(self.controller.pending)
        self.assertIsNone(self.controller.last_success)

    def test_auth_failure_pauses_until_manual_start(self):
        self.start()
        self.controller.receive_result(self.peer, self.result(errors=[{"kind": "auth", "message": "重新登录"}]))
        self.assertFalse(self.controller.running)
        self.assertTrue(self.controller.auth_paused)
        self.assertEqual("auth", self.controller.alarm["kind"])
        self.clock.advance(20)
        self.controller.heartbeat(self.peer)
        self.controller.tick()
        self.assertEqual(1, len(self.peer.samples()))
        self.controller.start()
        self.assertFalse(self.controller.auth_paused)
        self.controller.tick()
        self.assertEqual(2, len(self.peer.samples()))

    def test_timeout_pauses_without_resampling_unfinished_work(self):
        self.start()
        late = self.result()
        self.clock.advance(181)
        self.controller.heartbeat(self.peer)
        self.controller.tick()
        self.assertEqual("timeout", self.controller.last_error["kind"])
        self.assertFalse(self.controller.running)
        self.assertFalse(self.controller.receive_result(self.peer, late))
        self.clock.advance(16)
        self.controller.tick()
        self.assertEqual(1, len(self.peer.samples()))

    def test_heartbeat_and_disconnection_alarm(self):
        self.start()
        self.clock.advance(20)
        self.controller.tick()
        self.assertEqual("ping", self.peer.sent[-1]["type"])
        self.clock.advance(40)
        self.controller.tick()
        self.assertIsNone(self.controller.peer)
        self.assertEqual("disconnected", self.controller.alarm["kind"])

    def test_rate_limit_backoff(self):
        self.start()
        self.controller.receive_result(self.peer, self.result(observations=[], errors=[{"kind": "rate_limit", "message": "查询过快"}]))
        self.clock.advance(29)
        self.controller.tick()
        self.assertEqual(1, len(self.peer.samples()))
        self.clock.advance(1)
        self.controller.heartbeat(self.peer)
        self.controller.tick()
        self.assertEqual(2, len(self.peer.samples()))

    def test_malformed_and_old_counts_never_become_zero_or_success(self):
        self.start()
        result = self.result()
        result["observations"][0]["selection"] = None
        result["observations"][1]["selectionAt"] = 1
        result["observations"][2]["selection"] = -1
        self.controller.receive_result(self.peer, result)
        self.assertIsNone(self.controller.last_success)
        state = self.controller.state()
        self.assertTrue(all(item["selection"] is None and item["state"] == "invalid" for item in state["detector"]["indicators"]))
        self.assertTrue(state["detector"]["warnings"])
        self.assertEqual("dom", state["lastError"]["kind"])

    def test_ack_dedup_priority_and_distinct_release_events(self):
        c = self.controller
        c._failure("network", "网络中断")
        c.acknowledge()
        c._failure("network", "网络中断")
        self.assertEqual(1, len(self.notifier.calls))
        c._alert("global_refresh", "释放", "多课回落", details={"id": "event-1"})
        c._failure("dom", "页面字段缺失")
        self.assertEqual("global_refresh", c.alarm["kind"])
        c.acknowledge()
        c._alert("global_refresh", "释放", "多课回落", details={"id": "event-2"})
        self.assertTrue(c.alarm["active"])
        self.assertEqual(3, len(self.notifier.calls))

    def refresh_during_scan(self):
        self.start()
        self.controller.receive_progress(self.peer, self.result(type="sample_progress"))
        self.clock.advance(1)
        self.controller.receive_progress(self.peer, self.result(type="sample_progress", observations=self.rows((9, 20, 30))))
        self.assertEqual("global_refresh", self.controller.alarm["kind"])
        return self.controller.alarm["eventId"]

    def test_refresh_confirmation_preserves_sampling_history_and_resets_baselines(self):
        event_id = self.refresh_during_scan()
        c = self.controller
        c.snooze(60)
        self.clock.advance(1)
        pending, next_sample, last_success = c.pending, c.next_sample, c.last_success
        sent = copy.deepcopy(self.peer.sent)
        c.acknowledge_refresh(event_id)
        state = c.state()
        self.assertTrue(state["running"])
        self.assertIs(pending, c.pending)
        self.assertEqual(next_sample, c.next_sample)
        self.assertEqual(last_success, c.last_success)
        self.assertEqual(sent, self.peer.sent)
        self.assertFalse(state["alarm"]["active"])
        self.assertFalse(state["alarm"]["sounding"])
        self.assertIsNone(c.snooze_deadline)
        self.assertEqual({"at": self.clock(), "pending": 3, "total": 3, "ready": 0}, state["baselineReset"])
        self.assertEqual([9, 20, 30], [item["selection"] for item in state["detector"]["indicators"]])
        self.assertEqual(1, len(state["events"]))
        self.assertEqual(event_id, state["events"][0]["id"])
        self.assertEqual(self.clock(), state["events"][0]["acknowledgedAt"])
        self.assertEqual(state["baselineReset"], state["events"][0]["baselineReset"])
        self.assertFalse(state["events"][0]["active"])
        self.assertEqual(1, self.notifier.acknowledged)

    def test_refresh_confirmation_is_idempotent_and_never_silences_a_different_event(self):
        event_id = self.refresh_during_scan()
        c = self.controller
        with self.assertRaisesRegex(ValueError, "当前刷新事件已变化"):
            c.acknowledge_refresh("wrong-event")
        self.assertTrue(c.alarm["sounding"])
        c.acknowledge_refresh(event_id)
        reset = copy.deepcopy(c.state()["baselineReset"])
        self.clock.advance(1)
        c.acknowledge_refresh(event_id)
        self.assertEqual(reset, c.state()["baselineReset"])
        self.assertEqual(1, self.notifier.acknowledged)
        c._alert("global_refresh", "新刷新", "同样的条件又发生", {"id": "new-event"})
        c.acknowledge_refresh(event_id)
        self.assertEqual("new-event", c.alarm["eventId"])
        self.assertTrue(c.alarm["sounding"])
        self.assertEqual(reset, c.state()["baselineReset"])
        self.assertEqual(1, self.notifier.acknowledged)

    def test_post_confirmation_first_sample_rebases_then_new_drop_rings_even_within_old_wave(self):
        event_id = self.refresh_during_scan()
        c = self.controller
        c.acknowledge_refresh(event_id)
        cutoff = self.clock()
        late = [{**self.rows((1,))[0], "selectionAt": cutoff}]
        c.receive_progress(self.peer, self.result(type="sample_progress", observations=late))
        self.assertFalse(c.alarm["active"])
        self.assertEqual(9, c.state()["detector"]["indicators"][0]["selection"])
        self.assertIsNone(c.last_error)
        self.clock.advance(1)
        c.receive_progress(self.peer, self.result(type="sample_progress", observations=self.rows((5,))))
        self.assertFalse(c.alarm["active"])
        self.assertEqual(1, c.state()["baselineReset"]["ready"])
        self.assertEqual(2, c.state()["baselineReset"]["pending"])
        self.clock.advance(1)
        c.receive_progress(self.peer, self.result(type="sample_progress", observations=self.rows((4,))))
        self.assertTrue(c.alarm["sounding"])
        self.assertNotEqual(event_id, c.alarm["eventId"])
        self.assertEqual(2, len(self.notifier.calls))
        self.assertEqual(2, len(c.events))
        c.receive_result(self.peer, self.result(observations=[]))
        self.assertIsNone(c.last_error)
        self.assertTrue(c.running)

    def test_old_and_new_same_id_batch_after_confirmation_keeps_fresh_baseline_without_scan_error(self):
        event_id = self.refresh_during_scan()
        c = self.controller
        c.acknowledge_refresh(event_id)
        cutoff = self.clock()
        old = {**self.rows((1,))[0], "selectionAt": cutoff, "selection": "invalid old value"}
        self.clock.advance(1)
        fresh = self.rows((5,))[0]
        c.receive_progress(self.peer, self.result(type="sample_progress", observations=[old, fresh]))
        self.assertEqual(1, c.pending["ignored_rows"])
        self.assertEqual(0, c.pending["invalid_rows"])
        self.assertEqual(5, c.state()["detector"]["indicators"][0]["selection"])
        self.assertEqual(1, c.state()["baselineReset"]["ready"])
        self.assertFalse(c.alarm["active"])
        c.receive_result(self.peer, self.result(observations=[]))
        self.assertIsNone(c.last_error)

    def test_generic_ack_rebases_only_active_global_refresh(self):
        c = self.controller
        c.test_alarm()
        c.acknowledge()
        self.assertIsNone(c.state()["baselineReset"]["at"])
        c._alert("auth", "登录失效", "请重新登录")
        c.acknowledge()
        self.assertIsNone(c.state()["baselineReset"]["at"])
        event_id = self.refresh_during_scan()
        c.acknowledge()
        self.assertFalse(c.alarm["active"])
        self.assertIn(event_id, c.acknowledged_refreshes)
        reset = copy.deepcopy(c.state()["baselineReset"])
        self.clock.advance(1)
        c.acknowledge()
        self.assertEqual(reset, c.state()["baselineReset"])

    def test_refresh_confirmation_logs_acknowledgement_and_reset_statistics(self):
        with tempfile.TemporaryDirectory() as directory:
            c = Controller(runtime=directory, notifier=SilentNotifier(), clock=self.clock)
            try:
                c._alert("global_refresh", "刷新", "测试数据", {"id": "logged-event"})
                c.acknowledge_refresh("logged-event")
                entries = [json.loads(line) for line in (Path(directory) / "events.jsonl").read_text().splitlines()]
                self.assertEqual(2, len(entries))
                self.assertEqual("refresh_acknowledged", entries[-1]["kind"])
                self.assertEqual("logged-event", entries[-1]["eventId"])
                self.assertEqual(self.clock(), entries[-1]["acknowledgedAt"])
                self.assertEqual(c.state()["baselineReset"], entries[-1]["baselineReset"])
            finally:
                c.close()

    def test_snooze_retains_visual_alarm_and_resumes_when_timer_expires(self):
        c = self.controller
        c.test_alarm()
        self.assertTrue(c.state()["alarm"]["sounding"])
        c.snooze(60)
        self.assertTrue(c.state()["alarm"]["active"])
        self.assertFalse(c.state()["alarm"]["sounding"])
        self.assertEqual(self.clock() + 60, c.state()["alarm"]["snoozedUntil"])
        self.clock.advance(59)
        c.tick()
        self.assertFalse(c.state()["alarm"]["sounding"])
        self.clock.advance(1)
        c.tick()
        self.assertTrue(c.state()["alarm"]["sounding"])
        self.assertIsNone(c.state()["alarm"]["snoozedUntil"])
        self.assertEqual(1, self.notifier.resumed)
        self.assertEqual(1, len(self.notifier.calls))

    def test_ack_cancels_snooze_timer_and_ring_now_cannot_revive_acknowledged_alarm(self):
        c = self.controller
        c.test_alarm()
        c.snooze(60)
        c.acknowledge()
        self.clock.advance(61)
        c.tick()
        self.assertFalse(c.state()["alarm"]["active"])
        self.assertFalse(c.state()["alarm"]["sounding"])
        self.assertIsNone(c.state()["alarm"]["snoozedUntil"])
        self.assertEqual(0, self.notifier.resumed)
        with self.assertRaises(ValueError):
            c.ring_now()

    def test_new_global_event_overrides_snooze_but_same_wave_and_test_do_not(self):
        c = self.controller
        c._alert("global_refresh", "刷新", "证据一", details={"id": "wave-1"})
        c.snooze(60)
        c._alert("global_refresh", "刷新", "证据一", details={"id": "wave-1"})
        c._merge_event({"id": "wave-1", "kind": "global_refresh", "title": "刷新", "message": "证据二"})
        self.assertFalse(c.state()["alarm"]["sounding"])
        with self.assertRaises(ValueError):
            c.test_alarm()
        self.assertEqual("wave-1", c.state()["alarm"]["eventId"])
        c._alert("global_refresh", "刷新", "新事件", details={"id": "wave-2"})
        self.assertTrue(c.state()["alarm"]["sounding"])
        self.assertIsNone(c.state()["alarm"]["snoozedUntil"])
        self.assertEqual(2, len(self.notifier.calls))

    def test_ring_now_and_sound_error_are_visible(self):
        c = self.controller
        c.test_alarm()
        c.snooze(60)
        c.ring_now()
        self.assertTrue(c.state()["alarm"]["sounding"])
        self.notifier.sound_error = "afplay 返回 1"
        self.assertTrue(c.state()["alarm"]["sounding"])
        self.assertFalse(c.state()["alarm"]["nativeSounding"])
        self.assertEqual("afplay 返回 1", c.state()["alarm"]["soundError"])

    def test_alarm_volume_changes_live_and_persists_outside_scanning_config(self):
        c = self.controller
        self.start()
        original = copy.deepcopy(c.config)
        c.test_alarm()
        c.set_alarm_settings({"volumePercent": 0})
        self.assertFalse(c.state()["alarm"]["sounding"])
        self.assertTrue(c.running)
        c.set_alarm_settings({"volumePercent": 100})
        self.assertTrue(c.state()["alarm"]["sounding"])
        self.assertEqual(original, c.config)
        for value in (-1, 101, True, "85", 1.5):
            with self.assertRaises(ValueError):
                c.set_alarm_settings({"volumePercent": value})
        with tempfile.TemporaryDirectory() as directory:
            a = Controller(runtime=directory, notifier=SilentNotifier())
            self.assertEqual(80, a.state()["alarmSettings"]["volumePercent"])
            self.assertFalse(a.state()["alarmSettings"]["muted"])
            self.assertEqual(0, a.state()["alarmSettings"]["repeatCount"])
            self.assertTrue(a.state()["alarmSettings"]["systemNotification"])
            a.set_alarm_settings({"volumePercent": 72})
            a.set_alarm_settings({"muted": True, "repeatCount": 3, "systemNotification": False})
            self.assertFalse(a.state()["alarm"]["sounding"])
            a.close()
            b = Controller(runtime=directory, notifier=SilentNotifier())
            self.assertEqual(72, b.state()["alarmSettings"]["volumePercent"])
            self.assertTrue(b.state()["alarmSettings"]["muted"])
            self.assertEqual(3, b.state()["alarmSettings"]["repeatCount"])
            self.assertFalse(b.state()["alarmSettings"]["systemNotification"])
            self.assertNotIn("volumePercent", b.config)
            b.close()
        for invalid in ({}, {"unknown": 1}, {"muted": 1}, {"repeatCount": -1},
                        {"repeatCount": 21}, {"repeatCount": True}, {"systemNotification": "yes"},
                        {"quietHoursEnabled": "yes"}, {"quietHoursStart": "24:00"}, {"quietHoursEnd": "7:00"}):
            with self.assertRaises(ValueError):
                c.set_alarm_settings(invalid)

    def test_polling_jitter_validation_and_bounds(self):
        self.assertEqual(DEFAULT_CONFIG["jitterPercent"], 20)
        for bad in (-1, 51, True, 12.5, "20"):
            with self.assertRaises(ValueError):
                validate_config(DEFAULT_CONFIG, {"jitterPercent": bad})
        self.assertEqual(validate_config(DEFAULT_CONFIG, {"jitterPercent": 0})["jitterPercent"], 0)
        self.assertEqual(validate_config(DEFAULT_CONFIG, {"jitterPercent": 30})["jitterPercent"], 30)
        # Deterministic RNG verifies +/- jitter bounds and 2s safety floor.
        self.assertEqual(apply_jitter(10, 0, rng=lambda a, b: b), 10)
        self.assertAlmostEqual(apply_jitter(10, 20, rng=lambda a, b: b), 12.0)
        self.assertAlmostEqual(apply_jitter(10, 20, rng=lambda a, b: a), 8.0)
        self.assertEqual(apply_jitter(2, 50, minimum=2, rng=lambda a, b: a), 2)

    def test_quiet_hours_suppresses_sound_for_live_alerts_but_allows_test_alarm(self):
        overnight = {"quietHoursEnabled": True, "quietHoursStart": "23:00", "quietHoursEnd": "07:00"}
        daytime = {"quietHoursEnabled": True, "quietHoursStart": "08:00", "quietHoursEnd": "09:40"}
        ts = lambda h, m: time.mktime((2026, 9, 1, h, m, 0, 0, 0, -1))
        self.assertTrue(in_quiet_hours(overnight, ts(23, 30)))
        self.assertTrue(in_quiet_hours(overnight, ts(6, 59)))
        self.assertFalse(in_quiet_hours(overnight, ts(7, 0)))
        self.assertTrue(in_quiet_hours(daytime, ts(8, 15)))
        self.assertFalse(in_quiet_hours(daytime, ts(10, 0)))
        self.assertFalse(in_quiet_hours({**overnight, "quietHoursEnd": "23:00"}, ts(23, 0)))

        # Live alert during quiet hours keeps dialog/event active but suppresses notifier.
        notifier = SilentNotifier()
        controller = Controller(notifier=notifier, clock=lambda: ts(23, 30), monotonic=lambda: 100.0)
        try:
            controller.set_alarm_settings(overnight)
            controller._alert("availability", "余位提醒", "测试课程未满")
            state = controller.state()
            self.assertTrue(state["alarm"]["active"])
            self.assertTrue(state["alarm"]["quietHoursActive"])
            self.assertFalse(state["alarm"]["sounding"])
            self.assertEqual(notifier.calls, [])

            # Test alarm still rings during quiet hours so user can verify audio in Settings.
            controller.acknowledge()
            controller.test_alarm()
            test_state = controller.state()
            self.assertTrue(test_state["alarm"]["active"])
            self.assertTrue(test_state["alarm"]["sounding"])
            self.assertEqual(len(notifier.calls), 1)
        finally:
            controller.close()

    def test_configuration_validation_and_runtime_persistence(self):
        for patch in ({"intervalSeconds": 1}, {"unknown": True}, {"selectionUrl": "https://evil.example/"},
                      {"intervalSeconds": True}, {"quorum": 4}, {"windowSeconds": float("inf")}):
            with self.assertRaises(ValueError):
                validate_config(DEFAULT_CONFIG, patch)
        with self.assertRaises(ValueError):
            validate_config(DEFAULT_CONFIG, {"indicators": []})
        self.assertFalse(validate_config(DEFAULT_CONFIG, {"categoriesAll": False})["categoriesAll"])
        with tempfile.TemporaryDirectory() as directory:
            a = Controller(runtime=directory, notifier=SilentNotifier())
            a.configure({"intervalSeconds": 30})
            token = a.token
            a.close()
            b = Controller(runtime=directory, notifier=SilentNotifier())
            self.assertEqual(token, b.token)
            self.assertEqual(30, b.config["intervalSeconds"])
            self.assertFalse(b.running)
            if sys.platform != "win32":
                self.assertEqual(0o600, (Path(directory) / "pairing.json").stat().st_mode & 0o777)
            b.close()

    def test_legacy_configuration_migrates_without_rotating_token(self):
        with tempfile.TemporaryDirectory() as directory:
            token = "keep-existing-token-" + "a" * 32
            (Path(directory) / "pairing.json").write_text(json.dumps({"token": token}))
            (Path(directory) / "config.json").write_text(json.dumps({"intervalSeconds": 30, "sampleTimeoutSeconds": 120,
                "indicators": [{"code": "OLD"}], "queryUrl": "old", "quorum": 2, "windowSeconds": 90}))
            controller = Controller(runtime=directory, notifier=SilentNotifier())
            self.assertEqual(token, controller.token)
            self.assertTrue(controller.config_migrated)
            self.assertEqual(30, controller.config["intervalSeconds"])
            self.assertEqual(180, controller.config["sampleTimeoutSeconds"])
            self.assertEqual("selection_drop", controller.config["mode"])
            self.assertNotIn("indicators", controller.config)
            self.assertNotIn("queryUrl", json.loads((Path(directory) / "config.json").read_text()))
            controller.close()

    def test_old_protocol_can_connect_but_cannot_start(self):
        self.controller.connect(self.peer, "a" * 32)
        self.assertTrue(self.controller.state()["connected"])
        self.assertFalse(self.controller.state()["compatible"])
        with self.assertRaisesRegex(ValueError, "重新加载"):
            self.controller.start()
        self.controller.tick()
        self.assertFalse(self.peer.samples())

    def test_progress_detects_single_drop_before_cycle_finishes(self):
        self.start()
        self.controller.receive_result(self.peer, self.result())
        self.clock.advance(15)
        self.controller.tick()
        sample_id = self.controller.pending["id"]
        message = self.result(type="sample_progress", observations=self.rows((9,)))
        self.assertTrue(self.controller.receive_progress(self.peer, message))
        self.assertIsNotNone(self.controller.pending)
        self.assertEqual(sample_id, self.controller.pending["id"])
        self.assertEqual(1, self.controller.pending["accepted_rows"])
        self.assertEqual("global_refresh", self.controller.alarm["kind"])
        self.assertEqual(1, len(self.notifier.calls))
        self.controller.receive_result(self.peer, self.result(observations=[], scope={"categories": ["主修", "公共选修课"],
            "rowsSeen": 400, "enrolledExcluded": 13, "excluded": ["ORIGINAL"], "partial": True}))
        self.assertIsNone(self.controller.pending)
        self.assertIsNone(self.controller.last_error)
        self.assertEqual(self.clock() + 5, self.controller.next_sample)
        self.assertEqual(400, self.controller.state()["scope"]["rowsSeen"])
        self.assertTrue(self.controller.state()["scope"]["partial"])
        self.assertNotIn("enrolledExcluded", self.controller.state()["scope"])
        self.assertNotIn("excluded", self.controller.state()["scope"])

    def test_full_with_no_count_then_visible_numeric_fires_immediately(self):
        self.start()
        full = {**self.rows((10,))[0], "selection": None, "displayState": "full"}
        self.controller.receive_result(self.peer, self.result(observations=[full]))
        self.assertIsNone(self.controller.last_error)
        state = self.controller.state()["detector"]["indicators"][0]
        self.assertEqual("full", state["displayState"])
        self.assertIsNone(state["selection"])
        self.assertFalse(self.controller.alarm["active"])
        self.clock.advance(15)
        self.controller.tick()
        numeric = {**self.rows((10,))[0], "displayState": "numeric"}
        self.controller.receive_progress(self.peer, self.result(type="sample_progress", observations=[numeric]))
        self.assertEqual("global_refresh", self.controller.alarm["kind"])
        self.assertEqual(1, len(self.notifier.calls))
        self.assertIsNotNone(self.controller.pending)

    def test_unreliable_display_or_numeric_without_count_is_rejected(self):
        self.start()
        rows = self.rows()
        rows[0].update(selection=None, displayState="numeric")
        rows[1].update(displayState={"unknown": True})
        rows[2].update(selection=None, displayState="full", selectionAt=1)
        self.controller.receive_result(self.peer, self.result(observations=rows))
        self.assertIsNone(self.controller.last_success)
        self.assertEqual([], self.controller.state()["detector"]["indicators"])
        self.assertFalse(self.controller.alarm["active"])

    def test_unknown_display_breaks_full_to_numeric_baseline(self):
        self.start()
        self.controller.receive_progress(self.peer, self.result(type="sample_progress", observations=[
            {**self.rows((10,))[0], "selection": None, "displayState": "full"}]))
        self.clock.advance(1)
        self.controller.receive_progress(self.peer, self.result(type="sample_progress", observations=[
            {**self.rows((10,))[0], "selection": None, "displayState": "unknown"}]))
        self.clock.advance(1)
        self.controller.receive_progress(self.peer, self.result(type="sample_progress", observations=[
            {**self.rows((10,))[0], "displayState": "numeric"}]))
        self.assertFalse(self.controller.alarm["active"])
        self.assertEqual(2, self.controller.pending["accepted_rows"])

    def test_wave_progress_merges_evidence_without_second_alarm(self):
        self.start()
        self.controller.receive_result(self.peer, self.result())
        self.clock.advance(15)
        self.controller.tick()
        self.controller.receive_progress(self.peer, self.result(type="sample_progress", observations=self.rows((9,))))
        self.clock.advance(1)
        self.controller.receive_progress(self.peer, self.result(type="sample_progress", observations=self.rows((9, 19))[1:]))
        releases = [event for event in self.controller.events if event["kind"] == "global_refresh"]
        self.assertEqual(1, len(releases))
        self.assertEqual(1, len(self.notifier.calls))
        self.assertEqual(2, len(releases[0]["indicators"]))

    def test_invalid_progress_or_result_does_not_clear_or_zero_missing_rows(self):
        self.start()
        self.controller.receive_progress(self.peer, self.result(type="sample_progress"))
        self.assertFalse(self.controller.receive_progress(self.peer, self.result(id="wrong-id")))
        self.controller.receive_result(self.peer, self.result(observations=[]))
        self.assertIsNone(self.controller.last_error)
        self.clock.advance(15)
        self.controller.tick()
        self.controller.receive_result(self.peer, self.result(observations=[]))
        self.assertFalse(self.controller.alarm["active"])
        self.assertEqual([10, 20, 30], [item["selection"] for item in self.controller.state()["detector"]["indicators"]])

    def test_dynamic_batch_accepts_many_classes_and_numeric_count_strings(self):
        self.start()
        rows = [{"id": f"{index + 1:032X}", "code": "BATCH", "className": f"(2026-2027-1)-BATCH-{index}",
                 "name": "批量课程", "category": "任选", "selection": "10", "selectionAt": self.clock()}
                for index in range(500)]
        self.controller.receive_result(self.peer, self.result(observations=rows))
        state = self.controller.state()
        self.assertEqual(500, state["detector"]["coverage"]["total"])
        self.assertIsNone(state["lastError"])
        self.assertFalse(state["alarm"]["active"])
        self.clock.advance(15)
        self.controller.tick()
        self.controller.receive_result(self.peer, self.result(observations=[{}] * (MAX_OBSERVATIONS + 1)))
        self.assertEqual("dom", self.controller.last_error["kind"])

    def test_product_protocol_and_version_are_reported_and_legacy_is_rejected(self):
        self.assertEqual(json.loads((Path(__file__).resolve().parents[1] / "src/sjtu_course_watch/resources/extension/manifest.json").read_text())["version"], VERSION)
        self.assertEqual("catalog_monitor_v4", BRIDGE_PROTOCOL)
        self.controller.connect(self.peer, "a" * 32, "selection_drop_v1")
        self.assertFalse(self.controller.state()["compatible"])
        with self.assertRaises(ValueError):
            self.controller.start()
        self.assertFalse(self.controller.state()["running"])

    def test_stage_only_progress_updates_status_without_reading_success_or_scope_loss(self):
        self.start()
        c = self.controller
        c.receive_progress(self.peer, self.result(type="sample_progress"))
        old_success, old_scope = c.last_success, copy.deepcopy(c.scope)
        for index, step in enumerate(("category", "reset", "query", "more", "publish", "finish"), 1):
            self.clock.advance(1)
            message = {"id": c.pending["id"], "type": "sample_progress", "observations": [],
                       "scanStatus": {"category": "交叉课程", "step": step}}
            self.assertTrue(c.receive_progress(self.peer, message))
            state = c.state()
            self.assertEqual(old_success, state["lastSuccess"])
            self.assertEqual(old_scope, state["scope"])
            self.assertEqual(3, state["pending"]["accepted_rows"])
            self.assertEqual(1, state["pending"]["progressCount"])
            self.assertEqual(index, state["pending"]["elapsedSeconds"])
            self.assertEqual(self.clock(), state["pending"]["lastProgressAt"])
            self.assertEqual(message["scanStatus"], state["pending"]["scanStatus"])
        self.assertIsNone(c.last_error)

    def test_invalid_stage_status_is_ignored_without_throwing(self):
        self.start()
        c = self.controller
        for status in ({"step": []}, {"step": "submit"}, {"step": "query", "category": 42}, None):
            c.receive_progress(self.peer, {"id": c.pending["id"], "observations": [], "scanStatus": status})
        self.assertIsNone(c.state()["pending"]["scanStatus"])
        self.assertIsNone(c.state()["pending"]["lastProgressAt"])
        self.assertIsNone(c.last_success)
        self.assertEqual(0, c.pending["accepted_rows"])

    def test_progress_ranges_merge_and_empty_failure_scope_cannot_erase_them(self):
        self.start()
        c = self.controller
        c.receive_progress(self.peer, self.result(type="sample_progress", scope={"categories": ["主修"], "rowsSeen": 3}))
        c.receive_progress(self.peer, self.result(type="sample_progress", observations=[],
            scope={"categories": ["交叉"], "rowsSeen": 1}, scanStatus={"category": "交叉", "step": "query"}))
        self.clock.advance(12)
        c.receive_result(self.peer, self.result(observations=[], errors=[{"kind": "network", "message": "请求失败"}],
            scope={"categories": [], "rowsSeen": 0, "partial": True}))
        state = c.state()
        self.assertEqual({"categories": ["主修", "交叉"], "rowsSeen": 3, "partial": True}, state["scope"])
        self.assertEqual("failed", state["lastCycle"]["outcome"])
        self.assertEqual(3, state["lastCycle"]["acceptedRows"])
        self.assertEqual(12, state["lastCycle"]["durationSeconds"])
        self.assertEqual({"category": "交叉", "step": "query"}, state["lastCycle"]["scanStatus"])

    def test_budget_with_readings_is_normal_partial_completion_and_keeps_running(self):
        self.start()
        c = self.controller
        c.receive_progress(self.peer, self.result(type="sample_progress"))
        self.clock.advance(150)
        c.receive_result(self.peer, self.result(observations=[], scope={}, completionReason="budget",
            scanStatus={"category": "任选", "step": "more"}))
        self.assertTrue(c.running)
        self.assertIsNone(c.last_error)
        self.assertEqual("partial", c.last_cycle["outcome"])
        self.assertEqual("budget", c.last_cycle["completionReason"])
        self.assertEqual(150, c.last_cycle["durationSeconds"])
        self.assertEqual(3, c.last_cycle["acceptedRows"])
        self.assertEqual(3, c.scope["rowsSeen"])
        self.assertEqual(5, c.state()["retryInSeconds"])
        self.clock.advance(5)
        self.assertEqual(0, c.state()["retryInSeconds"])

    def test_budget_without_readings_records_failure_and_repeated_attempt_backs_off(self):
        self.start()
        c = self.controller
        for attempt in range(2):
            c.receive_progress(self.peer, {"id": c.pending["id"], "observations": [],
                "scanStatus": {"category": "主修", "step": "query"}})
            c.receive_result(self.peer, self.result(observations=[], scope={}, completionReason="budget"))
            self.assertIsNone(c.last_success)
            self.assertEqual("failed", c.last_cycle["outcome"])
            self.assertEqual("budget", c.last_cycle["completionReason"])
            self.assertEqual("dom", c.last_error["kind"])
            self.assertIsNone(c.recovery["completedAt"])
            if attempt == 0:
                self.assertFalse(c.alarm["active"])
                self.clock.advance(15)
                c.tick()
        self.assertTrue(c.running)
        self.assertTrue(c.alarm["active"])
        self.assertEqual(60, c.state()["retryInSeconds"])

    def test_reading_resumption_is_distinct_from_normal_cycle_recovery(self):
        self.start()
        c = self.controller
        c.receive_result(self.peer, self.result(observations=[], errors=[{"kind": "network", "message": "网络失败"}]))
        error_at = self.clock()
        self.clock.advance(15)
        c.tick()
        c.receive_progress(self.peer, self.result(type="sample_progress", observations=[]))
        self.assertIsNone(c.recovery["readingResumedAt"])
        c.receive_progress(self.peer, self.result(type="sample_progress"))
        resumed_at = self.clock()
        self.assertEqual(error_at, c.recovery["errorAt"])
        self.assertEqual(resumed_at, c.recovery["readingResumedAt"])
        self.assertIsNone(c.recovery["completedAt"])
        self.assertIsNotNone(c.last_error)
        self.clock.advance(2)
        c.receive_result(self.peer, self.result(observations=[], completionReason="budget", scope={}))
        self.assertIsNone(c.last_error)
        self.assertEqual(self.clock(), c.recovery["completedAt"])
        self.assertEqual(resumed_at, c.recovery["readingResumedAt"])
        self.assertEqual(0, c.failures)

    def test_final_failure_after_some_readings_does_not_claim_recovery(self):
        self.start()
        c = self.controller
        c._failure("network", "原故障")
        self.clock.advance(1)
        c.receive_progress(self.peer, self.result(type="sample_progress"))
        self.assertIsNotNone(c.recovery["readingResumedAt"])
        self.clock.advance(1)
        c.receive_result(self.peer, self.result(observations=[], errors=[{"kind": "network", "message": "新故障"}], scope={}))
        self.assertEqual("新故障", c.last_error["message"])
        self.assertEqual(self.clock(), c.recovery["errorAt"])
        self.assertIsNone(c.recovery["readingResumedAt"])
        self.assertIsNone(c.recovery["completedAt"])
        self.assertEqual("failed", c.last_cycle["outcome"])
        self.assertEqual(3, c.scope["rowsSeen"])

    def test_success_silences_only_matching_transient_failure_alarm(self):
        for kind in ("network", "dom", "disconnected"):
            with self.subTest(kind=kind):
                c = Controller(notifier=SilentNotifier(), clock=self.clock, monotonic=self.clock)
                peer = Peer()
                try:
                    c.connect(peer, "a" * 32, BRIDGE_PROTOCOL)
                    c.start()
                    c.tick()
                    c._failure(kind, "暂时故障")
                    c._failure(kind, "暂时故障")
                    self.assertTrue(c.alarm["active"])
                    self.clock.advance(1)
                    c.receive_result(peer, {"id": c.pending["id"], "observations": self.rows(), "errors": []})
                    self.assertIsNone(c.last_error)
                    self.assertFalse(c.alarm["active"])
                    self.assertEqual(1, c.notifier.acknowledged)
                finally:
                    c.close()

    def test_recovery_never_silences_refresh_auth_test_or_unrelated_new_alarm(self):
        for kind in ("global_refresh", "auth", "test", "dom"):
            with self.subTest(kind=kind):
                c = Controller(notifier=SilentNotifier(), clock=self.clock, monotonic=self.clock)
                peer = Peer()
                try:
                    c.connect(peer, "a" * 32, BRIDGE_PROTOCOL)
                    c.start()
                    c.tick()
                    c._failure("network", "网络故障")
                    self.clock.advance(1)
                    c.receive_progress(peer, {"id": c.pending["id"], "observations": self.rows()})
                    c._alert(kind, "新的提醒", "新事件", {"id": "new-refresh"} if kind == "global_refresh" else None)
                    c.receive_result(peer, {"id": c.pending["id"], "observations": [], "errors": []})
                    self.assertIsNone(c.last_error)
                    self.assertTrue(c.alarm["active"])
                    self.assertEqual(kind, c.alarm["kind"])
                    self.assertEqual(0, c.notifier.acknowledged)
                finally:
                    c.close()

    def test_old_reading_recovery_cannot_clear_a_newer_failure(self):
        self.start()
        c = self.controller
        c._failure("network", "故障一")
        c.receive_progress(self.peer, self.result(type="sample_progress"))
        self.clock.advance(1)
        c._failure("dom", "故障二")
        newest_id = c.last_error["id"]
        c.receive_result(self.peer, self.result(observations=[]))
        self.assertEqual(newest_id, c.last_error["id"])
        self.assertIsNone(c.recovery["completedAt"])
        self.assertTrue(c.alarm["active"])

    def test_delayed_readings_captured_before_failure_do_not_recover_that_failure(self):
        self.start()
        c = self.controller
        captured_before_fault = self.rows()
        self.clock.advance(1)
        c._failure("network", "当前网络故障")
        c._failure("network", "当前网络故障")
        self.clock.advance(1)
        c.receive_progress(self.peer, self.result(type="sample_progress", observations=captured_before_fault))
        self.assertIsNotNone(c.last_success)
        self.assertIsNone(c.recovery["readingResumedAt"])
        c.receive_result(self.peer, self.result(observations=[]))
        self.assertIsNotNone(c.last_error)
        self.assertIsNone(c.recovery["completedAt"])
        self.assertTrue(c.alarm["active"])

    def test_every_failure_is_logged_while_same_fault_has_single_ui_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            c = Controller(runtime=directory, notifier=SilentNotifier(), clock=self.clock, monotonic=self.clock)
            try:
                for _ in range(3):
                    c._failure("network", "重复网络错误")
                    self.clock.advance(1)
                entries = [json.loads(line) for line in (Path(directory) / "events.jsonl").read_text().splitlines()]
                self.assertEqual(3, len(entries))
                self.assertTrue(all(item["kind"] == "failure" and item["failureKind"] == "network" for item in entries))
                self.assertEqual(3, len({item["id"] for item in entries}))
                self.assertEqual(1, len(c.events))
                self.assertEqual(3, c.events[0]["occurrences"])
                self.assertEqual(entries[-1]["at"], c.events[0]["lastAt"])
                self.assertEqual(1, len(c.notifier.calls))
            finally:
                c.close()

    def test_stage_progress_does_not_extend_hard_deadline_and_late_result_is_ignored(self):
        self.start()
        c = self.controller
        c.receive_progress(self.peer, self.result(type="sample_progress"))
        late = self.result()
        self.clock.advance(179)
        c.heartbeat(self.peer)
        c.receive_progress(self.peer, {"id": c.pending["id"], "observations": [],
            "scanStatus": {"category": "任选", "step": "query"}})
        self.clock.advance(1)
        c.tick()
        self.assertFalse(c.running)
        self.assertEqual("failed", c.last_cycle["outcome"])
        self.assertEqual("timeout", c.last_cycle["completionReason"])
        self.assertEqual(180, c.last_cycle["durationSeconds"])
        self.assertEqual(3, c.last_cycle["acceptedRows"])
        before = copy.deepcopy(c.state())
        self.assertFalse(c.receive_result(self.peer, late))
        self.assertEqual(before["lastCycle"], c.state()["lastCycle"])
        self.assertEqual(3, c.scope["rowsSeen"])

    def test_cancelled_late_status_and_result_cannot_mutate_new_cycle(self):
        self.start()
        c = self.controller
        c.receive_progress(self.peer, self.result(type="sample_progress"))
        late = self.result(scanStatus={"category": "旧类别", "step": "finish"})
        c.stop()
        self.assertEqual("cancelled", c.last_cycle["outcome"])
        c.start()
        c.tick()
        before = copy.deepcopy(c.state())
        self.assertFalse(c.receive_progress(self.peer, late))
        self.assertFalse(c.receive_result(self.peer, late))
        self.assertEqual(before["scope"], c.state()["scope"])
        self.assertEqual(before["pending"], c.state()["pending"])

    def test_restart_does_not_restore_running_or_old_recovery_state(self):
        with tempfile.TemporaryDirectory() as directory:
            c = Controller(runtime=directory, notifier=SilentNotifier(), clock=self.clock, monotonic=self.clock)
            c._failure("network", "记录故障")
            c.running = True
            c.close()
            restarted = Controller(runtime=directory, notifier=SilentNotifier(), clock=self.clock, monotonic=self.clock)
            try:
                self.assertFalse(restarted.state()["running"])
                self.assertIsNone(restarted.state()["pending"])
                self.assertIsNone(restarted.state()["lastCycle"])
                self.assertEqual({"errorAt": None, "readingResumedAt": None, "completedAt": None}, restarted.state()["recovery"])
            finally:
                restarted.close()


class NativeAlarmTests(unittest.TestCase):
    def test_failed_afplay_reports_bounded_diagnostic_and_uses_selected_volume(self):
        with tempfile.TemporaryDirectory() as directory:
            sound = Path(directory) / "alarm.wav"
            sound.write_bytes(b"test")
            with patch("sjtu_course_watch.server.threading.Thread"):
                alarm = NativeAlarm(sound_path=sound)
            alarm.set_volume(85)
            alarm.resume()
            process = Mock()
            process.wait.return_value = 1
            process.poll.return_value = 1
            process.stderr = io.BytesIO(b"AudioQueueStart failed(-66680)" + b"x" * 6000)
            def end_loop(seconds):
                alarm.closed.set()
                return True
            with patch("sjtu_course_watch.server.sys.platform", "darwin"), patch("sjtu_course_watch.server.subprocess.Popen", return_value=process) as popen, patch.object(alarm.closed, "wait", side_effect=end_loop):
                alarm._loop()
            self.assertEqual(["/usr/bin/afplay", "-v", "0.85", str(sound)], popen.call_args.args[0])
            status = alarm.status()
            self.assertIn("AudioQueueStart failed(-66680)", status["soundError"])
            self.assertLess(len(status["soundError"]), 400)
            self.assertFalse(status["sounding"])
            alarm.close()

    def test_pause_terminates_audio_and_close_cleans_up(self):
        with patch("sjtu_course_watch.server.threading.Thread"):
            alarm = NativeAlarm()
        process = Mock()
        process.poll.return_value = None
        process.wait.return_value = -15
        alarm.audio_process = process
        alarm.resume()
        alarm.pause()
        process.terminate.assert_called_once()
        self.assertFalse(alarm.active.is_set())
        self.assertFalse(alarm.status()["sounding"])
        process.poll.return_value = -15
        alarm.close()
        self.assertTrue(alarm.closed.is_set())

    def test_mute_repeat_limit_and_desktop_notifier_priority(self):
        with tempfile.TemporaryDirectory() as directory:
            sound = Path(directory) / "alarm.wav"
            sound.write_bytes(b"test")
            with patch("sjtu_course_watch.server.threading.Thread"):
                alarm = NativeAlarm(sound_path=sound)
            alarm.set_settings({"volumePercent": 75, "muted": False, "repeatCount": 2, "systemNotification": True})
            received = []
            alarm.desktop_notifier = lambda title, message: (received.append((title, message)), True)[1]
            with patch("sjtu_course_watch.platform_services.start_notification") as os_notify:
                alarm.activate("课程提醒", "测试消息")
            self.assertEqual(received, [("课程提醒", "测试消息")])
            os_notify.assert_not_called()

            # Turning off systemNotification suppresses both desktop and OS notifications.
            alarm.set_settings({"volumePercent": 75, "muted": False, "repeatCount": 2, "systemNotification": False})
            with patch("sjtu_course_watch.platform_services.start_notification") as os_notify:
                alarm.activate("课程提醒", "静音通知")
            self.assertEqual(len(received), 1)
            os_notify.assert_not_called()

            # Repeat count stops audio after N completed playbacks.
            plays = []
            def fake_audio(path, percent):
                plays.append(percent)
                proc = Mock()
                proc.wait.return_value = 0
                proc.poll.return_value = 0
                proc.stderr = None
                return proc
            waits = {"n": 0}
            def stop_after_limit(seconds):
                waits["n"] += 1
                if waits["n"] >= 3:
                    alarm.closed.set()
                    return True
                return False
            with patch("sjtu_course_watch.server.sys.platform", "darwin"), \
                    patch("sjtu_course_watch.platform_services.start_audio", side_effect=fake_audio), \
                    patch.object(alarm.closed, "wait", side_effect=stop_after_limit):
                alarm._loop()
            self.assertEqual(plays, [75, 75])
            self.assertTrue(alarm.status()["repeatCompleted"])
            self.assertFalse(alarm.status()["sounding"])
            alarm.close()


class WebSocketClient:
    def __init__(self, port, origin="chrome-extension://" + "a" * 32):
        self.socket = socket.create_connection(("127.0.0.1", port), timeout=3)
        self.stream = self.socket.makefile("rb")
        key = base64.b64encode(b"0123456789abcdef").decode()
        request = (f"GET /bridge HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nOrigin: {origin}\r\n"
                   f"Upgrade: websocket\r\nConnection: keep-alive,Upgrade\r\nSec-WebSocket-Version: 13\r\n"
                   f"Sec-WebSocket-Key: {key}\r\n\r\n")
        self.socket.sendall(request.encode())
        self.status = self.stream.readline().decode().strip()
        self.headers = {}
        while True:
            line = self.stream.readline()
            if line == b"\r\n" or not line:
                break
            key, value = line.decode().split(":", 1)
            self.headers[key.lower()] = value.strip()

    def send(self, value, opcode=1, masked=True, final=True):
        payload = value if isinstance(value, bytes) else json.dumps(value).encode()
        size = len(payload)
        mask_flag = 128 if masked else 0
        first = (128 if final else 0) | opcode
        if size < 126:
            header = bytes([first, mask_flag | size])
        elif size <= 65535:
            header = bytes([first, mask_flag | 126]) + struct.pack("!H", size)
        else:
            header = bytes([first, mask_flag | 127]) + struct.pack("!Q", size)
        if masked:
            mask = b"abcd"
            payload = mask + bytes(value ^ mask[index % 4] for index, value in enumerate(payload))
        self.socket.sendall(header + payload)

    def receive(self):
        first, second = self.stream.read(2)
        length = second & 127
        if length == 126:
            length = struct.unpack("!H", self.stream.read(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", self.stream.read(8))[0]
        return first & 15, self.stream.read(length)

    def hello(self, token, protocol=BRIDGE_PROTOCOL, version=VERSION):
        self.send({"type": "hello", "token": token, "protocol": protocol, "version": version})
        opcode, body = self.receive()
        return opcode, json.loads(body) if opcode == 1 else body

    def close(self):
        try:
            self.socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.stream.close()
        self.socket.close()


class ReplyTests(unittest.TestCase):
    def test_idle_reset_is_ignored_but_processing_reset_is_not(self):
        from sjtu_course_watch.server import Handler
        client = object.__new__(Handler)
        client.rfile = Mock()
        client.rfile.readline.side_effect = ConnectionResetError()
        client.handle_one_request()
        self.assertTrue(client.close_connection)
        client.rfile.readline.side_effect = None
        client.rfile.readline.return_value = b"GET / HTTP/1.1\r\n"
        client.parse_request = Mock(side_effect=ConnectionResetError())
        with self.assertRaises(ConnectionResetError):
            client.handle_one_request()

    def test_disconnected_client_does_not_retry_or_hide_other_errors(self):
        from sjtu_course_watch.server import Handler
        for error in (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            for headers in (True, False):
                client = Mock(close_connection=False)
                target = client.end_headers if headers else client.wfile.write
                target.side_effect = error()
                Handler._reply(client, 200, {"ok": True})
                self.assertTrue(client.close_connection)
                self.assertEqual(client.wfile.write.call_count, 0 if headers else 1)
        client = Mock(close_connection=False)
        client.wfile.write.side_effect = OSError("unrelated failure")
        with self.assertRaisesRegex(OSError, "unrelated failure"):
            Handler._reply(client, 200, {"ok": True})


class HTTPAndBridgeTests(unittest.TestCase):
    def setUp(self):
        self.controller = Controller(notifier=SilentNotifier())
        self.server = WatchServer(self.controller, port=0)
        self.port = self.server.server_address[1]
        self.origin = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
        self.thread.start()
        self.clients = []

    def tearDown(self):
        self.controller.close()
        for client in self.clients:
            client.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def request(self, method, path, value=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        body = json.dumps(value or {}) if method == "POST" else None
        merged = {"Origin": self.origin, "X-Watch-Token": self.controller.token, "Content-Type": "application/json"}
        merged.update(headers or {})
        connection.request(method, path, body, merged)
        response = connection.getresponse()
        data = response.read()
        result = response.status, dict(response.getheaders()), json.loads(data)
        connection.close()
        return result

    def websocket(self, origin=None):
        client = WebSocketClient(self.port, origin=origin or "chrome-extension://" + "a" * 32)
        self.clients.append(client)
        return client

    def test_state_token_never_leaks_cross_origin_or_rebound_host(self):
        status, headers, data = self.request("GET", "/api/state")
        self.assertEqual(200, status)
        self.assertEqual(self.controller.token, data["token"])
        self.assertEqual("no-store", headers["Cache-Control"])
        for headers in ({"Origin": "https://evil.example"}, {"Host": "evil.example"}, {"Sec-Fetch-Site": "cross-site"}):
            status, response_headers, data = self.request("GET", "/api/state", headers=headers)
            self.assertEqual(403, status)
            self.assertNotIn("token", data)
            self.assertNotIn("Access-Control-Allow-Origin", response_headers)

    def test_mutations_require_origin_and_token(self):
        for headers in ({"Origin": "https://evil.example"}, {"X-Watch-Token": "bad"}, {"Origin": "null"}):
            self.assertEqual(403, self.request("POST", "/api/test-alarm", headers=headers)[0])
        self.assertFalse(self.controller.alarm["active"])
        self.assertEqual(200, self.request("POST", "/api/test-alarm")[0])
        self.assertTrue(self.controller.alarm["active"])
        self.assertEqual(200, self.request("POST", "/api/ack")[0])
        self.assertFalse(self.controller.alarm["active"])

    def test_alarm_settings_snooze_and_ring_now_endpoints(self):
        self.assertEqual(403, self.request("POST", "/api/alarm-settings", {"volumePercent": 70}, headers={"X-Watch-Token": "bad"})[0])
        status, headers, state = self.request("POST", "/api/alarm-settings", {"volumePercent": 70})
        self.assertEqual(200, status)
        self.assertEqual(70, state["alarmSettings"]["volumePercent"])
        self.assertEqual(400, self.request("POST", "/api/alarm-settings", {"volumePercent": 101})[0])
        self.assertEqual(400, self.request("POST", "/api/snooze", {"seconds": 60})[0])
        self.request("POST", "/api/test-alarm")
        state = self.request("POST", "/api/snooze", {"seconds": 60})[2]
        self.assertTrue(state["alarm"]["active"])
        self.assertFalse(state["alarm"]["sounding"])
        self.assertIsNotNone(state["alarm"]["snoozedUntil"])
        state = self.request("POST", "/api/ring-now")[2]
        self.assertTrue(state["alarm"]["sounding"])
        self.assertIsNone(state["alarm"]["snoozedUntil"])
        state = self.request("POST", "/api/ack")[2]
        self.assertFalse(state["alarm"]["sounding"])
        self.assertEqual(400, self.request("POST", "/api/ring-now")[0])

    def test_refresh_ack_endpoint_requires_exact_event_and_duplicate_is_harmless(self):
        c = self.controller
        c._alert("global_refresh", "刷新", "发现下降", {"id": "refresh-one"})
        payload = {"eventId": "refresh-one"}
        self.assertEqual(403, self.request("POST", "/api/ack-refresh", payload, {"X-Watch-Token": "wrong"})[0])
        for invalid in ({}, {"eventId": None}, {"eventId": ""}, {"eventId": "x" * 129},
                        {"eventId": "wrong"}, {"eventId": "refresh-one", "extra": True}):
            self.assertEqual(400, self.request("POST", "/api/ack-refresh", invalid)[0])
            self.assertTrue(c.alarm["active"])
        status, headers, state = self.request("POST", "/api/ack-refresh", payload)
        self.assertEqual(200, status)
        self.assertFalse(state["alarm"]["active"])
        self.assertIsNotNone(state["baselineReset"]["at"])
        self.assertEqual(state["baselineReset"]["at"], state["events"][0]["acknowledgedAt"])
        reset = state["baselineReset"]
        c._alert("global_refresh", "新刷新", "发现再次下降", {"id": "refresh-two"})
        status, headers, state = self.request("POST", "/api/ack-refresh", payload)
        self.assertEqual(200, status)
        self.assertEqual(reset, state["baselineReset"])
        self.assertEqual("refresh-two", state["alarm"]["eventId"])
        self.assertTrue(state["alarm"]["sounding"])
        status, headers, state = self.request("POST", "/api/ack")
        self.assertEqual(200, status)
        self.assertFalse(state["alarm"]["active"])
        self.assertIn("acknowledgedAt", state["events"][1])

    def test_only_alarm_audio_asset_is_served_and_cross_origin_is_rejected(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        connection.request("GET", "/assets/alarm.wav", headers={"Origin": self.origin})
        response = connection.getresponse()
        audio = response.read()
        self.assertEqual(200, response.status)
        self.assertEqual("audio/wav", response.getheader("Content-Type"))
        self.assertEqual(b"RIFF", audio[:4])
        connection.close()
        self.assertEqual(404, self.request("GET", "/assets/other.wav")[0])
        self.assertEqual(403, self.request("GET", "/assets/alarm.wav", headers={"Origin": "https://evil.example"})[0])

    def test_quit_requires_auth_and_stops_the_service_loop(self):
        self.assertEqual(403, self.request('POST','/api/quit',headers={'X-Watch-Token':'wrong'})[0])
        self.assertTrue(self.thread.is_alive())
        self.assertEqual(200, self.request('POST','/api/quit')[0])
        self.thread.join(timeout=2)
        self.assertFalse(self.thread.is_alive())

    def test_bounded_http_body_unknown_commands_and_configuration(self):
        self.assertEqual(400, self.request("POST", "/api/config", headers={"Content-Length": str(MAX_BODY + 1)})[0])
        self.assertEqual(404, self.request("POST", "/api/enroll")[0])
        self.assertEqual(400, self.request("POST", "/api/start", {"course": "x"})[0])
        self.assertEqual(400, self.request("POST", "/api/config", {"intervalSeconds": 0})[0])
        self.assertEqual(200, self.request("POST", "/api/config", {"intervalSeconds": 20})[0])

    def test_websocket_auth_and_unauthenticated_connection_cannot_replace(self):
        good = self.websocket()
        self.assertIn("101", good.status)
        opcode, value = good.hello(self.controller.token)
        self.assertEqual("hello_ack", value["type"])
        active_peer = self.controller.peer
        bad = self.websocket()
        opcode, value = bad.hello("bad-token")
        self.assertEqual(8, opcode)
        self.assertIs(active_peer, self.controller.peer)
        good.send(b"heartbeat", opcode=9)
        self.assertEqual((10, b"heartbeat"), good.receive())

    def test_websocket_origin_and_fixed_command_validation(self):
        bad = self.websocket("http://evil.example")
        self.assertIn("403", bad.status)
        good = self.websocket()
        good.hello(self.controller.token)
        good.send({"type": "enroll"})
        self.assertEqual(8, good.receive()[0])

    def test_bridge_diagnostic_keeps_metadata_but_not_payload_or_token(self):
        import time
        client = self.websocket()
        client.hello(self.controller.token)
        private = "synthetic-private-course-body"
        client.send({"type": "unsupported", "private": private})
        self.assertEqual(8, client.receive()[0])
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            with self.controller.lock:
                events = [event for event in self.controller.events if event.get("kind") == "bridge_diagnostic"]
            if events:
                break
            time.sleep(.01)
        self.assertTrue(events)
        diagnostic = events[-1]["transport"]
        self.assertEqual(diagnostic["outcome"], "protocol_error")
        self.assertEqual(diagnostic["localCode"], 1008)
        self.assertEqual(diagnostic["frames"], 2)
        serialized = json.dumps(events)
        self.assertNotIn(private, serialized)
        self.assertNotIn(self.controller.token, serialized)

    def test_legacy_hello_returns_incompatible_and_start_is_rejected(self):
        client = self.websocket()
        opcode, message = client.hello(self.controller.token, protocol=None)
        self.assertEqual(1, opcode)
        self.assertFalse(message["compatible"])
        self.assertEqual(BRIDGE_PROTOCOL, message["protocol"])
        self.assertIn("重新加载", message["message"])
        status, headers, state = self.request("GET", "/api/state")
        self.assertTrue(state["connected"])
        self.assertFalse(state["compatible"])
        self.assertEqual(400, self.request("POST", "/api/start")[0])
        self.assertFalse(self.controller.running)

    def test_state_reports_browser_component_version_from_authenticated_hello(self):
        client = self.websocket()
        client.hello(self.controller.token, version="2.0.1")
        state = self.request("GET", "/api/state")[2]
        self.assertEqual("2.0.1", state["extensionVersion"])
        self.assertEqual(VERSION, state["version"])
        self.assertTrue(state["compatible"], "Version diagnostics must not change wire protocol compatibility")

    def test_websocket_progress_updates_pending_without_finishing_cycle(self):
        client = self.websocket()
        client.hello(self.controller.token)
        self.request("POST", "/api/start")
        self.controller.tick()
        command = json.loads(client.receive()[1])
        timestamp = self.controller.clock()
        client.send({"type": "sample_progress", "id": command["id"], "observations": [{
            "id": "B" * 32, "code": "TEST", "className": "(2026-2027-1)-TEST-01", "name": "测试",
            "selection": 25, "selectionAt": timestamp, "category": "公共选修课"}],
            "scope": {"categories": ["公共选修课"], "rowsSeen": 1, "partial": True}})
        client.send({"type": "ping"})
        self.assertEqual("pong", json.loads(client.receive()[1])["type"])
        state = self.request("GET", "/api/state")[2]
        self.assertEqual(1, state["pending"]["accepted_rows"])
        self.assertEqual(1, state["detector"]["coverage"]["total"])
        client.send({"type": "sample_result", "id": command["id"], "observations": [], "errors": [],
                     "scope": {"categories": ["公共选修课"], "rowsSeen": 1, "partial": False}})
        client.send({"type": "ping"})
        self.assertEqual("pong", json.loads(client.receive()[1])["type"])
        state = self.request("GET", "/api/state")[2]
        self.assertIsNone(state["pending"])
        self.assertIsNone(state["lastError"])

    def test_websocket_rejects_unmasked_and_oversized_frames(self):
        client = self.websocket()
        client.hello(self.controller.token)
        client.send({"type": "ping"}, masked=False)
        self.assertEqual(8, client.receive()[0])
        second = self.websocket()
        second.hello(self.controller.token)
        second.socket.sendall(b"\x81\xff" + struct.pack("!Q", MAX_FRAME + 1))
        self.assertEqual(8, second.receive()[0])

    def test_fragmented_large_message_with_interleaved_heartbeat_over_socket(self):
        client = self.websocket()
        client.hello(self.controller.token)
        payload = json.dumps({'type': 'ping', 'synthetic': '中文' * 75000}, ensure_ascii=False).encode('utf-8')
        chunks = [payload[i:i + 65536] for i in range(0, len(payload), 65536)]
        for index, chunk in enumerate(chunks):
            client.send(chunk, opcode=1 if index == 0 else 0, final=index == len(chunks) - 1)
            if index == 0:
                client.send(b'control heartbeat', opcode=9)
                self.assertEqual(client.receive(), (10, b'control heartbeat'))
        self.assertEqual(json.loads(client.receive()[1])['type'], 'pong')
        self.assertTrue(self.controller.peer)
        self.assertEqual(self.controller.peer.fragmented_messages, 1)

    def test_fragmented_hello_is_accepted(self):
        client = self.websocket()
        hello = json.dumps({'type': 'hello', 'token': self.controller.token,
                            'version': VERSION, 'protocol': BRIDGE_PROTOCOL}).encode()
        client.send(hello[:30], final=False)
        client.send(hello[30:], opcode=0)
        self.assertEqual(json.loads(client.receive()[1])['type'], 'hello_ack')

    def test_stop_during_fragment_ignores_late_result(self):
        client = self.websocket()
        client.hello(self.controller.token)
        self.request('POST', '/api/start')
        self.controller.tick()
        command = json.loads(client.receive()[1])
        payload = json.dumps({'type': 'sample_result', 'id': command['id'], 'observations': [],
                              'errors': [{'kind': 'auth', 'message': 'late synthetic error'}]}).encode()
        client.send(payload[:40], final=False)
        client.send(b'barrier', opcode=9)
        self.assertEqual(client.receive(), (10, b'barrier'))
        self.assertEqual(self.request('POST', '/api/stop')[0], 200)
        client.send(payload[40:], opcode=0)
        client.send({'type': 'ping'})
        message = json.loads(client.receive()[1])
        if message['type'] == 'cancel':
            message = json.loads(client.receive()[1])
        self.assertEqual(message['type'], 'pong')
        self.assertFalse(self.controller.running)
        self.assertIsNone(self.controller.pending)
        self.assertIsNone(self.controller.last_error)

    def test_http_start_websocket_sample_and_reply(self):
        client = self.websocket()
        client.hello(self.controller.token)
        self.assertEqual(200, self.request("POST", "/api/start")[0])
        self.controller.tick()
        opcode, payload = client.receive()
        message = json.loads(payload)
        self.assertEqual("sample", message["type"])
        client.send({"type": "sample_result", "id": message["id"], "observations": [],
                     "errors": [{"kind": "auth", "message": "登录失效"}]})
        # A following pong is a processing barrier on the same socket.
        client.send({"type": "ping"})
        next_message = json.loads(client.receive()[1])
        if next_message["type"] == "cancel":
            next_message = json.loads(client.receive()[1])
        self.assertEqual("pong", next_message["type"])
        state = self.request("GET", "/api/state")[2]
        self.assertFalse(state["running"])
        self.assertTrue(state["authPaused"])
        self.assertEqual("auth", state["alarm"]["kind"])


if __name__ == "__main__":
    unittest.main()
