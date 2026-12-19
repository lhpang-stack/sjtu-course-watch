"""Recovery is exercised on synthetic files only, never on a user profile."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sjtu_course_watch.product import ProductController
from sjtu_course_watch.server import BRIDGE_PROTOCOL, DEFAULT_CONFIG, atomic_json
from test_server import Peer, SilentNotifier
from test_product import CONTEXT, directory, row


class RuntimeRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def launch(self):
        controller = ProductController(runtime=self.root, notifier=SilentNotifier())
        self.addCleanup(controller.close)
        return controller

    def test_corrupt_school_wait_is_quarantined_and_reported_without_starting(self):
        path = self.root / "school-wait.json"
        damaged = b'{"receivedAt":123,"seconds":"private-invalid-value"}'
        path.write_bytes(damaged)
        controller = self.launch()
        state = controller.state()
        self.assertEqual(state["recoveredFiles"], ["school-wait"])
        self.assertNotIn("private-invalid-value", json.dumps(state))
        self.assertEqual(state["activity"], "idle")
        self.assertFalse(state["running"])
        self.assertIsNone(state["pending"])
        original, = self.root.glob("school-wait.json.*.invalid")
        self.assertEqual(original.read_bytes(), damaged)

    def test_isolated_settings_repair_and_private_originals(self):
        invalid = {"config.json": b'{"intervalSeconds":', "alarm-settings.json": b'{"volumePercent": -2}',
                   "pairing.json": b'["not-an-object"]'}
        for name, data in invalid.items():
            (self.root / name).write_bytes(data)
        c = self.launch()
        self.assertFalse(c.running)
        self.assertEqual(c.session["status"], "unknown")
        self.assertEqual(c.config, DEFAULT_CONFIG)
        self.assertEqual(c.alarm_settings, {
            "volumePercent": 80, "muted": False, "repeatCount": 0, "systemNotification": True,
            "quietHoursEnabled": False, "quietHoursStart": "23:00", "quietHoursEnd": "07:00",
        })
        self.assertEqual(set(c.state()["recoveredFiles"]), {"config", "alarm-settings", "pairing"})
        self.assertNotIn("not-an-object", json.dumps(c.state()))
        for name, data in invalid.items():
            original, = self.root.glob(name + ".*.invalid")
            self.assertEqual(original.read_bytes(), data)
            self.assertIsInstance(json.loads((self.root / name).read_text()), dict)
        token = c.token
        c.close()
        restarted = self.launch()
        self.assertEqual(restarted.token, token)
        self.assertEqual(restarted.state()["recoveredFiles"], [])

    def test_invalid_catalog_does_not_break_valid_settings_or_authorize_old_targets(self):
        atomic_json(self.root / "config.json", {**DEFAULT_CONFIG, "intervalSeconds": 18})
        atomic_json(self.root / "alarm-settings.json", {"volumePercent": 0})
        bad = {"context": CONTEXT, "categories": [None]}
        atomic_json(self.root / "catalog.json", bad)
        c = self.launch()
        self.assertEqual(c.config["intervalSeconds"], 18)
        self.assertEqual(c.alarm_settings["volumePercent"], 0)
        self.assertEqual(c.state()["recoveredFiles"], ["catalog"])
        self.assertEqual(c.targets["resolvedCount"], 0)
        self.assertFalse(c.running)
        c._persist_catalog()
        original, = self.root.glob("catalog.json.*.invalid")
        self.assertEqual(json.loads(original.read_text()), bad)

    def test_bad_queue_keeps_complete_catalog_and_valid_pairing(self):
        c = self.launch()
        c.catalog.context = CONTEXT
        c.catalog.merge(directory(), 1000)
        c._persist_catalog()
        token = c.token
        c.close()
        (self.root / "targets.json").write_bytes(bytes([255]))
        restored = self.launch()
        self.assertEqual(restored.state()["recoveredFiles"], ["targets"])
        self.assertEqual(restored.catalog.status, "complete")
        self.assertEqual(restored.token, token)
        self.assertFalse(restored.selected_ids)
        self.assertEqual(restored.session["status"], "unknown")

    def test_io_error_is_not_mistaken_for_corruption(self):
        path = self.root / "config.json"
        path.mkdir()
        with self.assertRaises(OSError):
            self.launch()
        self.assertTrue(path.is_dir())
        self.assertFalse(list(self.root.glob("*.invalid")))

    def test_failed_atomic_replace_leaves_previous_value_and_no_temporary_file(self):
        path = self.root / "config.json"
        atomic_json(path, {"before": True})
        with patch("sjtu_course_watch.server.os.replace", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                atomic_json(path, {"after": True})
        self.assertEqual(json.loads(path.read_text()), {"before": True})
        self.assertEqual(list(self.root.iterdir()), [path])

    def test_failed_setting_write_is_sanitized_and_does_not_change_live_values(self):
        c = self.launch()
        with patch("sjtu_course_watch.server.atomic_json", side_effect=OSError("sensitive-path")):
            for setter, value in ((c.configure, {"intervalSeconds": 15}),
                                  (c.set_alarm_settings, {"volumePercent": 10})):
                with self.assertRaisesRegex(ValueError, "无法保存") as error:
                    setter(value)
                self.assertNotIn("sensitive-path", str(error.exception))
        self.assertEqual(c.config, DEFAULT_CONFIG)
        self.assertEqual(c.alarm_settings["volumePercent"], 80)
        self.assertEqual(c.notifier.volume, 80)

    def test_failed_write_does_not_hide_login_expiry(self):
        c = self.launch()
        peer = Peer()
        c.connect(peer, "a"*32, BRIDGE_PROTOCOL)
        c.sync_catalog()
        c.tick()
        with patch("sjtu_course_watch.product.atomic_json", side_effect=OSError("full")):
            c.receive_result(peer, {"id": c.pending["id"], "errors": [{"kind": "auth", "message": "请登录"}]})
        self.assertEqual(c.activity, "idle")
        self.assertIsNone(c.pending)
        self.assertEqual(c.session["status"], "expired")
        self.assertTrue(c.storage_error)

    def test_failed_catalog_start_or_cancel_never_leaves_a_live_query(self):
        c = self.launch()
        peer = Peer()
        c.connect(peer, "a"*32, BRIDGE_PROTOCOL)
        c.catalog.context = CONTEXT
        c.catalog.merge(directory(), 1000)
        c.set_targets({"categoryIds": [], "classIds": [row()["id"]]})
        c.session.update(status="valid")
        with patch("sjtu_course_watch.product.atomic_json", side_effect=OSError("full")):
            with self.assertRaisesRegex(ValueError, "无法保存"):
                c.sync_catalog()
            self.assertEqual(c.activity, "idle")
            self.assertEqual(c.catalog.status, "complete")
            self.assertEqual(c.session["status"], "valid")
            self.assertEqual(c.targets["resolvedCount"], 1)
        c.sync_catalog()
        c.tick()
        with patch("sjtu_course_watch.product.atomic_json", side_effect=OSError("full")):
            c.cancel_catalog()
        self.assertIsNone(c.pending)
        self.assertEqual(c.activity, "idle")
        self.assertTrue(c.storage_error)
        self.assertFalse(c.running)

    def queued_refresh(self):
        c = self.launch()
        peer = Peer()
        c.connect(peer, "a"*32, BRIDGE_PROTOCOL)
        c.catalog.context = CONTEXT
        c.catalog.merge(directory(), 1000)
        c.set_targets({"categoryIds": [], "classIds": [row(2)["id"], row()["id"]]})
        c.sync_catalog()
        c.tick()
        return c, peer

    def test_failed_final_catalog_write_never_commits_pruning_on_error_save(self):
        c, peer = self.queued_refresh()
        def fail_complete(path, value, **kw):
            if path.name == "catalog.json" and value["status"] == "complete":
                raise OSError("simulated write failure")
            atomic_json(path, value, **kw)
        with patch("sjtu_course_watch.product.atomic_json", side_effect=fail_complete):
            c.receive_result(peer, {"id": c.pending["id"], "context": CONTEXT,
                                    "catalog": directory([row()]), "completionReason": "complete"})
        self.assertEqual(c.catalog.status, "error")
        self.assertFalse(c.running)
        self.assertIsNone(c.pending)
        restored = self.launch()
        self.assertEqual(restored.catalog.status, "partial")
        self.assertEqual(restored.targets["classIds"], [row(2)["id"], row()["id"]])
        self.assertFalse(restored.selected_ids)
        self.assertFalse(restored.recovered_files)
        self.assertIn(row(2)["id"], c.catalog.courses)

    def test_target_write_failure_after_complete_catalog_keeps_surviving_selection(self):
        c, peer = self.queued_refresh()
        def fail_targets(path, value, **kw):
            if path.name == "targets.json":
                raise OSError("simulated write failure")
            atomic_json(path, value, **kw)
        with patch("sjtu_course_watch.product.atomic_json", side_effect=fail_targets):
            c.receive_result(peer, {"id": c.pending["id"], "context": CONTEXT,
                                    "catalog": directory([row()]), "completionReason": "complete"})
        self.assertEqual(c.catalog.status, "complete")
        self.assertTrue(c.storage_error)
        restored = self.launch()
        self.assertEqual(restored.targets["classIds"], [row()["id"]])
        self.assertEqual(restored.selected_ids, {row()["id"]})
        repaired = json.loads((self.root / "targets.json").read_text())
        self.assertEqual(repaired["targets"]["classIds"], [row()["id"]])
        self.assertFalse(restored.running)
        self.assertEqual(restored.session["status"], "unknown")
        self.assertFalse(restored.recovered_files)
