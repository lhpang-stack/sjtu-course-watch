import tempfile
from pathlib import Path
import unittest

from sjtu_course_watch.startup_ui import error_text, read_locale, save_locale


class StartupLanguageTests(unittest.TestCase):
    def test_preference_is_validated_and_diagnostics_remain_separate(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            self.assertEqual(read_locale(runtime), 'zh-CN')
            (runtime / 'ui-locale.txt').write_text('fr')
            self.assertEqual(read_locale(runtime), 'zh-CN')
            save_locale(runtime, 'en')
            save_locale(runtime, 'invalid')
            self.assertEqual(read_locale(runtime), 'en')
            title, message = error_text(runtime, read_locale(runtime), '原始技术错误', True)
            self.assertIn('local connection', message)
            self.assertNotIn('原始技术错误', message)
            self.assertEqual((runtime / 'launch-error.log').read_text(encoding='utf-8'), '原始技术错误')
            (runtime / 'ui-locale.txt').write_bytes(b'\xff')
            self.assertEqual(read_locale(runtime), 'zh-CN')

    def test_three_languages_work_without_translation_dependencies(self):
        with tempfile.TemporaryDirectory() as directory:
            for language in ['zh-CN', 'zh-TW', 'en']:
                save_locale(directory, language)
                title, message = error_text(directory, read_locale(directory), 'ImportError')
                self.assertTrue(title)
                self.assertTrue(message)
                self.assertNotIn('ImportError', message)
