# The app carries Python, its native WebEngine and local translation models.
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files
import os
import runpy

root = Path(SPECPATH).parents[1]
VERSION = runpy.run_path(str(root / "src/sjtu_course_watch/version.py"))["VERSION"]
stage = root / "build" / "release-resources"
a = Analysis([str(root / "scripts/run_app.py")], pathex=[str(root / "src")],
             binaries=[], datas=[(str(root / "src/sjtu_course_watch/resources"), "sjtu_course_watch/resources"),
             (str(root / "build/translation-models/models/zh_en"), "sjtu_course_watch/resources/models/zh_en"),
           (str(root / "build/translation-models/models/manifest.json"), "sjtu_course_watch/resources/models"),
             (str(stage / "licenses"), "licenses"),
             (str(stage / "build-info.json"), ".")] + collect_data_files("opencc"),
             hiddenimports=["sjtu_course_watch.server", "sjtu_course_watch.product", "sjtu_course_watch.platform_paths", "sjtu_course_watch.platform_services"],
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
             version=VERSION, info_plist={
                 "CFBundleDisplayName": "SJTU选课助手",
                 "CFBundleName": "SJTU选课助手",
                 "CFBundleShortVersionString": VERSION,
                 "CFBundleVersion": VERSION,
                 "LSMinimumSystemVersion": "14.0",
                 "LSUIElement": False,
                 "NSHighResolutionCapable": True,
             })
