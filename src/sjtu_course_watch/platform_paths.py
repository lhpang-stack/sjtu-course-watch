"""Platform locations shared by source and bundled editions."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

APP_NAME = "SJTU Course Watch"


def resource_directory():
    return Path(__file__).resolve().parent / "resources"


def data_directory():
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP_NAME
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / APP_NAME
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "sjtu-course-watch"


def runtime_path():
    return data_directory() / "runtime"


def extension_path(runtime=None):
    return Path(runtime or runtime_path()).resolve().parent / "browser-extension"


def export_extension(runtime=None, resources=None):
    """Keep a stable unpacked bridge directory across application upgrades.

    Export only browser runtime resources, never personal data or test fixtures.
    Hash comparison makes an unchanged launch a no-op. Chrome must reload the
    extension after an upgrade; it retains the same directory and extension ID.
    """
    source = Path(resources or resource_directory()) / "extension"
    target = extension_path(runtime)
    if target.is_symlink():
        raise RuntimeError("浏览器连接组件目录不可为符号链接。")
    files = sorted(p for p in source.rglob("*") if p.is_file()
                   and not p.name.startswith("test-")
                   and (p.name == "manifest.json" or p.suffix in {".js", ".html", ".css", ".png", ".svg"}))
    if not (source / "manifest.json").is_file():
        raise RuntimeError("安装包缺少浏览器连接组件，请重新下载安装包。")
    hashes = {str(p.relative_to(source)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    marker = target / ".bundle-files.json"
    try:
        recorded = json.loads(marker.read_text())
        intact = recorded == hashes and all((target / name).is_file()
                   and hashlib.sha256((target / name).read_bytes()).hexdigest() == digest
                   for name, digest in hashes.items())
        if intact:
            return target
    except (OSError, ValueError):
        pass
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    staging = Path(tempfile.mkdtemp(prefix=".extension-stage-", dir=target.parent))
    backup = target.with_name(".browser-extension-previous")
    try:
        for p in files:
            dest = staging / p.relative_to(source)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, dest)
        (staging / marker.name).write_text(json.dumps(hashes, sort_keys=True), encoding="utf-8")
        if backup.exists():
            shutil.rmtree(backup)
        if target.exists():
            target.rename(backup)
        staging.rename(target)
        if backup.exists():
            shutil.rmtree(backup)
        return target
    except Exception:
        if backup.exists() and not target.exists():
            backup.rename(target)
        raise
    finally:
        if staging.exists():
            shutil.rmtree(staging)
