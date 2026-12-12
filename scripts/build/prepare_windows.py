"""Prepare and statically verify a Windows runtime without executing Windows code."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

from windows_host import ROOT, compile_host

TOOLS = ROOT / "build/win-tools"
WHEELS = ROOT / "build/windows-wheels"
LOCK = ROOT / "packaging/windows/runtime-lock.json"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def unpack(source, target, expected):
    if digest(source) != expected:
        raise ValueError(f"Digest mismatch: {source.name}")
    with zipfile.ZipFile(source) as archive:
        for name in archive.namelist():
            path = (target / name).resolve()
            if not path.is_relative_to(target.resolve()) or "\\" in name or ":" in name or ".data/" in name:
                raise ValueError(f"Unexpected runtime path: {name}")
            if path.is_file() and path.read_bytes() != archive.read(name):
                raise ValueError(f"Runtime file conflict: {name}")
            archive.extract(name, target)


def prepare(target):
    lock = json.loads(LOCK.read_text())
    embedded = TOOLS / "python.zip"
    if not embedded.exists():
        subprocess.run(["curl", "--fail", "--location", "--output", embedded, lock["url"]], check=True)
    unpack(embedded, target, lock["python"])
    for name, checksum in lock["wheels"].items():
        unpack(WHEELS / name, target, checksum)
    # Keep Python's isolated ._pth configuration. No user packages or PATH lookup.
    (target / "python312._pth").write_bytes(b"python312.zip\r\n.\r\n")


def verify(host, runtime):
    import pefile
    program = pefile.PE(str(host))
    if program.FILE_HEADER.Machine != 0x8664 or program.OPTIONAL_HEADER.Subsystem != 2:
        raise ValueError("Expected an x64 Windows GUI program")
    resources = {e.id: e for e in program.DIRECTORY_ENTRY_RESOURCE.entries}
    frame = resources[3].directory.entries[0].directory.entries[0].data.struct
    if 14 not in resources or program.get_data(frame.OffsetToData, frame.Size) != (TOOLS / "app.ico").read_bytes()[22:]:
        raise ValueError("App icon mismatch")
    python = pefile.PE(str(runtime / "python312.dll"))
    if not any(e.name == b"Py_Main" for e in python.DIRECTORY_ENTRY_EXPORT.symbols):
        raise ValueError("Embedded Python entry point missing")
    required = ["python312.zip", "python3.dll", "LICENSE.txt", "PySide6/QtWebEngineProcess.exe",
                "PySide6/plugins/platforms/qwindows.dll", "PySide6/resources/icudtl.dat",
                "PySide6/resources/qtwebengine_resources.pak", "shiboken6/Shiboken.pyd",
                "PySide6/QtWebEngineWidgets.pyd", "PySide6/QtWebChannel.pyd",
                "ctranslate2/ctranslate2.dll", "opencc/config/s2tw.json"]
    for name in required:
        if not (runtime / name).is_file():
            raise ValueError(f"Missing runtime file: {name}")
    print("PASS x64 GUI host, icon, Python entry point, Qt browser and local translation files (static only)")


def main():
    sys.path.insert(0, str(TOOLS / "toolchain"))
    host = compile_host(TOOLS)
    with tempfile.TemporaryDirectory(dir=TOOLS, prefix="测试 runtime ") as temp:
        runtime = Path(temp)
        prepare(runtime)
        verify(host, runtime)


if __name__ == "__main__":
    main()
