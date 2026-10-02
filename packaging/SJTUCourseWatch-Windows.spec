from pathlib import Path

root = Path(SPECPATH).parent
stage = root / 'build' / 'windows-resources'
a = Analysis([str(root / 'scripts/run_app.py')], pathex=[str(root / "src")], binaries=[],
    datas=[(str(root / 'src/sjtu_course_watch/resources'), 'sjtu_course_watch/resources'),
           (str(root / 'build/translation-models/models'), 'sjtu_course_watch/resources/models'),
           (str(stage / 'licenses'), 'licenses'), (str(stage / 'build-info.json'), '.')],
    hiddenimports=['sjtu_course_watch.server', 'sjtu_course_watch.product', 'sjtu_course_watch.platform_paths', 'sjtu_course_watch.platform_services'],
    excludes=['tkinter', 'unittest', 'pydoc', 'test'], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='SJTU选课助手',
    debug=False, strip=False, upx=False, console=False, uac_admin=False, icon=str(stage/'app.ico'))
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='SJTU选课助手')
