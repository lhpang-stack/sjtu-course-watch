"""Run the packaged native engine without checkout models or school traffic."""
import json
import os
from pathlib import Path
import subprocess


def check_desktop(binary, archive, directory):
    output = Path(directory) / 'desktop-check.json'
    log_path = Path(directory) / 'desktop-check.log'
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(('PYTHON', 'PYINSTALLER', '_PYI', 'SJTU_TRANSLATION'))
           and key != 'VIRTUAL_ENV'}
    env['QT_QPA_PLATFORM'] = 'offscreen'
    env['QTWEBENGINE_CHROMIUM_FLAGS'] = '--disable-gpu'
    env['PATH'] = (str(Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32')
                   if os.name == 'nt' else '/usr/bin:/bin:/usr/sbin:/sbin')
    with log_path.open('wb') as log:
        result = subprocess.run([str(binary), '--desktop-check', str(output)],
                                cwd=directory, env=env, stdout=log, stderr=log, timeout=90)
    if not output.exists():
        raise RuntimeError('Native package check produced no report:\n' + log_path.read_text(errors='replace')[-6000:])
    report = json.loads(output.read_text(encoding='utf-8'))
    if result.returncode or not report.get('passed'):
        raise RuntimeError('Native package check failed:\n' + json.dumps(report) + '\n' +
                           log_path.read_text(errors='replace')[-6000:])
    from verify_desktop_launch import run as verify_launch
    check = {'name': 'native duplicate activation, settings preservation, damaged configuration recovery and restart', 'passed': False}
    report['checks'].append(check)
    try:
        verify_launch(binary)
        check['passed'] = True
    finally:
        report['passed'] = all(item['passed'] for item in report['checks'])
        Path(archive).with_suffix('.desktop.json').write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return report
