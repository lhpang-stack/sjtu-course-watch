import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from sjtu_course_watch.installation_check import check_installation, show_result


class InstallationCheckTests(unittest.TestCase):
    def test_isolated_child_and_strict_success(self):
        valid = dict(product="sjtu-course-watch", passed=True, schoolRequestsMade=False,
                     checks=[{"passed": True}])
        for change in ({}, {"checks": []}, {"checks": [{"passed": False}]},
                       {"schoolRequestsMade": True}, {"passed": False}):
            def runner(command, **options):
                self.assertEqual(command[:2], ["fixture.exe", "--desktop-check"])
                path = Path(command[2])
                self.assertEqual(str(path.parent), options["cwd"])
                self.assertEqual(options["env"]["QT_QPA_PLATFORM"], "offscreen")
                path.write_text(json.dumps({**valid, **change}), encoding="utf-8")
                return subprocess.CompletedProcess(command, 0)
            with patch("subprocess.run", side_effect=runner):
                self.assertEqual(check_installation("fixture.exe"), not change)

    def test_timeout_missing_and_invalid_reports(self):
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("fixture", 90)):
            self.assertFalse(check_installation("fixture.exe"))
        with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0)):
            self.assertFalse(check_installation("fixture.exe"))

    def test_localized_result_uses_no_user_data_in_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            for locale, phrase in (("en", "Offline check"), ("zh-CN", "本机自检"), ("zh-TW", "本機自檢")):
                (Path(tmp) / "ui-locale.txt").write_text(locale, encoding="utf-8")
                for passed in (True, False):
                    with patch("sjtu_course_watch.installation_check.check_installation", return_value=passed), \
                         patch("sjtu_course_watch.platform_services.show_windows_message") as dialog:
                        self.assertEqual(show_result(tmp), int(not passed))
                        self.assertIn(phrase, dialog.call_args.args[1])
                        self.assertNotIn(tmp, dialog.call_args.args[0])
                        self.assertEqual(dialog.call_args.kwargs["error"], not passed)
