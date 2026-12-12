"""Version updates and package provenance, without changing the checkout."""
from contextlib import redirect_stdout
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load_tool(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sync_version = load_tool('sync_version', 'scripts/sync_version.py')
build_metadata = load_tool('build_metadata', 'scripts/build/build_metadata.py')


class ToolFixture(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.version = self.write('src/sjtu_course_watch/version.py',
                                  'VERSION = "1.1.0"\nRELEASE_CHANNEL = "candidate"\n'
                                  'LATEST_RELEASED_VERSION = "1.0.1"\nPROTOCOL = "catalog_monitor_v4"\n')

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path


class VersionTests(ToolFixture):
    def setUp(self):
        super().setUp()
        self.extension = 'src/sjtu_course_watch/resources/extension/'
        self.write(self.extension + 'manifest.json', '{"version": "1.1.0"}')
        self.write(self.extension + 'reader.js', "(() => {\n  const VERSION = '1.1.0';\n})();\n")
        self.write(self.extension + 'worker.js', "const VERSION = '1.1.0';\n")
        self.home = self.write('README.md', '# Product home')
        self.release_doc = self.write('docs/development/RELEASE.md', '# Product\n<!-- version-status:start -->\n'
                                'outdated\n<!-- version-status:end -->\nKeep this text.\n')

    def run_tool(self, *arguments):
        with patch.object(sync_version, 'ROOT', self.root), redirect_stdout(io.StringIO()):
            sync_version.main(list(arguments))

    def snapshot(self):
        return {path.relative_to(self.root): path.read_bytes()
                for path in self.root.rglob('*') if path.is_file()}

    def test_update_keeps_released_version_and_syncs_all_consumers(self):
        self.run_tool('--set', '1.2.0', '--channel', 'candidate')
        metadata = runpy.run_path(str(self.version))
        self.assertEqual(metadata['VERSION'], '1.2.0')
        self.assertEqual(metadata['LATEST_RELEASED_VERSION'], '1.0.1')
        manifest = json.loads((self.root / self.extension / 'manifest.json').read_text())
        self.assertEqual(manifest['version'], '1.2.0')
        self.assertIn("  const VERSION = '1.2.0';", (self.root / self.extension / 'reader.js').read_text())
        self.assertIn('| 已发布 | 1.0.1 |', self.release_doc.read_text(encoding='utf-8'))
        self.assertEqual(self.home.read_text(), '# Product home')
        self.assertIn('Keep this text.', self.release_doc.read_text())
        before = self.snapshot()
        self.run_tool('--check')
        self.assertEqual(self.snapshot(), before)

    def test_check_detects_release_doc_drift_without_writing(self):
        before = self.snapshot()
        with self.assertRaisesRegex(SystemExit, 'RELEASE.md version status mismatch'):
            self.run_tool('--check')
        self.assertEqual(self.snapshot(), before)
        self.run_tool('--docs')
        self.run_tool('--check')

    def test_rejected_downgrade_leaves_every_file_unchanged(self):
        before = self.snapshot()
        with self.assertRaisesRegex(SystemExit, 'Released version cannot exceed'):
            self.run_tool('--set', '1.0.0')
        self.assertEqual(self.snapshot(), before)

    def test_broken_query_literal_does_not_leave_a_partial_upgrade(self):
        self.write(self.extension + 'worker.js', '// missing version declaration\n')
        before = self.snapshot()
        with self.assertRaisesRegex(SystemExit, 'Expected one version literal'):
            self.run_tool('--set', '1.2.0')
        self.assertEqual(self.snapshot(), before)

    def test_docs_refresh_does_not_hide_static_version_mismatch(self):
        self.write(self.extension + 'manifest.json', '{"version": "1.0.1"}')
        before = self.snapshot()
        with self.assertRaisesRegex(SystemExit, 'Version mismatch'):
            self.run_tool('--docs')
        self.assertEqual(self.snapshot(), before)


class InstallerTests(ToolFixture):
    def setUp(self):
        super().setUp()
        self.image = load_tool('make_disk_image', 'scripts/build/make_disk_image.py')
        self.app = self.root / 'SJTU选课助手.app'
        self.info = self.write('SJTU选课助手.app/Contents/Resources/build-info.json', 'info')
        self.guide = self.write('开始使用.txt', 'guide')

    def verify(self):
        return self.image.verify_layout(self.root, b'info', b'guide')

    def test_missing_shortcut_and_duplicate_app(self):
        with self.assertRaisesRegex(ValueError, 'shortcut'):
            self.verify()
        (self.root / 'other.app').mkdir()
        with self.assertRaisesRegex(ValueError, 'one self-contained'):
            self.verify()

    def test_layout_requires_matching_application_and_guide(self):
        try:
            (self.root / 'Applications').symlink_to('/Applications', target_is_directory=True)
        except OSError as exc:
            self.skipTest(str(exc))
        self.assertEqual(self.verify(), self.app)
        self.info.write_bytes(b'unexpected')
        with self.assertRaisesRegex(ValueError, 'provenance'):
            self.verify()
        self.guide.write_bytes(b'outdated')
        with self.assertRaisesRegex(ValueError, 'guide'):
            self.verify()


class ProvenanceTests(ToolFixture):
    def metadata(self, target, architecture, git_available=True):
        def command_output(command, **kwargs):
            if command[0] != 'git':
                self.assertEqual(command[0], '/chosen/build/python')
                return json.dumps({'python': '3.14.0', 'builder': 'PyInstaller 6.22.3'})
            if not git_available:
                raise FileNotFoundError('git')
            if command[1:] == ['rev-parse', 'HEAD']:
                return 'a' * 40 + '\n'
            if command[1:] == ['status', '--porcelain']:
                return ' M scripts/run_app.py\n'
            raise AssertionError(command)

        with patch.object(build_metadata, 'ROOT', self.root), \
                patch.object(build_metadata.subprocess, 'check_output', side_effect=command_output):
            return build_metadata.build_metadata(target, architecture, '/chosen/build/python')

    def test_platform_packages_record_same_sources_and_actual_commit(self):
        source = self.write('scripts/run_app.py', '# entry\n')
        self.write('packaging/translation-models.json', '{}')
        self.write('licenses/notice.txt', 'license')
        self.write('src/sjtu_course_watch/__pycache__/cache.pyc', 'cache')
        self.write('runtime/pairing.json', 'private')
        self.write('build/models/model.bin', 'output')
        mac = self.metadata('macOS', 'arm64')
        windows = self.metadata('Windows', 'x64')
        self.assertEqual(mac['sourceHashes'], windows['sourceHashes'])
        self.assertEqual(mac['revision'], 'a' * 40)
        self.assertTrue(mac['sourceDirty'])
        self.assertEqual(mac['releaseChannel'], 'candidate')
        self.assertEqual(mac['python'], '3.14.0')
        self.assertEqual(mac['sourceHashes']['scripts/run_app.py'],
                         hashlib.sha256(source.read_bytes()).hexdigest())
        self.assertIn('licenses/notice.txt', mac['sourceHashes'])
        self.assertFalse(any('cache' in name or name.startswith(('runtime/', 'build/'))
                             for name in mac['sourceHashes']))

    def test_source_archive_retains_hashes_without_inventing_a_tag(self):
        metadata = self.metadata('Windows', 'x64', git_available=False)
        self.assertEqual(metadata['revision'], 'source-tree')
        self.assertIsNone(metadata['sourceCommit'])
        self.assertIsNone(metadata['sourceDirty'])
        self.assertIn('src/sjtu_course_watch/version.py', metadata['sourceHashes'])


if __name__ == '__main__':
    unittest.main()
