import unittest
from pathlib import Path
import tempfile
from unittest.mock import Mock, patch

from sjtu_course_watch.translation import OfflineTranslator


class FakeTranslator(OfflineTranslator):
    @property
    def available(self):
        return True

    def _infer(self, values, pair):
        return ["Physics" for value in values]


class TranslationTests(unittest.TestCase):
    def test_unknown_free_text_uses_local_model_and_identifiers_survive(self):
        translator = FakeTranslator()
        self.assertEqual(translator.translate([{"text": "PHY1262大学物理"}], "en"), ["PHY1262 Physics"])
        with self.assertRaises(ValueError):
            translator.translate([{"text": "大学物理"}], "fr")

    def test_numbers_and_ascii_are_returned_exactly(self):
        source = "EE1503 · 2026-2027-1 · 9/15"
        self.assertEqual(FakeTranslator().translate([{"text": source}], "en"), [source])

    def test_identifiers_numerals_and_separators_survive_in_prose(self):
        output = FakeTranslator().translate([{"text": "EE1503 · 工程实践I 9/15"}], "en")[0]
        self.assertTrue(output.startswith("EE1503 · "))
        self.assertIn("I", output)
        self.assertTrue(output.endswith("9/15"))

    def test_schedule_preserves_periods_and_weeks(self):
        translator = FakeTranslator()
        self.assertEqual(translator.translate([{"text": "星期五第9-10节{1-16周}", "kind": "schedule"}], "en"),
                         ["Fri · periods 9-10 · weeks 1-16"])
        self.assertEqual(translator.translate([{"text": "星期三第1-2节{1-15周(单)}", "kind": "schedule"}], "en"),
                         ["Wed · periods 1-2 · weeks 1-15 · odd"])

    def test_oversized_and_unexpected_requests_rejected_before_inference(self):
        translator = FakeTranslator()
        for locale, values in [("de", [{"text": "课程"}]), ("en", []),
                ("en", [{"text": "课程", "url": "https://example.com"}]),
                ("en", [{"text": "x" * 4001}]), ("en", [{"text": "课程", "kind": "cookie"}])]:
            with self.assertRaises(ValueError):
                translator.translate(values, locale)

    def test_missing_models_are_explicit_failure(self):
        with tempfile.TemporaryDirectory() as path:
            translator = OfflineTranslator(Path(path))
            self.assertFalse(translator.available)
            with self.assertRaises(RuntimeError):
                translator.translate([{"text": "课程"}], "en")

    def test_windows_model_loading_keeps_unicode_paths_in_python(self):
        with tempfile.TemporaryDirectory(prefix='翻译 模型 ') as directory:
            root = Path(directory)
            model = root / 'zh_en' / 'model'
            model.mkdir(parents=True)
            (model / 'model.bin').write_bytes(b'original-model')
            (model / 'config.json').write_bytes(b'{}')
            (root / 'zh_en' / 'sentencepiece.model').write_bytes(b'original-tokenizer')
            self.assertTrue(OfflineTranslator(root).available)
            backend, tokenizer = Mock(), Mock()
            with patch.dict('sys.modules', {'ctranslate2': backend, 'sentencepiece': tokenizer}), \
                 patch('sjtu_course_watch.translation.sys.platform', 'win32'):
                OfflineTranslator(root)._engine('zh_en')
            options = backend.Translator.call_args.kwargs
            self.assertEqual(options['files']['model.bin'], b'original-model')
            self.assertEqual(options['device'], 'cpu')
            self.assertEqual(backend.Translator.call_args.args, ('zh_en',))
            tokenizer.SentencePieceProcessor.assert_called_once_with(model_proto=b'original-tokenizer')


if __name__ == "__main__":
    unittest.main()
