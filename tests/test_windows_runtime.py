"""Host-independent tests of the Windows runtime preparation step."""
import json
from pathlib import Path
from unittest.mock import patch
import struct
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/build"))
try:
    from build_windows_setup import build
    from prepare_windows import digest, unpack
    from windows_host import icon_resource
finally:
    sys.path.pop(0)


class WindowsRuntimeTests(unittest.TestCase):
    def test_single_icon_resource_has_correct_alignment_and_group_id(self):
        icon = struct.pack("<HHHBBBBHHII", 0, 1, 1, 16, 16, 0, 0, 1, 32, 3, 22) + b"png"
        data = icon_resource(icon)
        self.assertEqual(data[64:68], b"png"+bytes(1))
        self.assertEqual(struct.unpack_from("<HH", data, 76), (65535, 14))
        self.assertEqual(data[100:120], icon[:18] + bytes([1, 0]))
        with self.assertRaises(ValueError):
            icon_resource(icon[:-1])

    def test_runtime_validation_rejects_corruption_collisions_and_escape(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, target = root / "test.zip", root / "runtime"
            with zipfile.ZipFile(source, "w") as archive:
                archive.writestr("example.py", "a")
            with self.assertRaisesRegex(ValueError, "Digest"):
                unpack(source, target, "incorrect")
            self.assertFalse(target.exists())
            unpack(source, target, digest(source))
            for name in ("example.py", "../escape", "example.data/files", "d:/invalid"):
                with zipfile.ZipFile(source, "w") as archive:
                    archive.writestr(name, "b")
                with self.assertRaises(ValueError):
                    unpack(source, target, digest(source))
            self.assertEqual((target / "example.py").read_text(), "a")
            self.assertFalse((root / "escape").exists())

    def test_installer_removes_only_packaged_files_and_empty_directories(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "demo.zip"
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("SJTU选课助手/_internal/空 格/a.py", "pass")
                bundle.writestr("SJTU选课助手/SJTU选课助手.exe", "test")
            archive.with_suffix(".static.json").write_text(json.dumps(
                dict(entries=2, staticChecksPassed=True, sha256=digest(archive))))
            def inspect(command, cwd, check):
                files = (cwd / "cleanup.nsh").read_text(encoding="utf-8-sig").splitlines()
                dirs = (cwd / "directories.nsh").read_text(encoding="utf-8-sig").splitlines()
                self.assertEqual(len(files), 4)
                for path in (r"_internal\空 格\a.py", "SJTU选课助手.exe"):
                    self.assertIn(f'IfFileExists "$INSTDIR\\{path}" 0 +2', files)
                    self.assertIn(f'Delete "$INSTDIR\\{path}"', files)
                self.assertEqual(dirs, [r'RMDir "$INSTDIR\_internal\空 格"', r'RMDir "$INSTDIR\_internal"'])
                raise InterruptedError
            with patch("build_windows_setup.subprocess.run", side_effect=inspect):
                with self.assertRaises(InterruptedError):
                    build(archive)
            self.assertFalse(archive.with_name("demo-Setup.exe").exists())
            with archive.open("ab") as handle:
                handle.write(b"changed")
            with self.assertRaisesRegex(ValueError, "Unverified"):
                build(archive)
