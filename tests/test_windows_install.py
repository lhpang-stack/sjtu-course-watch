import importlib.util
from pathlib import Path
import tempfile
import unittest
import zipfile

spec = importlib.util.spec_from_file_location("installed", Path(__file__).resolve().parents[1] / "scripts/check/verify_windows_install.py")
installed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installed)


class InstalledTests(unittest.TestCase):
    def test_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "fixture.zip"
            binary = root / (installed.APP + ".exe")
            binary.write_bytes(b"fixture")
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.write(binary, installed.APP + "/" + binary.name)
            with self.assertRaises(ValueError):
                installed.verify_files(root, archive)
            (root / "Uninstall.exe").touch()
            self.assertEqual(installed.verify_files(root, archive), 1)
            binary.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                installed.verify_files(root, archive)
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr(installed.APP + "/../outside", b"")
            with self.assertRaises(ValueError):
                installed.verify_files(root, archive)

    def test_registration(self):
        root = Path("SJTU Course Watch")
        values = dict(DisplayName=installed.APP, DisplayIcon=str(root / (installed.APP + ".exe")),
                      UninstallString=f'"{root / "Uninstall.exe"}"')
        installed.verify_registration(root, values.__getitem__)
        values["UninstallString"] = values["UninstallString"].strip('"')
        with self.assertRaises(ValueError):
            installed.verify_registration(root, values.__getitem__)
