# The app carries Python, app resources and the small Chrome bridge.
from pathlib import Path
import os

root = Path(SPECPATH).parent
stage = root / "build" / "release-resources"
bridge = [(str(p), "extension") for p in (root / "extension").iterdir()
          if p.is_file() and not p.name.startswith("test-")
          and (p.name == "manifest.json" or p.suffix in {".js", ".html", ".css", ".png", ".svg"})]
a = Analysis([str(root / "launcher.py")], pathex=[str(root)],
             binaries=[], datas=[(str(root / "static"), "static"),
             (str(root / "assets" / "alarm.wav"), "assets"),
             (str(stage / "licenses"), "licenses"),
             (str(stage / "build-info.json"), ".")] + bridge,
             hiddenimports=["server", "product", "platform_paths", "platform_services"],
             hookspath=[], hooksconfig={}, runtime_hooks=[],
             excludes=["tkinter", "unittest", "pydoc", "test"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="SJTUCourseWatch",
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
          console=False, disable_windowed_traceback=False, target_arch="arm64",
          codesign_identity=os.environ.get("SJTU_CODESIGN_IDENTITY"), entitlements_file=None)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="SJTUCourseWatch")
app = BUNDLE(coll, name="SJTU选课助手.app", icon=str(stage / "app.icns"),
             bundle_identifier="io.github.lhpang-stack.sjtu-course-watch",
             version="2.14.0", info_plist={
                 "CFBundleDisplayName": "SJTU选课助手",
                 "CFBundleName": "SJTU选课助手",
                 "CFBundleShortVersionString": "2.14.0",
                 "CFBundleVersion": "2.14.0",
                 "LSMinimumSystemVersion": "11.0",
                 "LSUIElement": True,
                 "NSHighResolutionCapable": True,
             })
