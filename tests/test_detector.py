"""Selection-drop tests use local snapshots and never act on the school site."""

import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from sjtu_course_watch.detector import Detector


def sample(identifier="a", selection=35, at=1000, code=None, **overrides):
    item = {
        "id": identifier, "code": code or identifier.upper(),
        "className": f"(2026-2027-1)-{code or identifier.upper()}-01",
        "name": "测试课程", "category": "公共选修课",
        "selection": selection, "selectionAt": at,
    }
    item.update(overrides)
    return item


class DetectorTests(unittest.TestCase):
    def setUp(self):
        self.d = Detector()

    def test_first_reading_is_baseline_including_numeric_zero(self):
        result = self.d.process([sample(), sample("b", 0)], now=1000)
        self.assertIsNone(result["event"])
        self.assertIsNone(result["latestEvent"])
        self.assertEqual(result["coverage"], {"valid": 2, "total": 2})
        for row in result["indicators"]:
            self.assertEqual(row["state"], "baseline")
            self.assertIsNone(row["previousSelection"])
            self.assertIsNone(row["change"])

    def test_one_class_drop_triggers_global_refresh_and_records_evidence(self):
        self.d.process([sample()], now=1000)
        result = self.d.process([sample(selection=34, at=1015)], now=1015)
        event = result["event"]
        self.assertEqual(event["kind"], "global_refresh")
        self.assertEqual(event["title"], "全局刷新已发生")
        self.assertIn("用户确认", event["ruleBasis"])
        self.assertEqual(event["indicators"][0]["previousSelection"], 35)
        self.assertEqual(event["indicators"][0]["selection"], 34)
        row = result["indicators"][0]
        self.assertEqual((row["previousSelection"], row["selection"], row["change"]), (35, 34, -1))
        self.assertEqual(row["category"], "公共选修课")
        self.assertTrue(row["valid"])

    def test_increase_and_equal_count_update_time_and_previous_without_alert(self):
        self.d.process([sample()], now=1000)
        raised = self.d.process([sample(selection=36, at=1015)], now=1015)
        equal = self.d.process([sample(selection=36, at=1030)], now=1030)
        self.assertIsNone(raised["event"])
        self.assertEqual(raised["indicators"][0]["change"], 1)
        self.assertIsNone(equal["event"])
        self.assertEqual(equal["indicators"][0]["change"], 0)
        self.assertEqual(equal["indicators"][0]["selectionAt"], 1030)
        self.assertIsNotNone(self.d.process([sample(selection=35, at=1045)], now=1045)["event"])

    def test_simultaneous_drops_emit_one_event_with_all_classes(self):
        self.d.process([sample("a"), sample("b")], now=1000)
        result = self.d.process([sample("a", 34, 1015), sample("b", 32, 1015)], now=1015)
        self.assertEqual(result["event"]["classCount"], 2)
        self.assertEqual(result["event"]["dropCount"], 2)

    def test_following_drops_merge_without_realert_and_keep_evidence(self):
        self.d.process([sample("a"), sample("b")], now=1000)
        first = self.d.process([sample("a", 34, 1015)], now=1015)
        second = self.d.process([sample("b", 34, 1030)], now=1030)
        self.assertIsNone(second["event"])
        self.assertEqual(second["latestEvent"]["id"], first["event"]["id"])
        self.assertEqual(second["latestEvent"]["classCount"], 2)
        self.assertEqual(len(first["event"]["indicators"]), 1)
        self.assertEqual(self.d.process([], now=1040)["latestEvent"], second["latestEvent"])

    def test_grouping_uses_fixed_sixty_second_window(self):
        self.d.process([sample()], now=1000)
        first = self.d.process([sample(selection=34, at=1010)], now=1010)
        boundary = self.d.process([sample(selection=33, at=1070)], now=1070)
        later = self.d.process([sample(selection=32, at=1071)], now=1071)
        self.assertIsNone(boundary["event"])
        self.assertEqual(boundary["latestEvent"]["dropCount"], 2)
        self.assertIsNotNone(later["event"])
        self.assertNotEqual(later["event"]["id"], first["event"]["id"])

    def test_new_class_is_baseline_and_missing_class_is_not_zero(self):
        self.d.process([sample("a")], now=1000)
        result = self.d.process([sample("b", 1, 1015)], now=1015)
        self.assertIsNone(result["event"])
        self.assertEqual(result["coverage"], {"valid": 2, "total": 2})
        self.assertEqual(result["indicators"][0]["selection"], 35)
        self.assertEqual(self.d.process([], now=1030)["coverage"], {"valid": 2, "total": 2})
        self.assertIsNotNone(self.d.process([sample("a", 34, 1045)], now=1045)["event"])

    def test_stale_baseline_restarts_before_count_can_trigger(self):
        self.d.process([sample()], now=1000)
        self.assertEqual(self.d.process([], now=1600)["coverage"]["valid"], 1)
        expired = self.d.process([], now=1601)
        self.assertEqual(expired["coverage"], {"valid": 0, "total": 1})
        self.assertEqual(expired["indicators"][0]["state"], "stale")
        recovered = self.d.process([sample(selection=34, at=1602)], now=1602)
        self.assertIsNone(recovered["event"])
        self.assertIsNone(recovered["indicators"][0]["change"])
        self.assertIsNotNone(self.d.process([sample(selection=33, at=1617)], now=1617)["event"])

    def test_stale_initial_and_delayed_samples_do_not_alert(self):
        stale = self.d.process([sample(at=399)], now=1000)
        self.assertEqual(stale["coverage"]["valid"], 0)
        self.assertIsNone(stale["indicators"][0]["selection"])
        self.d.process([sample()], now=1000)
        result = self.d.process([sample(selection=34, at=1015)], now=1616)
        self.assertIsNone(result["event"])
        self.assertEqual(result["indicators"][0]["selection"], 35)

    def test_invalid_counts_preserve_prior_value_and_require_new_baseline(self):
        for value in (None, "", "undefined", "NaN", float("nan"), float("inf"), True, -1, 1.5, {}, []):
            with self.subTest(value=value):
                self.d.reset()
                self.d.process([sample()], now=1000)
                bad = self.d.process([sample(selection=value, at=1015)], now=1015)
                self.assertIsNone(bad["event"])
                self.assertEqual(bad["indicators"][0]["selection"], 35)
                self.assertFalse(bad["indicators"][0]["valid"])
                recovered = self.d.process([sample(selection=34, at=1030)], now=1030)
                self.assertIsNone(recovered["event"])
                self.assertEqual(recovered["indicators"][0]["state"], "baseline")

    def test_missing_count_does_not_become_zero(self):
        self.d.process([sample()], now=1000)
        missing = sample(at=1015)
        del missing["selection"]
        result = self.d.process([missing], now=1015)
        self.assertIsNone(result["event"])
        self.assertEqual(result["indicators"][0]["selection"], 35)

    def test_numeric_strings_and_zero_are_real_counts(self):
        self.d.process([sample(selection=" 001 ")], now=1000)
        result = self.d.process([sample(selection=0.0, at=1015)], now=1015)
        self.assertIsNotNone(result["event"])
        self.assertEqual(result["indicators"][0]["selection"], 0)

    def test_out_of_order_sample_is_ignored_without_corrupting_baseline(self):
        self.d.process([sample()], now=1000)
        old = self.d.process([sample(selection=1, at=999)], now=1015)
        self.assertIsNone(old["event"])
        self.assertEqual(old["indicators"][0]["selection"], 35)
        self.assertTrue(old["indicators"][0]["valid"])
        self.assertIsNotNone(self.d.process([sample(selection=34, at=1030)], now=1030)["event"])

    def test_duplicate_replay_never_realerts_or_advances_time(self):
        self.d.process([sample()], now=1000)
        self.d.process([sample(selection=34, at=1015)], now=1015)
        repeat = self.d.process([sample(selection=34, at=1015)], now=1100)
        self.assertIsNone(repeat["event"])
        self.assertEqual(repeat["indicators"][0]["selectionAt"], 1015)
        self.assertEqual(repeat["latestEvent"]["dropCount"], 1)

    def test_conflicting_duplicate_timestamp_invalidates_comparison(self):
        self.d.process([sample()], now=1000)
        conflict = self.d.process([sample(selection=34, at=1000)], now=1015)
        self.assertIsNone(conflict["event"])
        self.assertFalse(conflict["indicators"][0]["valid"])
        self.assertIsNone(self.d.process([sample(selection=34, at=1030)], now=1030)["event"])

    def test_duplicate_batch_rows_across_categories_with_same_count_merge(self):
        self.d.process([sample()], now=1000)
        result = self.d.process([
            sample(selection=34, at=1015),
            sample(selection="34", at=1016, category="任选课程"),
        ], now=1016)
        self.assertEqual(result["event"]["dropCount"], 1)
        self.assertEqual(result["coverage"], {"valid": 1, "total": 1})

    def test_conflicting_duplicate_batch_rows_are_rejected(self):
        self.d.process([sample()], now=1000)
        result = self.d.process([sample(selection=34, at=1015), sample(selection=35, at=1016)], now=1016)
        self.assertIsNone(result["event"])
        self.assertEqual(result["indicators"][0]["selection"], 35)
        self.assertFalse(result["indicators"][0]["valid"])

    def test_one_invalid_duplicate_rejects_group(self):
        self.d.process([sample()], now=1000)
        result = self.d.process([sample(selection=34, at=1015), sample(selection=None, at=1016)], now=1016)
        self.assertIsNone(result["event"])
        self.assertFalse(result["indicators"][0]["valid"])

    def test_future_and_invalid_timestamps_never_trigger(self):
        for timestamp in (1040, None, True, "1015", float("nan"), float("inf"), -1, 10**400):
            with self.subTest(timestamp=timestamp):
                self.d.reset()
                self.d.process([sample()], now=1000)
                result = self.d.process([sample(selection=34, at=timestamp)], now=1015)
                self.assertIsNone(result["event"])
                self.assertEqual(result["indicators"][0]["selection"], 35)
                self.assertFalse(result["indicators"][0]["valid"])

    def test_identity_changes_require_new_baseline_but_category_change_does_not(self):
        for overrides in ({"code": "NEW"}, {"className": "(2027-2028-1)-A-01"}):
            with self.subTest(overrides=overrides):
                self.d.reset()
                self.d.process([sample()], now=1000)
                result = self.d.process([sample(selection=34, at=1015, **overrides)], now=1015)
                self.assertIsNone(result["event"])
                self.assertEqual(result["indicators"][0]["state"], "baseline")
        self.d.reset()
        self.d.process([sample()], now=1000)
        self.assertIsNotNone(self.d.process([sample(selection=34, at=1015, category="任选课程")], now=1015)["event"])

    def test_bad_batch_shape_and_missing_rows_preserve_values(self):
        self.d.process([sample()], now=1000)
        for observations in (None, {}, [None, "error", {"selection": 0}]):
            result = self.d.process(observations, now=1015)
            self.assertIsNone(result["event"])
            self.assertEqual(result["indicators"][0]["selection"], 35)
            self.assertTrue(result["warnings"])

    def test_missing_identity_cannot_become_valid_baseline(self):
        for key in ("id", "code", "className"):
            with self.subTest(key=key):
                self.d.reset()
                row = sample()
                del row[key]
                self.assertEqual(self.d.process([row], now=1000)["coverage"]["valid"], 0)

    def test_returned_state_does_not_expose_mutable_event_history(self):
        self.d.process([sample()], now=1000)
        result = self.d.process([sample(selection=34, at=1015)], now=1015)
        result["event"]["indicators"].clear()
        result["latestEvent"]["indicators"][0]["selection"] = 999
        retained = self.d.process([], now=1030)["latestEvent"]
        self.assertEqual(retained["indicators"][0]["selection"], 34)

    def test_reset_discards_baselines_and_event_history(self):
        self.d.process([sample()], now=1000)
        self.d.process([sample(selection=34, at=1015)], now=1015)
        self.d.reset()
        result = self.d.process([], now=1030)
        self.assertEqual(result["coverage"], {"valid": 0, "total": 0})
        self.assertIsNone(result["latestEvent"])
        self.assertIsNone(self.d.process([sample(selection=1, at=1045)], now=1045)["event"])

    def test_full_without_number_is_valid_baseline_then_numeric_triggers(self):
        baseline = self.d.process([sample(selection=None, displayState="full")], now=1000)
        self.assertEqual(baseline["coverage"], {"valid": 1, "total": 1})
        self.assertIsNone(baseline["indicators"][0]["selection"])
        result = self.d.process([sample(selection=34, at=1015, displayState="numeric")], now=1015)
        evidence = result["event"]["indicators"][0]
        self.assertEqual(evidence["trigger"], "full_to_numeric")
        self.assertEqual(evidence["previousDisplayState"], "full")
        self.assertEqual(evidence["displayState"], "numeric")
        self.assertIsNone(evidence["previousSelection"])
        self.assertIsNone(evidence["change"])
        self.assertEqual(result["indicators"][0]["state"], "available")
        self.assertIn("已满 → 数字 34", result["event"]["message"])
        self.assertEqual(result["event"]["triggerCount"], 1)
        self.assertEqual(result["event"]["dropCount"], 0)

    def test_visible_full_transition_triggers_even_if_count_does_not_drop(self):
        for current in (35, 36):
            with self.subTest(current=current):
                self.d.reset()
                self.d.process([sample(displayState="full")], now=1000)
                result = self.d.process([sample(selection=current, at=1015, displayState="numeric")], now=1015)
                self.assertEqual(result["event"]["indicators"][0]["trigger"], "full_to_numeric")

    def test_count_and_display_transition_together_emit_one_evidence(self):
        self.d.process([sample(displayState="full")], now=1000)
        result = self.d.process([sample(selection=34, at=1015, displayState="numeric")], now=1015)
        self.assertEqual(result["event"]["triggerCount"], 1)
        self.assertEqual(result["event"]["dropCount"], 1)
        self.assertEqual(result["event"]["indicators"][0]["trigger"], "both")

    def test_display_and_count_events_merge_in_same_wave(self):
        self.d.process([sample("a", None, displayState="full"), sample("b")], now=1000)
        first = self.d.process([sample("a", 34, 1015, displayState="numeric")], now=1015)
        second = self.d.process([sample("b", 34, 1030)], now=1030)
        self.assertIsNone(second["event"])
        self.assertEqual(second["latestEvent"]["id"], first["event"]["id"])
        self.assertEqual(second["latestEvent"]["classCount"], 2)
        self.assertEqual(second["latestEvent"]["triggerCount"], 2)
        self.assertEqual(second["latestEvent"]["dropCount"], 1)

    def test_unknown_null_interrupts_visible_full_baseline(self):
        self.d.process([sample(selection=None, displayState="full")], now=1000)
        unknown = self.d.process([sample(selection=None, at=1015, displayState="unknown")], now=1015)
        self.assertIsNone(unknown["event"])
        self.assertEqual(unknown["coverage"]["valid"], 0)
        result = self.d.process([sample(selection=34, at=1030, displayState="numeric")], now=1030)
        self.assertIsNone(result["event"])
        self.assertEqual(result["indicators"][0]["state"], "baseline")

    def test_unknown_display_with_number_is_not_visible_numeric_transition(self):
        self.d.process([sample(selection=None, displayState="full")], now=1000)
        unknown = self.d.process([sample(selection=34, at=1015, displayState="unknown")], now=1015)
        numeric = self.d.process([sample(selection=34, at=1030, displayState="numeric")], now=1030)
        self.assertIsNone(unknown["event"])
        self.assertIsNone(numeric["event"])
        self.assertIsNotNone(self.d.process([sample(selection=33, at=1045)], now=1045)["event"])

    def test_unknown_placeholder_does_not_imply_full_to_numeric(self):
        self.d.process([sample(selection=None, displayState="full")], now=1000)
        result = self.d.process([sample(selection=0, at=1015, displayState="unknown")], now=1015)
        self.assertIsNone(result["event"])
        self.assertEqual(result["indicators"][0]["displayState"], "unknown")

    def test_repeated_full_and_numeric_to_full_do_not_trigger_display_rule(self):
        self.d.process([sample(selection=None, displayState="full")], now=1000)
        self.assertIsNone(self.d.process([sample(selection=None, at=1015, displayState="full")], now=1015)["event"])
        self.d.reset()
        self.d.process([sample(displayState="numeric")], now=1000)
        self.assertIsNone(self.d.process([sample(selection=None, at=1015, displayState="full")], now=1015)["event"])

    def test_count_drop_remains_independent_of_display_rule(self):
        self.d.process([sample(displayState="numeric")], now=1000)
        result = self.d.process([sample(selection=34, at=1015, displayState="full")], now=1015)
        self.assertEqual(result["event"]["indicators"][0]["trigger"], "count_drop")

    def test_stale_full_baseline_does_not_trigger_numeric_transition(self):
        self.d.process([sample(selection=None, displayState="full")], now=1000)
        result = self.d.process([sample(selection=34, at=1601, displayState="numeric")], now=1601)
        self.assertIsNone(result["event"])
        self.assertEqual(result["indicators"][0]["state"], "baseline")

    def test_numeric_state_without_real_count_never_triggers(self):
        for value in (None, "", "undefined", "--"):
            with self.subTest(value=value):
                self.d.reset()
                self.d.process([sample(selection=None, displayState="full")], now=1000)
                result = self.d.process([sample(selection=value, at=1015, displayState="numeric")], now=1015)
                self.assertIsNone(result["event"])
                self.assertEqual(result["coverage"]["valid"], 0)

    def test_invalid_display_and_hidden_text_are_not_display_evidence(self):
        self.d.process([sample(selection=None, displayState="full")], now=1000)
        invalid = self.d.process([sample(selection=34, at=1015, displayState="hidden")], now=1015)
        self.assertIsNone(invalid["event"])
        self.assertEqual(invalid["coverage"]["valid"], 0)
        self.d.reset()
        self.d.process([sample(selection=None, full="已满")], now=1000)
        self.assertIsNone(self.d.process([sample(selection=34, at=1015, displayState="numeric")], now=1015)["event"])

    def test_duplicate_full_rows_without_counts_can_form_baseline(self):
        result = self.d.process([
            sample(selection=None, displayState="full"),
            sample(selection=None, displayState="full", category="任选课程"),
        ], now=1000)
        self.assertEqual(result["coverage"], {"valid": 1, "total": 1})
        self.assertIsNotNone(self.d.process([sample(selection=34, at=1015, displayState="numeric")], now=1015)["event"])

    def test_invalid_constructor_and_process_time_arguments(self):
        for kwargs in ({"window_seconds": 0}, {"window_seconds": True}, {"stale_seconds": float("nan")}, {"stale_seconds": -1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                Detector(**kwargs)
        with self.assertRaises(ValueError):
            self.d.process([], now=float("nan"))

    def test_ack_preserves_counts_and_timestamps_but_clears_event_and_changes(self):
        self.d.process([sample("a"), sample("b")], now=1000)
        self.d.process([sample("a", 34, 1015)], now=1015)
        result = self.d.acknowledge_refresh(now=1020)
        self.assertIsNone(result["event"])
        self.assertIsNone(result["latestEvent"])
        self.assertEqual(result["baselineReset"], {"at": 1020, "pending": 2, "total": 2, "ready": 0})
        self.assertEqual(result["coverage"], {"valid": 2, "total": 2})
        self.assertEqual([(r["selection"], r["selectionAt"]) for r in result["indicators"]], [(34, 1015), (35, 1000)])
        for row in result["indicators"]:
            self.assertIsNone(row["previousSelection"])
            self.assertIsNone(row["previousDisplayState"])
            self.assertIsNone(row["change"])
            self.assertTrue(row["rebasePending"])
            self.assertEqual(row["state"], "rebase_pending")

    def test_ack_first_new_count_rebases_and_second_decrease_triggers(self):
        self.d.process([sample()], now=1000)
        old = self.d.process([sample(selection=34, at=1015)], now=1015)["event"]
        self.d.acknowledge_refresh(now=1020)
        first = self.d.process([sample(selection=33, at=1030)], now=1030)
        self.assertIsNone(first["event"])
        self.assertEqual(first["indicators"][0]["state"], "baseline")
        self.assertIsNone(first["indicators"][0]["change"])
        self.assertEqual(first["baselineReset"], {"at": 1020, "pending": 0, "total": 1, "ready": 1})
        second = self.d.process([sample(selection=32, at=1045)], now=1045)
        self.assertEqual(second["event"]["kind"], "global_refresh")
        self.assertNotEqual(second["event"]["id"], old["id"])
        self.assertEqual(second["indicators"][0]["change"], -1)

    def test_ack_unscanned_class_drop_is_absorbed_while_ready_class_can_trigger(self):
        self.d.process([sample("a"), sample("b")], now=1000)
        self.d.process([sample("a", 34, 1015)], now=1015)
        self.d.acknowledge_refresh(now=1020)
        self.d.process([sample("a", 34, 1030)], now=1030)
        next_wave = self.d.process([sample("a", 33, 1045)], now=1045)
        self.assertIsNotNone(next_wave["event"])
        self.assertEqual(next_wave["baselineReset"], {"at": 1020, "pending": 1, "total": 2, "ready": 1})
        late_class = self.d.process([sample("b", 34, 1050)], now=1050)
        self.assertIsNone(late_class["event"])
        self.assertEqual(late_class["latestEvent"]["classCount"], 1)
        self.assertEqual(late_class["baselineReset"]["ready"], 2)

    def test_ack_keeps_invalid_and_stale_readings_invalid(self):
        self.d.process([sample("a", at=100), sample("b", at=650), sample("c", at=650)], now=650)
        self.d.process([sample("b", None, 660)], now=660)
        result = self.d.acknowledge_refresh(now=701)
        by_id = {row["id"]: row for row in result["indicators"]}
        self.assertEqual(by_id["a"]["state"], "stale")
        self.assertEqual(by_id["b"]["state"], "invalid")
        self.assertFalse(by_id["a"]["valid"])
        self.assertFalse(by_id["b"]["valid"])
        self.assertEqual(by_id["a"]["selectionAt"], 100)
        self.assertEqual(by_id["b"]["selectionAt"], 650)
        self.assertEqual(result["coverage"]["valid"], 1)
        self.assertEqual(result["baselineReset"], {"at": 701, "pending": 3, "total": 3, "ready": 0})
        renewed = self.d.process([sample("a", 34, 710), sample("b", 34, 710)], now=710)
        self.assertIsNone(renewed["event"])
        self.assertEqual(renewed["baselineReset"]["ready"], 2)

    def test_ack_late_pre_cutoff_rows_do_not_change_or_invalidate_new_baseline(self):
        self.d.process([sample()], now=1000)
        self.d.acknowledge_refresh(now=1020)
        self.d.process([sample(selection=34, at=1030)], now=1030)
        for item in [sample(selection=1, at=1010), sample(selection=None, at=1020), sample("new", 0, 1020)]:
            result = self.d.process([item], now=1040)
            self.assertIsNone(result["event"])
            self.assertEqual(result["coverage"], {"valid": 1, "total": 1})
            row = result["indicators"][0]
            self.assertEqual(row["selection"], 34)
            self.assertEqual(row["selectionAt"], 1030)
            self.assertEqual(row["state"], "baseline")
            self.assertFalse(row["rebasePending"])
        self.assertIsNotNone(self.d.process([sample(selection=33, at=1050)], now=1050)["event"])

    def test_ack_old_duplicate_is_filtered_before_comparing_current_batch(self):
        self.d.process([sample()], now=1000)
        self.d.acknowledge_refresh(now=1020)
        result = self.d.process([sample(selection=None, at=1019), sample(selection=34, at=1030)], now=1030)
        self.assertIsNone(result["event"])
        self.assertEqual(result["baselineReset"]["ready"], 1)
        self.assertEqual(result["indicators"][0]["selection"], 34)
        self.assertTrue(result["indicators"][0]["valid"])

    def test_ack_does_not_extend_freshness_or_make_expired_reading_ready(self):
        self.d.process([sample()], now=1000)
        self.d.acknowledge_refresh(now=1590)
        expired = self.d.process([], now=1601)
        self.assertEqual(expired["indicators"][0]["state"], "stale")
        self.assertEqual(expired["indicators"][0]["selectionAt"], 1000)
        self.assertEqual(expired["baselineReset"], {"at": 1590, "pending": 1, "total": 1, "ready": 0})

    def test_ack_full_to_numeric_first_sample_only_rebases(self):
        self.d.process([sample(selection=None, displayState="full")], now=1000)
        self.d.acknowledge_refresh(now=1020)
        first = self.d.process([sample(selection=34, at=1030, displayState="numeric")], now=1030)
        self.assertIsNone(first["event"])
        self.assertIsNone(first["indicators"][0]["previousDisplayState"])
        self.assertEqual(first["baselineReset"]["ready"], 1)
        self.assertIsNotNone(self.d.process([sample(selection=33, at=1045, displayState="numeric")], now=1045)["event"])

    def test_ack_full_baseline_then_second_numeric_sample_triggers(self):
        self.d.process([sample(selection=None, displayState="full")], now=1000)
        self.d.acknowledge_refresh(now=1020)
        first = self.d.process([sample(selection=None, at=1030, displayState="full")], now=1030)
        self.assertIsNone(first["event"])
        self.assertEqual(first["baselineReset"]["ready"], 1)
        second = self.d.process([sample(selection=34, at=1045, displayState="numeric")], now=1045)
        self.assertEqual(second["event"]["indicators"][0]["trigger"], "full_to_numeric")

    def test_ack_invalid_first_post_cutoff_sample_does_not_finish_rebase(self):
        self.d.process([sample(selection=None, displayState="full")], now=1000)
        self.d.acknowledge_refresh(now=1020)
        bad = self.d.process([sample(selection=None, at=1030, displayState="unknown")], now=1030)
        self.assertEqual(bad["baselineReset"]["pending"], 1)
        good = self.d.process([sample(selection=34, at=1045, displayState="numeric")], now=1045)
        self.assertIsNone(good["event"])
        self.assertEqual(good["baselineReset"]["ready"], 1)

    def test_ack_new_class_and_repeat_ack_use_latest_cutoff(self):
        self.d.process([sample()], now=1000)
        self.d.acknowledge_refresh(now=1020)
        new = self.d.process([sample("b", 34, 1030)], now=1030)
        self.assertIsNone(new["event"])
        self.assertEqual(new["baselineReset"], {"at": 1020, "pending": 1, "total": 2, "ready": 1})
        repeated = self.d.acknowledge_refresh(now=1040)
        self.assertEqual(repeated["baselineReset"], {"at": 1040, "pending": 2, "total": 2, "ready": 0})
        ignored = self.d.process([sample("b", 33, 1040)], now=1045)
        self.assertEqual(ignored["baselineReset"]["ready"], 0)
        self.assertIsNone(ignored["event"])

    def test_full_reset_discards_acknowledgement_cutoff(self):
        self.d.process([sample()], now=1000)
        self.d.acknowledge_refresh(now=1020)
        self.d.reset()
        reset = self.d.process([], now=1030)
        self.assertEqual(reset["baselineReset"], {"at": None, "pending": 0, "total": 0, "ready": 0})
        accepted = self.d.process([sample(at=1000)], now=1030)
        self.assertEqual(accepted["coverage"]["valid"], 1)


if __name__ == "__main__":
    unittest.main()
