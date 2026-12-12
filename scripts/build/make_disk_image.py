"""Build a drag-to-install image and exercise a copy outside the mounted volume."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/check"))
from check_packaged_desktop import check_desktop


def run(*args):
    subprocess.run(args, check=True)


def verify_layout(root, info, guide):
    apps = list(root.glob("*.app"))
    if len(apps) != 1 or apps[0].name != "SJTU选课助手.app" or apps[0].is_symlink():
        raise ValueError("Expected one self-contained SJTU application")
    link = root / "Applications"
    if not link.is_symlink() or os.readlink(link) != "/Applications":
        raise ValueError("Missing Applications shortcut")
    if (root / "开始使用.txt").read_bytes() != guide:
        raise ValueError("Installation guide mismatch")
    if (apps[0] / "Contents/Resources/build-info.json").read_bytes() != info:
        raise ValueError("Application provenance mismatch")
    return apps[0]


def build_image(app, output):
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    name = "SJTU选课助手-macOS-arm64.dmg"
    guide = ROOT / "packaging/macos/INSTALL.zh-CN.txt"
    info = (app / "Contents/Resources/build-info.json").read_bytes()
    with tempfile.TemporaryDirectory(dir=output, prefix="image-") as temp:
        work = Path(temp)
        stage = work / "stage"
        stage.mkdir()
        run("/usr/bin/ditto", app, stage / app.name)
        (stage / "Applications").symlink_to("/Applications", target_is_directory=True)
        (stage / "开始使用.txt").write_bytes(guide.read_bytes())
        image = work / name
        run("/usr/bin/hdiutil", "create", "-volname", "SJTU选课助手", "-srcfolder",
            stage, "-fs", "HFS+", "-format", "UDZO", image)
        run("/usr/bin/hdiutil", "verify", image)
        mount = work / "mounted"
        installed = work / "模拟安装 Applications" / app.name
        installed.parent.mkdir()
        run("/usr/bin/hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint", mount, image)
        try:
            source = verify_layout(mount, info, guide.read_bytes())
            run("/usr/bin/ditto", source, installed)
        finally:
            run("/usr/bin/hdiutil", "detach", mount)
        run("/usr/bin/codesign", "--verify", "--deep", "--strict", installed)
        report = check_desktop(installed / "Contents/MacOS/SJTUCourseWatch", image, work)
        if (installed / "Contents/Resources/build-info.json").read_bytes() != info:
            raise ValueError("Installed app does not match the source bundle")
        with image.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        report["sha256"] = digest
        report["sourceCommit"] = json.loads(info)["sourceCommit"]
        report["installation"] = "Read-only mount, Applications shortcut, copy to temporary folder, eject, strict signature check, isolated launch"
        result = image.with_suffix(".desktop.json")
        result.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        checksum = image.with_suffix(".dmg.sha256")
        checksum.write_text(f"{digest}  {name}\n", encoding="utf-8")
        for path in (image, result, checksum):
            path.replace(output / path.name)
    print("Verified installer:", output / name)
