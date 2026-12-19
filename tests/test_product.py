"""Synthetic product tests: no school requests, no sound, no real user data."""
import copy
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest

from sjtu_course_watch.catalog import Catalog
from sjtu_course_watch.product import ProductController
from sjtu_course_watch.server import BRIDGE_PROTOCOL, WatchServer
from test_server import Clock, Peer, SilentNotifier
import test_server


CONTEXT = {"key": "1" * 64, "term": "2026-2027-1", "round": "测试轮次", "accountLabel": "测试用户"}
CATEGORIES = [{"id": "tab-a", "label": "公共选修课"}, {"id": "tab-b", "label": "主修课程"}]


def row(index=1, categories=None, complete=True):
    return {"id": f"{index:032x}", "code": f"TEST{index}", "name": f"测试课程{index}",
            "className": f"(2026-2027-1)-TEST{index}-01", "categoryIds": categories or ["tab-a"],
            "teachers": "张老师", "schedule": "周一 1-2 节", "location": "测试楼", "campus": "校区",
            "department": "测试学院", "credits": "2", "teachingLanguage": "中文", "courseType": "选修",
            "notes": "仅测试", "detailFields": {"选课备注": "测试备注"}, "selection": 20, "capacity": 20,
            "displayState": "full", "detailsComplete": complete, "observedAt": 1000}


def directory(courses=None, complete=True):
    return {"categories": CATEGORIES, "courses": courses if courses is not None else [row(), row(2, ["tab-b"])],
            "completedCategoryIds": ["tab-a", "tab-b"] if complete else [], "complete": complete}


class CatalogTests(unittest.TestCase):
    def test_round_window_keeps_only_valid_local_dates(self):
        from sjtu_course_watch.catalog import context
        window = {**CONTEXT, "startsAt":"2026-12-14 13:00:00", "endsAt":"2026-12-16 09:00:00"}
        self.assertEqual(context(window)["endsAt"], window["endsAt"])
        for value in ("2026-12-13 13:00:00", "2026-12-35 13:00:00", "", "not a timestamp"):
            self.assertNotIn("startsAt", context({**window, "endsAt":value}))

    def setUp(self):
        self.catalog = Catalog()
        self.catalog.context = CONTEXT

    def test_new_scope_remains_unread_on_restart(self):
        restored = Catalog()
        restored.load(self.catalog.snapshot())
        self.assertEqual(restored.status, "empty")
        self.assertEqual(restored.context, CONTEXT)
        self.assertFalse(restored.courses)
        with self.assertRaises(ValueError):
            restored.resolve({"categoryIds": [], "classIds": []})

    def test_interrupted_or_populated_scope_cannot_appear_unread(self):
        for status in ("partial", "syncing", "error"):
            restored = Catalog()
            restored.load({**self.catalog.snapshot(), "status": status})
            self.assertEqual(restored.status, "partial")
        self.catalog.merge(directory(), 1000)
        restored = Catalog()
        restored.load({**self.catalog.snapshot(), "status": "empty"})
        self.assertEqual(restored.status, "partial")
        self.assertEqual(len(restored.courses), 2)

    def test_failed_merge_preserves_nested_records_and_completion(self):
        self.catalog.merge(directory([row()], False), 1000)
        before = self.catalog.snapshot()
        batch = directory([row(categories=['tab-b'])], False)
        batch['completedCategoryIds'] = ['tab-a', 'missing-category']
        with self.assertRaises(ValueError):
            self.catalog.merge(batch, 1001)
        self.assertEqual(self.catalog.snapshot(), before)

    def test_public_snapshot_and_input_do_not_alias_stored_details(self):
        batch = directory()
        self.catalog.merge(batch, 1000)
        batch['courses'][0]['detailFields']['选课备注'] = 'input changed'
        view = self.catalog.snapshot()
        view['courses'][0]['detailFields']['选课备注'] = 'view changed'
        view['courses'][0]['categoryIds'].append('missing')
        self.assertEqual(self.catalog.courses[row()['id']]['detailFields']['选课备注'], '测试备注')
        self.assertEqual(self.catalog.courses[row()['id']]['categoryIds'], ['tab-a'])

    def test_unchanged_metadata_batch_does_not_require_disk_rewrite(self):
        self.assertTrue(self.catalog.merge(directory([row()], False), 1000))
        self.assertFalse(self.catalog.merge({'categories': CATEGORIES, 'courses': []}, 1001))
        self.assertTrue(self.catalog.merge({'completedCategoryIds': ['tab-a']}, 1002))
        changed = row(); changed['selection'] = 19
        self.assertTrue(self.catalog.merge({'courses': [changed]}, 1003))

    def test_multiple_categories_and_explicit_classes_form_union(self):
        self.catalog.merge(directory(), 1000)
        chosen, resolved = self.catalog.resolve({"categoryIds": ["tab-a"], "classIds": [row()["id"], row(2)["id"]]})
        self.assertEqual(chosen["resolvedCount"], 2)
        self.assertEqual(resolved, {row()["id"], row(2)["id"]})

    def test_class_repeated_in_categories_keeps_both_relationships(self):
        self.catalog.merge(directory([row()], False), 1000)
        self.catalog.merge(directory([row(categories=["tab-b"])], True), 1001)
        self.assertEqual(len(self.catalog.courses), 1)
        self.assertEqual(self.catalog.courses[row()["id"]]["categoryIds"], ["tab-a", "tab-b"])

    def test_same_teacher_and_time_different_classes_are_not_collapsed(self):
        self.catalog.merge(directory(), 1000)
        self.assertEqual(len(self.catalog.courses), 2)

    def test_composite_school_identifiers_preserve_case_and_support_selection_and_restore(self):
        item = row()
        item["id"] = "2026202701DEMO100101"
        second = row(2)
        second["id"] = "2026202701demo100101"
        self.catalog.merge(directory([item, second]), 1000)
        restored = Catalog()
        restored.load(self.catalog.snapshot())
        self.assertEqual(set(restored.courses), {item["id"], second["id"]})
        chosen, resolved = restored.resolve({"categoryIds": [], "classIds": [item["id"]]})
        self.assertEqual(resolved, {item["id"]})
        self.assertEqual(chosen["resolvedCount"], 1)

    def test_unsafe_or_unbounded_identifiers_are_rejected(self):
        for invalid in (None, [], "", "a" * 129, "id with spaces", "../course", '<script>', "中文", "-leading"):
            with self.subTest(identifier=invalid):
                item = row()
                item["id"] = invalid
                with self.assertRaises(ValueError):
                    self.catalog.merge(directory([item]), 1000)
        self.assertEqual(self.catalog.courses, {})

    def test_partial_details_cannot_be_called_complete(self):
        with self.assertRaises(ValueError):
            self.catalog.merge(directory([row(complete=False)]), 1000)
        self.assertEqual(self.catalog.courses, {})

    def test_missing_category_completion_is_not_complete(self):
        value = directory()
        value["completedCategoryIds"] = ["tab-a"]
        with self.assertRaises(ValueError):
            self.catalog.merge(value, 1000)

    def test_valid_empty_category_catalog_is_complete(self):
        self.catalog.merge(directory([]), 1000)
        self.assertEqual(self.catalog.status, "complete")
        self.assertEqual(len(self.catalog.courses), 0)

    def test_partial_directory_not_selectable(self):
        self.catalog.merge(directory(complete=False), 1000)
        with self.assertRaises(ValueError):
            self.catalog.resolve({"categoryIds": ["tab-a"], "classIds": []})

    def test_unknown_class_or_category_rejected(self):
        self.catalog.merge(directory(), 1000)
        for value in ({"categoryIds": ["other"], "classIds": []}, {"categoryIds": [], "classIds": ["f" * 32]}):
            with self.assertRaises(ValueError):
                self.catalog.resolve(value)

    def test_unknown_count_is_preserved_not_zero(self):
        value = row()
        value.update(selection=None, capacity=None, displayState="unknown")
        self.catalog.merge(directory([value]), 1000)
        self.assertIsNone(self.catalog.courses[value["id"]]["selection"])

    def test_action_tokens_never_persist(self):
        value = row()
        value.update(do_jxb_id="do-not-store", csrf="do-not-store")
        value["detailFields"].update(password="do-not-store", do_jxb_id="do-not-store", sessionToken="do-not-store")
        self.catalog.merge(directory([value]), 1000)
        self.assertNotIn("do-not-store", json.dumps(self.catalog.snapshot()))

    def test_restore_validates_partial_data_and_complete_data(self):
        self.catalog.merge(directory(), 1000)
        restored = Catalog()
        restored.load(self.catalog.snapshot())
        self.assertEqual(restored.snapshot(), self.catalog.snapshot())


class ProductTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.notifier = SilentNotifier()
        self.controller = ProductController(notifier=self.notifier, clock=self.clock, monotonic=self.clock)
        self.peer = Peer()
        self.controller.connect(self.peer, "a" * 32, BRIDGE_PROTOCOL)

    def tearDown(self):
        self.controller.close()

    def message(self, **values):
        result = {"id": self.controller.pending["id"], "context": CONTEXT, "errors": [], "observations": [],
                  "scope": {"categories": ["公共选修课", "主修课程"], "rowsSeen": 2, "partial": False},
                  "completionReason": "complete"}
        result.update(values)
        return result

    def sync(self):
        self.controller.sync_catalog()
        self.controller.tick()
        self.controller.receive_result(self.peer, self.message(catalog=directory()))

    def start(self, categories=None, classes=None):
        self.sync()
        self.controller.set_targets({"categoryIds": categories if categories is not None else ["tab-a"], "classIds": classes or []})
        self.controller.start()
        self.controller.tick()

    def observation(self, index=1, **updates):
        value = {"id": row(index)["id"], "categoryId": "tab-a" if index == 1 else "tab-b",
                 "selection": 19, "capacity": 20, "displayState": "numeric", "selectionAt": self.clock()}
        value.update(updates)
        return value

    def test_missing_target_is_partial_until_a_fresh_reading_arrives(self):
        self.start(categories=["tab-a", "tab-b"])
        full = lambda i: self.observation(i, selection=20, displayState="full")
        self.controller.receive_result(self.peer, self.message(observations=[full(1)]))
        state = self.controller.state()
        self.assertEqual(state["unconfirmedIds"], [row(2)["id"]])
        self.assertEqual(state["lastCycle"]["outcome"], "partial")
        self.assertEqual(state["events"][-1]["title"], "部分教学班未确认")
        self.assertFalse(state["alarm"]["active"])
        self.clock.advance(15)
        self.controller.tick()
        self.controller.receive_result(self.peer, self.message(observations=[full(1), full(2)]))
        self.assertEqual(self.controller.state()["unconfirmedIds"], [])
        self.assertEqual(self.controller.last_cycle["outcome"], "complete")

    def test_failed_or_timed_out_monitor_drops_coverage_before_retry(self):
        for failure in ("timeout", "network"):
            with self.subTest(failure=failure):
                self.start(categories=["tab-a", "tab-b"])
                epoch = self.peer.samples()[-1]["config"]["sweepEpoch"]
                self.controller.receive_progress(self.peer, self.message(
                    observations=[self.observation(1, selection=20, displayState="full")]))
                if failure == "timeout":
                    self.clock.advance(181)
                    self.controller.heartbeat(self.peer)
                    self.controller.tick()
                else:
                    self.controller.receive_result(self.peer, self.message(
                        errors=[{"kind": "network", "message": "test"}]))
                self.clock.advance(31)
                self.controller.heartbeat(self.peer)
                self.controller.tick()
                self.assertGreater(self.peer.samples()[-1]["config"]["sweepEpoch"], epoch)
                self.controller.receive_result(self.peer, self.message(
                    observations=[self.observation(2, selection=20, displayState="full")]))
                self.assertEqual(self.controller.state()["unconfirmedIds"], [row(1)["id"]])
                self.controller.stop()

    def test_budget_continuation_counts_both_batches_without_false_missing_targets(self):
        self.start(categories=["tab-a", "tab-b"])
        epoch = self.peer.samples()[-1]["config"]["sweepEpoch"]
        for i, reason in [(1, "budget"), (2, "complete")]:
            self.assertEqual(self.peer.samples()[-1]["config"]["sweepEpoch"], epoch)
            self.controller.receive_result(self.peer, self.message(
                completionReason=reason, observations=[self.observation(i, selection=20, displayState="full")]))
            self.assertFalse(self.controller.state()["unconfirmedIds"])
            self.clock.advance(15)
            self.controller.tick()
        self.assertEqual(self.controller.last_cycle["uniqueTargets"], 2)
        self.assertEqual(self.controller.last_cycle["outcome"], "complete")

    def test_completed_monitor_queries_enter_timeline_once(self):
        self.start()
        self.assertFalse(any(e.get("kind") == "monitor_cycle" for e in self.controller.events))
        message = self.message(observations=[self.observation(selection=20, displayState="full")])
        self.clock.advance(7)
        self.controller.receive_result(self.peer, message)
        cycles = [e for e in self.controller.events if e.get("kind") == "monitor_cycle"]
        self.assertEqual(len(cycles), 1)
        self.assertEqual(cycles[0]["title"], "查询完成")
        self.assertEqual(cycles[0]["message"], "1 个教学班  7 秒")
        self.controller.receive_result(self.peer, message)
        self.assertEqual(len([e for e in self.controller.events if e.get("kind") == "monitor_cycle"]), 1)

    def test_monitor_timer_freezes_on_stop_and_resets_on_next_start(self):
        self.assertEqual(self.controller.state()["monitorTimer"], {"elapsedSeconds": 0, "active": False})
        self.start()
        self.clock.advance(12.5)
        self.assertEqual(self.controller.state()["monitorTimer"], {"elapsedSeconds": 12.5, "active": True})
        self.controller.stop()
        self.clock.advance(20)
        self.assertEqual(self.controller.state()["monitorTimer"], {"elapsedSeconds": 12.5, "active": False})
        self.controller.start()
        self.assertEqual(self.controller.state()["monitorTimer"], {"elapsedSeconds": 0, "active": True})

    def test_monitor_timer_freezes_when_target_found_and_ack_preserves_duration(self):
        self.start()
        self.clock.advance(7)
        self.controller.receive_result(self.peer, self.message(observations=[self.observation()]))
        self.assertEqual(self.controller.state()["monitorTimer"], {"elapsedSeconds": 7, "active": False})
        self.clock.advance(30)
        self.controller.acknowledge(self.controller.alarm["eventId"])
        self.assertEqual(self.controller.state()["monitorTimer"], {"elapsedSeconds": 7, "active": False})

    def test_no_activity_on_connect_and_requires_catalog_and_selection(self):
        self.controller.tick()
        self.assertEqual(self.peer.samples(), [])
        with self.assertRaises(ValueError):
            self.controller.start()
        self.sync()
        with self.assertRaises(ValueError):
            self.controller.start()

    def test_catalog_complete_updates_session_without_alarm(self):
        self.sync()
        state = self.controller.state()
        self.assertEqual(state["catalog"]["status"], "complete")
        self.assertEqual(state["session"]["status"], "valid")
        self.assertEqual(state["activity"], "idle")
        self.assertFalse(state["alarm"]["active"])

    def test_initially_available_target_rings_then_ack_stops_and_retains_queue(self):
        self.start()
        stale = self.message(observations=[self.observation()])
        self.controller.receive_progress(self.peer, stale)
        self.assertTrue(self.controller.alarm["active"])
        self.assertEqual(self.controller.activity, "alert")
        self.assertFalse(self.controller.running)
        self.assertIsNone(self.controller.pending)
        self.assertEqual(self.peer.sent[-1]["type"], "cancel")
        self.assertNotIn("本次监测已暂停", self.controller.alarm["message"])
        event_id = self.controller.alarm["eventId"]
        self.controller.acknowledge(event_id)
        self.assertFalse(self.controller.alarm["active"])
        self.assertEqual(self.controller.targets["resolvedCount"], 1)
        self.assertEqual(self.controller.activity, "idle")
        self.assertFalse(self.controller.receive_progress(self.peer, stale))
        self.clock.advance(30)
        self.controller.tick()
        self.assertEqual(len(self.peer.samples()), 2)
        self.controller.start()
        self.assertTrue(self.controller.running)
        self.assertEqual(self.controller.targets["resolvedCount"], 1)

    def test_newest_reading_per_class_wins_before_deciding_to_alert(self):
        self.start()
        first = self.observation(selectionAt=self.clock()-1)
        latest = self.observation(selection=20, displayState="full")
        self.controller.receive_result(self.peer, self.message(observations=[first, latest]))
        self.assertFalse(self.controller.alarm["active"])
        self.assertEqual(self.controller.observations[first["id"]]["displayState"], "full")
        self.assertEqual(self.controller.last_cycle["acceptedRows"], 1)

    def test_invalid_batch_does_not_publish_a_partial_snapshot(self):
        self.start(categories=["tab-a", "tab-b"])
        batch = [self.observation(), self.observation(2, capacity=0)]
        self.controller.receive_result(self.peer, self.message(observations=batch))
        self.assertFalse(self.controller.alarm["active"])
        self.assertEqual(self.controller.observations, {})
        self.assertEqual(self.controller.last_cycle["acceptedRows"], 0)

    def test_equal_time_conflicts_do_not_ring(self):
        self.start()
        batch = [self.observation(), self.observation(selection=20, displayState="full")]
        self.controller.receive_result(self.peer, self.message(observations=batch))
        self.assertFalse(self.controller.alarm["active"])
        self.assertEqual(self.controller.last_error["kind"], "dom")

    def test_failure_and_numeric_data_in_one_response_never_ring(self):
        self.start()
        self.controller.receive_result(self.peer, self.message(
            errors=[{"kind": "network", "message": "模拟网络断开"}], observations=[self.observation()]))
        self.assertFalse(self.controller.alarm["active"])
        self.assertEqual(self.controller.observations, {})

    def test_class_identity_mismatch_never_triggers_an_availability_alert(self):
        for field in ("code", "className"):
            with self.subTest(field=field):
                self.start()
                obs = self.observation(**{field:"OTHER"})
                self.controller.receive_result(self.peer, self.message(observations=[obs]))
                self.assertNotEqual(self.controller.alarm["kind"], "availability")
                self.assertFalse(self.controller.observations)
                self.controller.stop()

    def test_notification_uses_roster_without_portal_titles(self):
        self.start()
        obs = self.observation(teachers="【张三、李四】\n讲师、教授")
        self.controller.receive_result(self.peer, self.message(observations=[obs]))
        self.assertIn("张三、李四", self.controller.alarm["message"])
        self.assertNotIn("教授", self.controller.alarm["message"])
        self.assertEqual(self.controller.alarm["courses"][0]["teachers"], obs["teachers"])

    def test_availability_evidence_uses_fresh_teacher_and_time_without_mutating_cache(self):
        self.start()
        obs = self.observation(code=row()["code"], className=row()["className"],
                               teachers="李老师", schedule="周三 3-4 节", location="新教室",
                               unrelated="not part of the observation")
        self.controller.receive_result(self.peer, self.message(observations=[obs]))
        alert = self.controller.alarm["courses"][0]
        for field in ("teachers", "schedule", "location"):
            self.assertEqual(alert[field], obs[field])
            self.assertEqual(self.controller.catalog.courses[row()["id"]][field], row()[field])
        summary = self.controller.state()["observations"][0]
        self.assertEqual(summary["teachingChanges"], {k: obs[k] for k in ("teachers", "schedule", "location")})
        self.assertNotIn("unrelated", alert)
        self.assertEqual(alert["detailFields"]["上课时间"], obs["schedule"])
        self.assertEqual(self.controller.events[-1]["courses"][0]["teachers"], "李老师")

    def test_alarm_evidence_replaces_cached_detail_counts_without_mutating_catalog(self):
        self.start()
        key = row()["id"]
        cached = self.controller.catalog.courses[key]["detailFields"]
        cached.update({"已选人数": "20", "容量": "20", "已选/容量": "已满"})
        self.controller.receive_result(self.peer, self.message(observations=[self.observation()]))
        live = self.controller.alarm["courses"][0]["detailFields"]
        self.assertNotIn("teachingChanges", self.controller.state()["observations"][0])
        self.assertEqual(live["已选人数"], "19")
        self.assertNotIn("已选/容量", live)
        self.assertEqual(cached["已选人数"], "20")

    def test_full_to_numeric_alert_after_valid_full_sample(self):
        self.start()
        self.controller.receive_result(self.peer, self.message(observations=[self.observation(selection=20, displayState="full")]))
        self.assertFalse(self.controller.alarm["active"])
        self.clock.advance(15)
        self.controller.tick()
        self.controller.receive_result(self.peer, self.message(observations=[self.observation()]))
        self.assertEqual(self.controller.alarm["kind"], "availability")

    def test_composite_class_id_round_trips_through_target_command_and_alert(self):
        self.controller.sync_catalog()
        self.controller.tick()
        item = row()
        item["id"] = "2026202701DEMO100101"
        self.controller.receive_result(self.peer, self.message(catalog=directory([item])))
        self.controller.set_targets({"categoryIds": [], "classIds": [item["id"]]})
        self.controller.start()
        self.controller.tick()
        self.assertEqual(self.peer.samples()[-1]["config"]["targetCourses"][0]["id"], item["id"])
        self.controller.receive_result(self.peer, self.message(observations=[self.observation(id=item["id"])]))
        self.assertEqual(self.controller.alarm["kind"], "availability")
        self.assertEqual(self.controller.alarm["courses"][0]["id"], item["id"])

    def test_unselected_available_class_never_alerts(self):
        self.start()
        self.controller.receive_result(self.peer, self.message(observations=[self.observation(2), self.observation(selection=20, displayState="full")]))
        self.assertFalse(self.controller.alarm["active"])

    def test_unknown_invalid_capacity_and_stale_reads_never_alert(self):
        for changes in ({"displayState": "unknown", "selection": None}, {"capacity": 0}, {"capacity": None},
                        {"selectionAt": self.clock() - 30}, {"selection": 21}, {"categoryId": "other"}):
            with self.subTest(changes=changes):
                self.start()
                self.controller.receive_result(self.peer, self.message(observations=[self.observation(**changes)]))
                self.assertFalse(self.controller.alarm["active"])
                self.controller.stop()

    def test_count_confirmed_unknown_round_observations_succeed_without_alarm(self):
        # Lottery ("海选") rounds report live selection & capacity with displayState="unknown".
        # They must confirm coverage cleanly without firing false errors or alarms.
        self.start(categories=["tab-a"])
        obs = self.observation(1, selection=42, capacity=35, displayState="unknown")
        self.controller.receive_result(self.peer, self.message(observations=[obs]))
        state = self.controller.state()
        self.assertFalse(state["alarm"]["active"])
        self.assertEqual(state["unconfirmedIds"], [])
        self.assertEqual(state["lastCycle"]["outcome"], "complete")
        self.assertIsNone(state["lastError"])
        self.assertEqual(state["observations"][0]["selection"], 42)
        self.assertEqual(state["observations"][0]["capacity"], 35)

    def previous_alert(self):
        self.start()
        self.controller.receive_result(self.peer, self.message(observations=[self.observation()]))
        event = self.controller.alarm["eventId"]
        self.controller.acknowledge(event)
        self.assertIn("测试课程1", json.dumps(self.controller.state(), ensure_ascii=False))
        return event

    def assert_no_previous_alert(self, event, last_success=None):
        state = self.controller.state()
        payload = json.dumps(state, ensure_ascii=False)
        self.assertNotIn("测试课程1", payload, "prior course leaked into new session")
        self.assertNotIn(event, payload)
        self.assertEqual(state["lastSuccess"], last_success)
        self.assertEqual(state["monitorTimer"]["elapsedSeconds"], 0)
        self.assertEqual(state["targets"]["resolvedCount"], 0)
        self.assertEqual(state["observations"], [])
        self.assertEqual(self.controller.catalog_cache, {})

    def test_session_change_isolates_records_but_rechecking_same_context_keeps_them(self):
        event = self.previous_alert()
        for key in (CONTEXT["key"], "2" * 64):
            self.controller.check_session()
            self.controller.tick()
            self.controller.receive_result(self.peer, self.message(context={**CONTEXT, "key": key}))
            if key == CONTEXT["key"]:
                self.assertTrue(any(e.get("id") == event for e in self.controller.state()["events"]))
        self.assert_no_previous_alert(event)

    def test_directory_change_isolates_previous_alert(self):
        event = self.previous_alert()
        self.clock.advance(3)
        self.controller.sync_catalog()
        self.controller.tick()
        self.controller.receive_result(self.peer, self.message(
            context={**CONTEXT, "key": "2" * 64}, catalog=directory([row(3)])))
        self.assert_no_previous_alert(event, self.clock())
        self.assertIn(row(3)["id"], self.controller.catalog.courses)

    def test_mid_monitor_change_isolates_alert_but_keeps_new_warning(self):
        event = self.previous_alert()
        self.controller.start()
        self.controller.tick()
        self.controller.receive_progress(self.peer, self.message(context={**CONTEXT, "key": "2" * 64}))
        self.assert_no_previous_alert(event)
        self.assertEqual(self.controller.alarm["kind"], "auth")
        self.assertTrue(self.controller.alarm["active"])

    def test_context_change_discards_catalog_and_stops(self):
        self.start()
        self.controller.receive_progress(self.peer, self.message(context={**CONTEXT, "key": "2" * 64}, observations=[self.observation()]))
        self.assertEqual(self.controller.session["status"], "context_changed")
        self.assertEqual(len(self.controller.catalog.courses), 0)
        self.assertFalse(self.controller.running)
        self.assertEqual(self.controller.targets["resolvedCount"], 0)
        self.assertNotEqual(self.controller.alarm["kind"], "availability")

    def test_auth_error_takes_priority_over_numeric_data(self):
        self.start()
        self.controller.receive_result(self.peer, self.message(errors=[{"kind": "auth", "message": "登录过期"}], observations=[self.observation()]))
        self.assertEqual(self.controller.session["status"], "expired")
        self.assertEqual(self.controller.alarm["kind"], "auth")
        self.assertFalse(self.controller.running)

    def test_missing_context_does_not_adopt_old_session(self):
        self.start()
        message = self.message(observations=[self.observation()])
        del message["context"]
        self.controller.receive_result(self.peer, message)
        self.assertFalse(self.controller.alarm["active"])
        self.assertEqual(self.controller.last_error["kind"], "dom")

    def test_old_ack_does_not_close_later_alarm(self):
        self.start()
        self.controller.receive_result(self.peer, self.message(observations=[self.observation()]))
        first = self.controller.alarm["eventId"]
        self.controller.acknowledge(first)
        self.controller.set_targets({"categoryIds": ["tab-a"], "classIds": []})
        self.controller.start()
        self.controller.tick()
        self.controller.receive_result(self.peer, self.message(observations=[self.observation()]))
        second = self.controller.alarm["eventId"]
        self.assertNotEqual(first, second)
        self.controller.acknowledge(first)
        self.assertTrue(self.controller.alarm["active"])
        with self.assertRaises(ValueError):
            self.controller.acknowledge("wrong")

    def test_large_category_command_omits_redundant_class_payload(self):
        self.start(classes=[row()["id"], row(2)["id"]])
        config = self.peer.samples()[-1]["config"]
        self.assertEqual(config["mode"], "availability")
        self.assertEqual([v["id"] for v in config["targetCourses"]], [row(2)["id"]])
        self.assertEqual(config["expectedContextKey"], CONTEXT["key"])

    def test_exhausted_detail_retry_retires_catalog_without_pruning_targets(self):
        self.sync()
        self.controller.set_targets({"categoryIds": [], "classIds": [row()["id"]]})
        before = copy.deepcopy(self.controller.targets)
        self.controller.sync_catalog(refresh_details=True)
        self.controller.tick()
        old_run = self.controller.catalog_run_id
        late = self.message(catalog=directory([]))
        self.controller.receive_result(self.peer, self.message(catalog=directory([], False),
            errors=[{"kind": "catalog_exhausted", "message": "private fixture"}]))
        self.assertEqual(self.controller.activity, "idle")
        self.assertIsNone(self.controller.catalog_run_id)
        self.assertEqual(self.controller.catalog.status, "error")
        self.assertIn("连续三次", self.controller.catalog.error)
        self.assertNotIn("private fixture", self.controller.catalog.error)
        self.assertEqual(self.controller.targets, before)
        self.assertFalse(self.controller.receive_result(self.peer, late))
        self.clock.advance(300)
        self.controller.heartbeat(self.peer)
        self.controller.tick()
        self.assertIsNone(self.controller.pending)
        self.sync()
        self.assertNotEqual(self.controller.catalog_run_id, old_run)
        self.assertEqual(self.controller.catalog.status, "complete")
        self.assertEqual(self.controller.targets, before)

    def test_partial_catalog_continues_without_calling_it_complete(self):
        self.controller.sync_catalog()
        self.controller.tick()
        run_id = self.peer.samples()[-1]["config"]["catalogRunId"]
        self.controller.receive_result(self.peer, self.message(catalog=directory(complete=False), completionReason="budget"))
        self.assertNotEqual(self.controller.catalog.status, "complete")
        self.assertEqual(self.controller.activity, "catalog")
        self.clock.advance(1)
        self.controller.tick()
        self.assertEqual(self.peer.samples()[-1]["config"]["catalogRunId"], run_id)
        self.controller.receive_result(self.peer, self.message(catalog=directory()))
        self.assertEqual(self.controller.catalog.status, "complete")

    def test_rejected_catalog_batch_stops_run_and_cannot_complete_with_missing_rows(self):
        self.controller.sync_catalog()
        self.controller.tick()
        bad = row()
        bad["teachers"] = "长" * 1001
        late = self.message(catalog=directory([]))
        self.controller.receive_progress(self.peer, self.message(catalog=directory([bad], False)))
        self.assertEqual(self.controller.catalog.status, "error")
        self.assertIsNone(self.controller.catalog_run_id)
        self.assertEqual(self.controller.activity, "idle")
        self.assertFalse(self.controller.receive_result(self.peer, late))
        self.clock.advance(30)
        self.controller.tick()
        self.assertIsNone(self.controller.pending)
        self.assertNotEqual(self.controller.catalog.status, "complete")

    def test_late_available_progress_after_deadline_before_tick_never_alerts(self):
        self.start()
        delayed = self.message(observations=[self.observation()])
        self.clock.advance(181)
        self.assertFalse(self.controller.receive_progress(self.peer, delayed))
        self.assertIsNone(self.controller.pending)
        self.assertNotEqual(self.controller.alarm["kind"], "availability")

    def test_catalog_disconnect_invalidates_unacknowledged_browser_cursor(self):
        self.controller.sync_catalog()
        self.controller.tick()
        run_id = self.controller.catalog_run_id
        late = self.message(catalog=directory([]))
        self.controller.disconnect(self.peer)
        self.assertIsNone(self.controller.catalog_run_id)
        self.assertEqual(self.controller.catalog.status, "error")
        replacement = Peer()
        self.controller.connect(replacement, "a" * 32, BRIDGE_PROTOCOL)
        self.assertFalse(self.controller.receive_result(replacement, late))
        self.controller.acknowledge()
        self.controller.sync_catalog()
        self.assertNotEqual(self.controller.catalog_run_id, run_id)

    def test_catalog_timeout_cannot_resume_unknown_cursor(self):
        self.controller.sync_catalog()
        self.controller.tick()
        self.clock.advance(181)
        self.controller.heartbeat(self.peer)
        self.controller.tick()
        self.assertIsNone(self.controller.catalog_run_id)
        self.assertEqual(self.controller.activity, "idle")
        self.assertEqual(self.controller.catalog.status, "error")

    def test_stale_batch_within_long_cycle_is_not_available_evidence(self):
        self.start()
        delayed = self.message(observations=[self.observation()])
        self.clock.advance(31)
        self.controller.receive_progress(self.peer, delayed)
        self.assertFalse(self.controller.alarm["active"])
        self.assertTrue(self.controller.pending["errors"])

    def test_internal_failure_really_stops_product_scheduler(self):
        self.start()
        self.controller.running = False
        self.controller._cancel_pending("error", "failed")
        self.controller._failure("internal", "测试内部错误")
        self.clock.advance(30)
        self.controller.tick()
        self.assertEqual(self.controller.activity, "idle")
        self.assertIsNone(self.controller.pending)

    def test_test_alarm_ack_preserves_running_target_selection(self):
        self.start()
        pending_id = self.controller.pending["id"]
        self.controller.test_alarm()
        self.controller.acknowledge()
        self.assertEqual(self.controller.events[-1]["title"], "本轮测试已结束")
        self.controller.acknowledge()
        self.assertEqual(sum(e.get("kind") == "test_ended" for e in self.controller.events), 1)
        self.assertTrue(self.controller.running)
        self.assertEqual(self.controller.targets["resolvedCount"], 1)
        self.assertEqual(self.controller.pending["id"], pending_id)

    def test_empty_ack_without_alarm_does_not_cancel_monitoring(self):
        self.start()
        pending_id = self.controller.pending["id"]
        self.controller.acknowledge()
        self.assertTrue(self.controller.running)
        self.assertEqual(self.controller.pending["id"], pending_id)
        self.assertEqual(self.controller.targets["resolvedCount"], 1)

    def test_cancel_catalog_rejects_late_progress(self):
        self.controller.sync_catalog()
        self.controller.tick()
        message = self.message(catalog=directory())
        self.controller.cancel_catalog()
        self.assertFalse(self.controller.receive_progress(self.peer, message))
        self.assertEqual(self.controller.catalog.status, "partial")

    def test_school_wait_survives_stop_and_blocks_manual_reads_until_expiry(self):
        self.start()
        error = {"kind": "rate_limit", "message": "请稍后", "retryAfterSeconds": 90}
        self.controller.receive_result(self.peer, self.message(errors=[error]))
        self.controller.stop()
        self.controller.acknowledge()
        self.clock.advance(89)
        self.assertEqual(self.controller.state()["schoolWaitSeconds"], 1)
        for action in (self.controller.start, self.controller.sync_catalog, self.controller.check_session):
            with self.assertRaisesRegex(ValueError, "倒计时"):
                action()
            self.assertEqual(self.controller.activity, "idle")
        self.clock.advance(1)
        self.controller.heartbeat(self.peer)
        self.controller.start()
        self.controller.tick()
        self.assertIsNotNone(self.controller.pending)

    def test_school_wait_restart_restores_remaining_time_without_session_data(self):
        with tempfile.TemporaryDirectory() as temp:
            def reopen():
                controller = ProductController(runtime=Path(temp), notifier=SilentNotifier(),
                                               clock=self.clock, monotonic=self.clock)
                controller.connect(Peer(), "a" * 32, BRIDGE_PROTOCOL)
                return controller
            controller = reopen()
            try:
                controller._remember_school_wait([{"kind": "network", "retryAfterSeconds": 90, "message": "private"}])
                controller._remember_school_wait([{"kind": "rate_limit", "retryAfterSeconds": 10}])
                saved = json.loads((Path(temp) / "school-wait.json").read_text())
                self.assertEqual(saved, {"receivedAt": self.clock(), "seconds": 90})
            finally:
                controller.close()
            for advance, remaining in [(67, 23), (24, 0)]:
                self.clock.advance(advance)
                controller = reopen()
                try:
                    self.assertEqual(controller.state()["schoolWaitSeconds"], remaining)
                    self.assertEqual(controller.activity, "idle")
                    self.assertFalse(controller.running)
                finally:
                    controller.close()

    def test_school_wait_also_applies_to_failed_session_checks(self):
        self.controller.check_session()
        self.controller.tick()
        error = {"kind": "network", "message": "稍后", "retryAfterSeconds": 45}
        self.controller.receive_result(self.peer, self.message(errors=[error]))
        with self.assertRaisesRegex(ValueError, "倒计时"):
            self.controller.check_session("open")
        self.clock.advance(45)
        self.controller.check_session("open")
        self.assertEqual(self.controller.activity, "session")

    def test_rate_limit_waits_for_longest_school_hint_and_preserves_interval(self):
        self.start()
        self.controller.config["intervalSeconds"] = 600
        for kind, seconds, delay in (("network", 20, 600), ("rate_limit", 900, 900), ("network", "bad", 600)):
            error = {"kind": kind, "message": "稍后重试", "retryAfterSeconds": seconds}
            self.controller.receive_result(self.peer, self.message(errors=[error]))
            self.assertEqual(self.controller.state()["retryInSeconds"], delay)
            self.clock.advance(delay - 1)
            self.controller.heartbeat(self.peer)
            self.controller.tick()
            self.assertIsNone(self.controller.pending)
            self.clock.advance(1)
            self.controller.tick()
            self.assertIsNotNone(self.controller.pending)
        self.clock.advance(181)
        self.controller.heartbeat(self.peer)
        self.controller.tick()
        self.assertEqual(self.controller.state()["retryInSeconds"], 600)

    def test_timeout_retries_after_backoff_without_overlap(self):
        self.start()
        stale = self.message(observations=[self.observation()])
        self.clock.advance(180)
        self.controller.heartbeat(self.peer)
        self.controller.tick()
        self.assertIsNone(self.controller.pending)
        self.assertTrue(self.controller.running)
        self.assertFalse(self.controller.receive_result(self.peer, stale))
        self.controller.tick()
        self.assertIsNone(self.controller.pending)
        self.clock.advance(31)
        self.controller.heartbeat(self.peer)
        self.controller.tick()
        self.assertIsNotNone(self.controller.pending)

    def test_manual_stop_retains_queue_and_new_start_uses_it(self):
        self.start()
        before = copy.deepcopy(self.controller.targets)
        self.controller.stop()
        self.assertEqual(self.controller.targets, before)
        self.assertFalse(self.controller.running)
        self.assertIsNone(self.controller.pending)
        self.controller.start()
        self.assertEqual(self.controller.targets, before)
        self.assertTrue(self.controller.running)

    def test_same_identity_catalog_refresh_preserves_and_prunes_queue(self):
        self.sync()
        self.controller.set_targets({"categoryIds": [], "classIds": [row()["id"], row(2)["id"]]})
        self.controller.sync_catalog()
        self.assertEqual(self.controller.targets["resolvedCount"], 2)
        self.controller.tick()
        self.controller.receive_result(self.peer, self.message(catalog=directory([row()]), completionReason="complete"))
        self.assertEqual(self.controller.targets["classIds"], [row()["id"]])
        self.assertEqual(self.controller.targets["resolvedCount"], 1)

    def test_interrupted_catalog_preserves_draft_across_restart_without_trusting_it(self):
        with tempfile.TemporaryDirectory() as temp:
            c = ProductController(runtime=temp, notifier=SilentNotifier())
            c.connect(self.peer, "a"*32, BRIDGE_PROTOCOL)
            c.catalog.context = CONTEXT
            c.catalog.merge(directory(), 1000)
            c.set_targets({"categoryIds": ["tab-b"], "classIds": [row()["id"]]})
            c.sync_catalog()
            c.tick()
            c.receive_progress(self.peer, {"id": c.pending["id"], "context": CONTEXT,
                "catalog": {**directory([], False), "completedCategoryIds": ["tab-a"]}})
            c.cancel_catalog()
            c.close()
            c = ProductController(runtime=temp, notifier=SilentNotifier())
            try:
                self.assertEqual(c.catalog.status, "partial")
                self.assertEqual(c.targets["classIds"], [row()["id"]])
                self.assertEqual(c.targets["resolvedCount"], 2)
                self.assertEqual(c.selected_ids, set())
                self.assertEqual(c.session["status"], "unknown")
                peer = Peer()
                c.connect(peer, "a"*32, BRIDGE_PROTOCOL)
                c.session["status"] = "valid"
                with self.assertRaises(ValueError):
                    c.start()
                c.sync_catalog()
                c.tick()
                c.receive_result(peer, {"id": c.pending["id"], "context": CONTEXT,
                    "catalog": directory([row(2, ["tab-b"])]), "completionReason": "complete"})
                self.assertEqual(c.targets["classIds"], [])
                self.assertEqual(c.selected_ids, {row(2)["id"]})
                self.assertFalse(c.running)
            finally:
                c.close()

    def test_unconfirmed_completion_cannot_prune_or_become_ready(self):
        for override in ({"errors": [{"kind": "network", "message": "断开"}]},
                         {"scope": {"partial": True}}, {"completionReason": "budget"}, None):
            with self.subTest(override=override):
                self.controller.stop()
                self.sync()
                self.controller.set_targets({"categoryIds": [], "classIds": [row()["id"]]})
                self.controller.sync_catalog()
                self.controller.tick()
                message = self.message(catalog=directory([]), **(override or {}))
                if override is None:
                    self.controller.receive_progress(self.peer, message)
                else:
                    self.controller.receive_result(self.peer, message)
                self.assertNotEqual(self.controller.catalog.status, "complete")
                self.assertIn(row()["id"], self.controller.catalog.courses)
                self.assertEqual(self.controller.targets["resolvedCount"], 1)
                self.controller.stop()

    def test_saved_queue_restores_without_starting_or_trusting_login(self):
        with tempfile.TemporaryDirectory() as temp:
            c = ProductController(runtime=temp, notifier=SilentNotifier())
            c.catalog.context = CONTEXT
            c.catalog.merge(directory(), 1000)
            c._persist_catalog()
            c.set_targets({"categoryIds": [], "classIds": [row()["id"]]})
            c.close()
            restored = ProductController(runtime=temp, notifier=SilentNotifier())
            try:
                self.assertEqual(restored.targets["resolvedCount"], 1)
                self.assertEqual(restored.session["status"], "unknown")
                self.assertFalse(restored.running)
                with self.assertRaises(ValueError): restored.start()
            finally:
                restored.close()
            saved = json.loads((Path(temp) / "targets.json").read_text())
            saved["contextKey"] = "2" * 64
            (Path(temp) / "targets.json").write_text(json.dumps(saved))
            other = ProductController(runtime=temp, notifier=SilentNotifier())
            try:
                self.assertEqual(other.targets["resolvedCount"], 0)
            finally:
                other.close()

    def test_persisted_catalog_never_restores_live_login_or_monitoring(self):
        with tempfile.TemporaryDirectory() as temp:
            controller = ProductController(runtime=temp, notifier=SilentNotifier())
            controller.catalog.context = CONTEXT
            controller.catalog.merge(directory(), 1000)
            controller._persist_catalog()
            controller.close()
            restored = ProductController(runtime=temp, notifier=SilentNotifier())
            try:
                self.assertEqual(restored.catalog.status, "complete")
                self.assertEqual(restored.session["status"], "unknown")
                self.assertFalse(restored.running)
                self.assertEqual(restored.targets["resolvedCount"], 0)
                self.assertNotIn("token", json.loads((Path(temp) / "catalog.json").read_text()))
            finally:
                restored.close()


class ProductHTTPTests(unittest.TestCase):
    request = test_server.HTTPAndBridgeTests.request
    websocket = test_server.HTTPAndBridgeTests.websocket
    tearDown = test_server.HTTPAndBridgeTests.tearDown

    def setUp(self):
        self.controller = ProductController(notifier=SilentNotifier())
        self.server = WatchServer(self.controller, port=0)
        self.port = self.server.server_address[1]
        self.origin = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
        self.thread.start()
        self.clients = []

    def test_session_check_http_bridge_is_explicit_and_read_only(self):
        self.assertEqual(self.request("POST", "/api/session/check", headers={"X-Watch-Token": "wrong"})[0], 403)
        client = self.websocket()
        self.assertTrue(client.hello(self.controller.token)[1]["compatible"])
        self.assertEqual(self.request("POST", "/api/session/check", {"action": "bad"})[0], 400)
        self.assertEqual(self.request("POST", "/api/session/check", {"action": "check"})[0], 200)
        self.controller.tick()
        command = json.loads(client.receive()[1])
        self.assertEqual(command["config"]["mode"], "session")
        client.send({"type": "sample_result", "id": command["id"], "context": CONTEXT,
                     "errors": [], "observations": [], "completionReason": "complete"})
        for _ in range(100):
            if self.controller.activity == "idle": break
            time.sleep(.005)
        self.assertEqual(self.controller.session["status"], "valid")
        self.assertEqual(self.controller.catalog.status, "empty")
        self.assertFalse(self.controller.running)

    def test_health_contains_no_personal_data_and_rejects_cross_origin(self):
        status, headers, health = self.request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(set(health), {"product", "version", "protocol"})
        self.assertEqual(self.request("GET", "/api/health", headers={"Origin": "https://other.example"})[0], 403)

    def test_new_mutations_require_authentication_and_valid_scope(self):
        for path in ("/api/catalog/sync", "/api/catalog/cancel", "/api/targets"):
            self.assertEqual(self.request("POST", path, headers={"X-Watch-Token": "wrong"})[0], 403)
        self.assertEqual(self.request("POST", "/api/targets", {"categoryIds": ["unknown"], "classIds": []})[0], 400)
        self.assertEqual(self.request("POST", "/api/catalog/sync")[0], 400)

    def test_test_confirmation_cannot_silence_replacement_notice(self):
        original = self.request("POST", "/api/test-alarm")[2]["alarm"]
        delayed = {key: original[key] for key in ("kind", "at")}
        self.controller._alert("auth", "登录失效", "请重新登录")
        current = self.request("GET", "/api/state")[2]["alarm"]
        notice = {key: current[key] for key in ("kind", "at")}
        for stale in (delayed, dict(delayed, at=notice["at"]), dict(notice, at=notice["at"] - 1)):
            self.assertEqual(self.request("POST", "/api/ack", stale)[0], 400)
            self.assertTrue(self.controller.alarm["active"])
            self.assertEqual(self.controller.alarm["kind"], "auth")
        self.assertEqual(self.request("POST", "/api/ack", notice)[0], 200)
        self.assertFalse(self.controller.alarm["active"])

    def test_full_queue_with_long_ids_reaches_reader(self):
        client = self.websocket()
        self.assertTrue(client.hello(self.controller.token)[1]["compatible"])
        catalog = self.controller.catalog
        catalog.context = CONTEXT
        ids = [f"C{i:0127d}" for i in range(10000)]
        catalog.merge(directory([dict(row(i), id=key) for i, key in enumerate(ids)]), time.time())
        self.controller.session["status"] = "valid"
        payload = {"categoryIds": [], "classIds": ids}
        self.assertGreater(len(json.dumps(payload)), test_server.MAX_BODY)
        self.assertEqual(self.request("POST", "/api/targets", payload)[0], 200)
        for path, limit in (("/api/targets", test_server.MAX_BODY * 2), ("/api/config", test_server.MAX_BODY)):
            self.assertEqual(self.request("POST", path, headers={"Content-Length": str(limit + 1)})[0], 400)
        self.assertEqual(self.request("POST", "/api/start")[0], 200)
        # Drain the multi-megabyte command concurrently, as a real peer does.
        sender = threading.Thread(target=self.controller.tick, daemon=True)
        sender.start()
        config = json.loads(client.receive()[1])["config"]
        sender.join(timeout=3)
        self.assertFalse(sender.is_alive())
        self.assertEqual(config["targets"], payload)
        self.assertEqual([item["id"] for item in config["targetCourses"]], ids)
        self.assertEqual(set(config["targetCourses"][0]), {"id", "code", "categoryIds"})

    def test_wire_catalog_selection_observation_acknowledgement(self):
        client = self.websocket()
        self.assertTrue(client.hello(self.controller.token)[1]["compatible"])
        self.assertEqual(self.request("POST", "/api/catalog/sync")[0], 200)
        self.controller.tick()
        command = json.loads(client.receive()[1])
        self.assertEqual(command["config"]["mode"], "catalog")
        client.send({"type": "sample_result", "id": command["id"], "context": CONTEXT,
                     "catalog": directory(), "observations": [], "errors": [], "completionReason": "complete"})
        client.send({"type": "ping"})
        self.assertEqual(json.loads(client.receive()[1])["type"], "pong")
        state = self.request("GET", "/api/state")[2]
        self.assertEqual(state["catalog"]["status"], "complete")
        status, _, state = self.request("POST", "/api/targets", {"categoryIds": ["tab-a"], "classIds": [row(2)["id"]]})
        self.assertEqual(status, 200)
        self.assertEqual(state["targets"]["resolvedCount"], 2)
        self.assertEqual(self.request("POST", "/api/start")[0], 200)
        self.controller.tick()
        command = json.loads(client.receive()[1])
        self.assertEqual(command["config"]["mode"], "availability")
        client.send({"type": "sample_progress", "id": command["id"], "context": CONTEXT, "observations": [
            {"id": row()["id"], "categoryId": "tab-a", "selection": 18, "capacity": 20,
             "displayState": "numeric", "selectionAt": time.time()}]})
        self.assertEqual(json.loads(client.receive()[1])["type"], "cancel")
        state = self.request("GET", "/api/state")[2]
        self.assertEqual(state["activity"], "alert")
        self.assertEqual(self.request("POST", "/api/ack", {"eventId": "stale"})[0], 400)
        status, _, state = self.request("POST", "/api/ack", {"eventId": state["alarm"]["eventId"]})
        self.assertEqual(status, 200)
        self.assertEqual(state["activity"], "idle")
        self.assertFalse(state["alarm"]["active"])
        self.assertEqual(state["targets"]["resolvedCount"], 2)
        self.assertEqual(self.request("POST", "/api/start")[0], 200)


if __name__ == "__main__":
    unittest.main()
