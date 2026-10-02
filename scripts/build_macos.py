#!/usr/bin/env python3
"""Build a self-contained Mac app ZIP; never include local student data."""
from __future__ import annotations
import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import sysconfig
import venv
from make_app_icon import generate as generate_icon
from prepare_translation_models import prepare as prepare_models

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from sjtu_course_watch.version import VERSION


def run(command, **kwargs):
    subprocess.run([str(value) for value in command], check=True, **kwargs)


def main():
    subprocess.run([sys.executable, str(ROOT / "scripts/sync_version.py"), "--check"], check=True)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist" / "releases")
    parser.add_argument("--skip-smoke", action="store_true", help="Only for debugging; not a validated release")
    args = parser.parse_args()
    if sys.platform != "darwin" or platform.machine() != "arm64":
        parser.error("This iteration builds on an Apple Silicon Mac only.")
    build_python = ROOT / ".venv-native-build" / "bin" / "python"
    if not build_python.exists():
        venv.EnvBuilder(with_pip=True).create(build_python.parents[1])
    requirements = ROOT / "packaging" / "requirements-build.txt"
    run([build_python, "-m", "pip", "install", "--disable-pip-version-check", "--no-cache-dir", "-r", requirements])
    prepare_models()
    stage = ROOT / "build" / "release-resources"
    licenses = stage / "licenses"
    licenses.mkdir(parents=True, exist_ok=True)
    for notice in (ROOT / "licenses").glob("*.txt"):
        shutil.copyfile(notice, licenses / notice.name)
    run([build_python, ROOT / 'scripts/collect_desktop_licenses.py', licenses])
    generate_icon(stage / "app.icns")
    python_license = Path(sysconfig.get_path("stdlib")) / "LICENSE.txt"
    if python_license.exists():
        shutil.copyfile(python_license, licenses / "Python-LICENSE.txt")
    else:
        raise SystemExit("Missing Python LICENSE.txt; release must retain the runtime license.")
    run([build_python, "-c", "import importlib.metadata,pathlib,shutil,sys; d=importlib.metadata.distribution('pyinstaller'); p=next(d.locate_file(f) for f in d.files if str(f).endswith('COPYING.txt')); shutil.copyfile(p,pathlib.Path(sys.argv[1])/'PyInstaller-COPYING.txt')", licenses])
    source_files = sorted(p for p in (ROOT / "src").rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    source_files.append(ROOT / "scripts/run_app.py")
    source_hashes = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
                     for p in source_files if p.is_file() and not p.name.startswith("test-")}
    info = {"product": "sjtu-course-watch", "version": VERSION,
            "revision": f"v{VERSION}", "architecture": "arm64", "python": platform.python_version(),
            "builder": "PyInstaller 6.22.3", "builtOnMacOS": platform.mac_ver()[0],
            "developerIdSigned": bool(os.environ.get("SJTU_CODESIGN_IDENTITY")),
            "notarized": False, "sourceHashes": source_hashes}
    (stage / "build-info.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    appdist = ROOT / "dist" / "macos"
    build_env = {**os.environ, "PYINSTALLER_CONFIG_DIR": str(ROOT / "build" / "pyinstaller-cache")}
    run([build_python, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", appdist,
         "--workpath", ROOT / "build" / "pyinstaller", ROOT / "packaging" / "SJTUCourseWatch.spec"], cwd=ROOT, env=build_env)
    app = appdist / "SJTU选课助手.app"
    run(["/usr/bin/codesign", "--verify", "--deep", "--strict", app])
    release = ROOT / "build" / "release-folder" / f"SJTU-Course-Watch-{VERSION}-macOS-arm64"
    if release.exists():
        shutil.rmtree(release)
    release.mkdir(parents=True)
    run(["/usr/bin/ditto", app, release / app.name])
    shutil.copyfile(ROOT / "packaging" / "INSTALL.zh-CN.txt", release / "开始使用.txt")
    shutil.copyfile(stage / "build-info.json", release / "build-info.json")
    (release / "Applications").symlink_to("/Applications", target_is_directory=True)
    args.output.mkdir(parents=True, exist_ok=True)
    archive = args.output.resolve() / f"{release.name}.zip"
    if archive.exists():
        archive.unlink()
    run(["/usr/bin/ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", release, archive])
    checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
    archive.with_suffix(".zip.sha256").write_text(f"{checksum}  {archive.name}\n", encoding="ascii")
    if not args.skip_smoke:
        run([sys.executable, ROOT / "scripts" / "smoke_macos_package.py", archive])
    print(f"Deployment package: {archive}")
    print(f"SHA-256: {checksum}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
