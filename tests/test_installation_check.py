import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from sjtu_course_watch.installation_check import _REQUIRED, _diagnosis, check_installation, show_result


class InstallationCheckTests(unittest.TestCase):
    def test_light_desktop_report_is_accepted_but_missing_or_legacy_shell_is_not(self):
        # Independent sample of the native report, not generated from _REQUIRED.
        names = [
            "native transport connected", "school session uses isolated private storage",
            "isolated reader installed", "school page untouched during check",
            "offline models bundled", "native traditional translation bundled",
            "only the English model is bundled", "English inference works locally",
            "English preserves course identifiers", "embedded dashboard loads without external browser",
            "dashboard renders monitoring view", "dashboard cannot access school native channel",
            "native tabs follow English interface",
        ]
        report = dict(product="sjtu-course-watch", passed=True, schoolRequestsMade=False,
                      checks=[dict(name=name, passed=True) for name in names])
        self.assertEqual(_diagnosis(report, 0), "incomplete")
        report["checks"].append(dict(name="native chrome follows dark theme", passed=True))
        self.assertEqual(_diagnosis(report, 0), "incomplete")
        report["checks"][-1]["name"] = "native chrome uses light background"
        self.assertIsNone(_diagnosis(report, 0))

    def test_isolated_child_and_strict_success(self):
        valid = dict(product="sjtu-course-watch", passed=True, schoolRequestsMade=False,
                     checks=[{"name": name, "passed": True} for group in _REQUIRED.values() for name in group])
        for change in ({}, {"checks": valid["checks"][:-1]}, {"checks": []}, {"checks": [{"passed": False}]},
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

    def test_failure_reports_map_to_safe_categories_even_on_child_error(self):
        for group, checks in _REQUIRED.items():
            for name in checks:
                report = dict(product="sjtu-course-watch", schoolRequestsMade=False,
                              checks=[dict(name=name, passed=False)], passed=False)
                self.assertEqual(_diagnosis(report, 1), group)
        report["checks"] = [dict(name="offline translation engine private-data", passed=False)]
        self.assertEqual(_diagnosis(report, 1), "translation")
        report["checks"] = [dict(name="desktop check completed within deadline", passed=False)]
        self.assertEqual(_diagnosis(report, 1), "timeout")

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
                    with patch("sjtu_course_watch.installation_check.diagnose_installation", return_value=None if passed else "translation"), \
                         patch("sjtu_course_watch.platform_services.show_windows_message") as dialog:
                        self.assertEqual(show_result(tmp), int(not passed))
                        self.assertIn(phrase, dialog.call_args.args[1])
                        self.assertNotIn(tmp, dialog.call_args.args[0])
                        self.assertEqual(dialog.call_args.kwargs["error"], not passed)
