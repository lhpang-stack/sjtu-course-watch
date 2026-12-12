"""Wrap a verified portable build in a per-user Windows installer and compare its payload."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

APP = "SJTU选课助手"
ROOT = Path(__file__).resolve().parents[2]


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def build(archive):
    report = json.loads(archive.with_suffix(".static.json").read_text())
    if not report["staticChecksPassed"] or digest(archive) != report["sha256"]:
        raise ValueError("Unverified portable package")
    target = archive.with_name(archive.stem + "-Setup.exe")
    with tempfile.TemporaryDirectory(dir=archive.parent) as tmp:
        stage = Path(tmp)
        with zipfile.ZipFile(archive) as bundle:
            names = bundle.namelist()
            if len(names) != report["entries"] or len(set(n.casefold() for n in names)) != len(names):
                raise ValueError("Unexpected file count")
            for name in names:
                if (not name.startswith(APP + "/") or any(c in name for c in '\\:$"\r\n')
                        or any(part in ("", ".", "..") for part in name.split("/"))):
                    raise ValueError(name)
            bundle.extractall(stage)
        payload = stage / "payload"
        (stage / APP).rename(payload)
        files = sorted(p.relative_to(payload) for p in payload.rglob("*") if p.is_file())
        dirs = sorted({p for f in files for p in f.parents if p.parts}, reverse=True)
        for name, cmd, paths in (("cleanup.nsh", "Delete", files), ("directories.nsh", "RMDir", dirs)):
            with (stage / name).open("w", encoding="utf-8-sig") as stream:
                for path in paths:
                    dest = '"$INSTDIR\\' + str(path).replace("/", "\\") + '"'
                    if cmd == "Delete":
                        print("IfFileExists", dest, "0 +2", file=stream)
                    print(cmd, dest, file=stream)
        shutil.copyfile(ROOT / "packaging/windows/setup.nsi", stage / "setup.nsi")
        subprocess.run(["makensis", "-V2", "-INPUTCHARSET", "UTF8", "-DOUTPUT=setup.exe", "setup.nsi"],
                       cwd=stage, check=True)
        subprocess.run(["7zz", "x", "-y", "-ocheck", "setup.exe"], cwd=stage, check=True)
        for path in files:
            if digest(payload / path) != digest(stage / "check" / path):
                raise ValueError(f"Installer payload mismatch: {path}")
        if not (stage / "check/Uninstall.exe").is_file():
            raise ValueError("Missing uninstaller")
        (stage / "setup.exe").replace(target)
    result = dict(sourceCommit=report["sourceCommit"], portableSha256=report["sha256"],
                  sha256=digest(target), filesCompared=len(files), windowsExecutionVerified=False)
    target.with_suffix(".static.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    build(parser.parse_args().archive.resolve())
