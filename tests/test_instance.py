"""No desktop libraries required to check runtime ownership."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from sjtu_course_watch.instance import channel_name, own_runtime
from sjtu_course_watch.startup_ui import error_text


class InstanceTests(unittest.TestCase):
    def test_runtime_alias_and_independent_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime = root / "助手"
            alias = root / "other" / ".." / "助手"
            self.assertEqual(channel_name(alias), channel_name(runtime))
            with own_runtime(runtime) as first, own_runtime(root / "other") as second:
                self.assertTrue(first and second)
                with own_runtime(alias) as duplicate:
                    self.assertFalse(duplicate)
            with own_runtime(runtime) as restarted:
                self.assertTrue(restarted)

    def test_os_releases_ownership_after_abrupt_child_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
            subprocess.run([sys.executable, "-c",
                "from sjtu_course_watch.instance import own_runtime\n"
                "import os, sys\n"
                "with own_runtime(sys.argv[1]) as primary: os._exit(0 if primary else 1)",
                directory], check=True, env=env, timeout=10)
            with own_runtime(directory) as primary:
                self.assertTrue(primary)

    def test_connection_hint_includes_port_in_all_locales(self):
        with tempfile.TemporaryDirectory() as directory:
            messages = [error_text(directory, locale, "technical", True, port=19999)[1]
                        for locale in ("zh-CN", "zh-TW", "en", "fr")]
            self.assertEqual(len(set(messages)), 4)
            for message in messages:
                self.assertIn("19999", message)
                self.assertNotIn("technical", message)
