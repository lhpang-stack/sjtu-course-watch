"""Compare an installed copy with its trusted ZIP before offline launch tests."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import tempfile
import zipfile

APP = "SJTU选课助手"
KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\SJTUCourseWatch"


def verify_files(root, archive):
    expected = set()
    with zipfile.ZipFile(archive) as bundle:
        for entry in bundle.infolist():
            folder, _, name = entry.filename.partition("/")
            path = PureWindowsPath(name)
            if (folder != APP or not name or path.anchor or ":" in name or "\\" in name
                    or any(part in ("", ".", "..") for part in name.split("/"))
                    or name.casefold() in expected):
                raise ValueError("Invalid portable package path")
            expected.add(name.casefold())
            installed = root / name
            if not installed.resolve().is_relative_to(root.resolve()) or not installed.is_file():
                raise ValueError(f"Missing or redirected file: {name}")
            with installed.open("rb") as local, bundle.open(entry) as original:
                if hashlib.file_digest(local, "sha256").digest() != hashlib.file_digest(original, "sha256").digest():
                    raise ValueError(f"Installed file differs: {name}")
    if (APP + ".exe").casefold() not in expected or not (root / "Uninstall.exe").is_file():
        raise ValueError("Missing application or uninstaller")
    return len(expected)


def verify_registration(root, read):
    if (read("DisplayName") != APP or read("DisplayIcon") != str(root / (APP + ".exe"))
            or read("UninstallString") != f'"{root / "Uninstall.exe"}"'):
        raise ValueError("Unexpected Windows uninstall registration")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("Run on Windows after installing the matching Setup.exe")
    import winreg
    from check_packaged_desktop import check_desktop
    from verify_local_service import run_check
    from sjtu_course_watch.installation_check import _diagnosis

    root = Path(os.environ["LOCALAPPDATA"]) / "Programs" / "SJTU Course Watch"
    count = verify_files(root, args.archive)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
        verify_registration(root, lambda name: winreg.QueryValueEx(key, name)[0])
    binary = root / (APP + ".exe")
    with tempfile.TemporaryDirectory(prefix="SJTU 安装验证 ") as directory:
        desktop = check_desktop(binary, Path(directory) / "installed.exe", directory)
        if _diagnosis(desktop, 0) or not run_check(binary)["passed"]:
            raise RuntimeError("Installed desktop or service check failed")
    with args.archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    print(json.dumps(dict(archiveSha256=digest, installedFiles=count, registration=True,
                          offlineDesktop=True, localService=True, uninstallExecuted=False)))


if __name__ == "__main__":
    main()
