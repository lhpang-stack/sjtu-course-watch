"""Offline packaging/launcher regression: no school connection or real alarm."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from sjtu_course_watch import launcher
from sjtu_course_watch import platform_paths


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "resources" / "extension"
        self.source.mkdir(parents=True)
        (self.source / "manifest.json").write_text('{"version":"1.0.0"}')
        (self.source / "reader.js").write_text("read only")
        (self.source / "test-reader.cjs").write_text("fixture")
        (self.source / "runtime.log").write_text("private")
        (self.source / "personal-catalog.json").write_text("private")
        self.runtime = self.root / "personal" / "runtime"

    def export(self):
        return platform_paths.export_extension(self.runtime, self.root / "resources")

    def test_export_is_stable_excludes_fixtures_and_preserves_runtime(self):
        self.runtime.mkdir(parents=True)
        private = self.runtime / "pairing.json"
        private.write_text("private pairing")
        dest = self.export()
        original_inode = (dest / "reader.js").stat().st_ino
        self.assertEqual(dest, (self.runtime.parent / "browser-extension").resolve())
        self.assertEqual(self.export(), dest)
        self.assertEqual((dest / "reader.js").stat().st_ino, original_inode)
        self.assertFalse((dest / "test-reader.cjs").exists())
        self.assertFalse((dest / "runtime.log").exists())
        self.assertFalse((dest / "personal-catalog.json").exists())
        self.assertEqual(private.read_text(), "private pairing")

    def test_upgrade_replaces_only_export_and_repairs_missing_resource(self):
        dest = self.export()
        (self.source / "reader.js").write_text("new reader")
        self.export()
        self.assertEqual((dest / "reader.js").read_text(), "new reader")
        (dest / "reader.js").unlink()
        self.export()
        self.assertTrue((dest / "reader.js").exists())

    def test_export_failure_restores_previous_component(self):
        dest = self.export()
        (self.source / "reader.js").write_text("upgrade")
        original = Path.rename
        def fail_staging(path, target):
            if path.name.startswith(".extension-stage-"):
                raise OSError("simulated disk failure")
            return original(path, target)
        with patch.object(Path, "rename", fail_staging):
            with self.assertRaises(OSError):
                self.export()
        self.assertEqual((dest / "reader.js").read_text(), "read only")

    def test_missing_bundle_component_does_not_destroy_export(self):
        dest = self.export()
        (self.source / "manifest.json").unlink()
        with self.assertRaises(RuntimeError):
            self.export()
        self.assertTrue((dest / "manifest.json").exists())

    def test_platform_runtime_lives_outside_app(self):
        with patch.object(platform_paths.sys, "platform", "darwin"), patch.object(Path, "home", return_value=self.root):
            self.assertEqual(platform_paths.runtime_path(), self.root / "Library" / "Application Support" / "SJTU Course Watch" / "runtime")
        with patch.object(platform_paths.sys, "platform", "win32"), patch.dict(platform_paths.os.environ, {"LOCALAPPDATA": str(self.root / "Local")}):
            self.assertEqual(platform_paths.runtime_path(), self.root / "Local" / "SJTU Course Watch" / "runtime")


class LauncherTests(unittest.TestCase):
    def probe_data(self, data):
        stream = io.BytesIO(json.dumps(data).encode())
        with patch.object(launcher.urllib.request, "build_opener") as opener:
            opener.return_value.open.return_value = stream
            return launcher.probe(17888)

    def test_version_and_protocol_are_both_required(self):
        state = {"product": launcher.PRODUCT, "version": launcher.VERSION, "protocol": launcher.PROTOCOL}
        self.assertEqual(self.probe_data(state), state)
        for invalid in ({"detector": {}, "config": {}, "connected": True},
                        {**state, "version": "1.1.3"}, {**state, "protocol": "selection_drop_v2"}):
            with self.assertRaises(launcher.LaunchError):
                self.probe_data(invalid)

    def test_collision_prevents_export_and_spawn(self):
        with patch.object(launcher, "probe", side_effect=launcher.LaunchError("old service")), \
             patch.object(launcher, "export_extension") as export, \
             patch.object(launcher, "start_background") as start, \
             patch.object(launcher, "display_error"):
            self.assertEqual(launcher.main(["--headless"]), 1)
            export.assert_not_called()
            start.assert_not_called()

    def test_connection_refused_is_free_port_but_non_http_listener_is_not(self):
        with patch.object(launcher.urllib.request, "build_opener") as opener:
            opener.return_value.open.side_effect = OSError("no HTTP response")
            with patch.object(launcher.socket, "create_connection", side_effect=ConnectionRefusedError):
                self.assertIsNone(launcher.probe(17888))
            with patch.object(launcher.socket, "create_connection"):
                with self.assertRaises(launcher.LaunchError):
                    launcher.probe(17888)

    def test_timeout_checks_bind_instead_of_assuming_port_is_busy(self):
        with patch.object(launcher.urllib.request, "build_opener") as opener, \
             patch.object(launcher.socket, "create_connection", side_effect=TimeoutError), \
             patch.object(launcher.socket, "socket") as sock:
            opener.return_value.open.side_effect = OSError("no response")
            self.assertIsNone(launcher.probe(17888))
            sock.return_value.__enter__.return_value.bind.assert_called_once_with(("127.0.0.1", 17888))

    def test_timeout_with_failed_bind_still_rejects_collision(self):
        with patch.object(launcher.urllib.request, "build_opener") as opener, \
             patch.object(launcher.socket, "create_connection", side_effect=TimeoutError), \
             patch.object(launcher.socket, "socket") as sock:
            opener.return_value.open.side_effect = OSError("no response")
            sock.return_value.__enter__.return_value.bind.side_effect = OSError("port busy")
            with self.assertRaises(launcher.LaunchError):
                launcher.probe(17888)

    def test_frozen_child_uses_bundled_executable_no_external_python(self):
        with patch.object(launcher.sys, "frozen", True, create=True), patch.object(launcher.sys, "executable", "/Applications/Watch.app/Contents/MacOS/SJTUCourseWatch"):
            cmd = launcher.child_command(Path("/tmp/test runtime"), 17888, True)
        self.assertEqual(cmd[:2], ["/Applications/Watch.app/Contents/MacOS/SJTUCourseWatch", "--serve"])
        self.assertIn(str(Path("/tmp/test runtime")), cmd)
        self.assertIn("--no-audio", cmd)


if __name__ == "__main__":
    unittest.main()
