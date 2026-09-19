from pathlib import Path

root = Path(SPECPATH).parent
stage = root / 'build' / 'windows-resources'
bridge = [(str(p), 'extension') for p in (root / 'extension').iterdir()
          if p.is_file() and not p.name.startswith('test-')
          and (p.name == 'manifest.json' or p.suffix in {'.js', '.html', '.css', '.png', '.svg'})]
a = Analysis([str(root / 'launcher.py')], pathex=[str(root)], binaries=[],
    datas=[(str(root / 'static'), 'static'), (str(root / 'assets' / 'alarm.wav'), 'assets'),
           (str(stage / 'licenses'), 'licenses'), (str(stage / 'build-info.json'), '.')] + bridge,
    hiddenimports=['server', 'product', 'platform_paths', 'platform_services'],
    excludes=['tkinter', 'unittest', 'pydoc', 'test'], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='SJTU选课助手',
    debug=False, strip=False, upx=False, console=False, uac_admin=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='SJTU选课助手')
