"""Build a Windows x64 portable ZIP and test the extracted executable."""
from pathlib import Path
import hashlib
import importlib.metadata
import json
import os
import platform
import shutil
import subprocess
import sys
from prepare_translation_models import prepare as prepare_models
from make_app_icon import generate_windows

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from sjtu_course_watch.launcher import VERSION, PROTOCOL


def main():
    subprocess.run([sys.executable, str(ROOT / "scripts/sync_version.py"), "--check"], check=True)
    if sys.platform != 'win32' or platform.machine().upper() not in {'AMD64', 'X86_64'}:
        raise SystemExit('Build this package on Windows x64.')
    prepare_models()
    stage = ROOT / 'build' / 'windows-resources'
    licenses = stage / 'licenses'
    licenses.mkdir(parents=True, exist_ok=True)
    generate_windows(stage/'app.ico')
    python_license = Path(sys.base_prefix) / 'LICENSE.txt'
    if not python_license.is_file():
        raise SystemExit('Python LICENSE.txt is required.')
    shutil.copyfile(python_license, licenses / 'Python-LICENSE.txt')
    for notice in (ROOT / 'licenses').glob('*.txt'):
        shutil.copyfile(notice, licenses / notice.name)
    subprocess.run([sys.executable, str(ROOT/'scripts/collect_desktop_licenses.py'), str(licenses)], check=True)
    distribution = importlib.metadata.distribution('pyinstaller')
    copying = next(distribution.locate_file(p) for p in distribution.files if str(p).endswith('COPYING.txt'))
    shutil.copyfile(copying, licenses / 'PyInstaller-COPYING.txt')
    files = sorted(p for p in (ROOT / "src").rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    files.append(ROOT / "scripts/run_app.py")
    hashes = {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in sorted(files) if p.is_file() and not p.name.startswith(('test-', 'verify_'))}
    info = {'product': 'sjtu-course-watch', 'version': VERSION, 'protocol': PROTOCOL,
            'revision': f'v{VERSION}', 'platform': 'Windows x64', 'python': platform.python_version(),
            'builder': importlib.metadata.version('pyinstaller'), 'signed': False, 'sourceHashes': hashes}
    (stage/'build-info.json').write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding='utf-8')
    env = {**os.environ, 'PYINSTALLER_CONFIG_DIR': str(ROOT/'build/pyinstaller-windows-cache')}
    subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean',
                    '--distpath', str(ROOT/'dist/windows'), '--workpath', str(ROOT/'build/pyinstaller-windows'),
                    str(ROOT/'packaging/SJTUCourseWatch-Windows.spec')], check=True, cwd=ROOT, env=env)
    bundle = ROOT/'dist/windows/SJTU选课助手'
    shutil.copyfile(ROOT/'packaging/INSTALL-Windows.zh-CN.txt', bundle/'开始使用.txt')
    releases = ROOT/'dist/releases'
    releases.mkdir(parents=True, exist_ok=True)
    name = f'SJTU-Course-Watch-{VERSION}-Windows-x64'
    archive = Path(shutil.make_archive(str(releases/name), 'zip', root_dir=bundle.parent, base_dir=bundle.name))
    checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
    archive.with_suffix('.zip.sha256').write_text(f'{checksum}  {archive.name}\n', encoding='ascii')
    subprocess.run([sys.executable, '-X', 'utf8', str(ROOT/'scripts/smoke_windows_package.py'), str(archive)], check=True)
    print(f'Validated package: {archive}')


if __name__ == '__main__':
    main()
