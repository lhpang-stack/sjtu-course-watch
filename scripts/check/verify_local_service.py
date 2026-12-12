"""Check the real launcher locally and preserve sanitized startup diagnostics."""
import io
import wave
import json
import os
import shutil
from contextlib import contextmanager
import platform
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from sjtu_course_watch.launcher import VERSION



@contextmanager
def test_directory(report):
    root = Path(tempfile.mkdtemp(prefix='SJTU 中文 路径 check-'))
    try:
        yield root
    finally:
        deadline = time.monotonic() + 3
        while True:
            try:
                shutil.rmtree(root)
                report['temporaryCleanup'] = 'complete'
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    report['temporaryCleanup'] = 'pending'
                    report['cleanupWarning'] = ('Temporary test files remain locked; report preserved. '
                        + type(exc).__name__ + ' winerror=' + str(getattr(exc, 'winerror', None)))
                    report['passed'] = False
                    report.setdefault('error', 'Test process did not release temporary files; see cleanupWarning.')
                    break
                time.sleep(.1)


class WindowsExitWait:
    """Hold the actual process handle before quit, so PID reuse cannot fool wait."""
    def __init__(self, runtime):
        self.handle = None
        if sys.platform != 'win32':
            return
        import ctypes
        from ctypes import wintypes
        self.api = ctypes.WinDLL('kernel32', use_last_error=True)
        self.api.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self.api.OpenProcess.restype = wintypes.HANDLE
        self.api.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self.api.WaitForSingleObject.restype = wintypes.DWORD
        self.api.CloseHandle.argtypes = [wintypes.HANDLE]
        self.api.CloseHandle.restype = wintypes.BOOL
        pid = int((runtime/'server.pid').read_text(encoding='ascii'))
        self.handle = self.api.OpenProcess(0x00100000, False, pid)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())

    def wait(self):
        if self.handle and self.api.WaitForSingleObject(self.handle, 15000) != 0:
            raise RuntimeError('Background process did not fully exit within 15 seconds.')

    def close(self):
        if self.handle:
            self.api.CloseHandle(self.handle)
            self.handle = None


def verify_alarm(data):
    """Decode the entire bundled sample without opening an output device."""
    with wave.open(io.BytesIO(data), "rb") as sound:
        frames = sound.getnframes()
        payload = sound.readframes(frames)
        return (sound.getcomptype() == "NONE" and sound.getsampwidth() == 2
                and sound.getframerate() > 0 and frames > 0
                and len(payload) == frames * sound.getnchannels() * 2 and any(payload))


def run_check(launcher=None, timeout=30):
    executable = Path(launcher or ROOT/'scripts/run_app.py').resolve()
    packaged = executable.suffix.lower() == '.exe'
    command = [str(executable)] if packaged else [sys.executable, '-X', 'utf8', str(executable)]
    environment = {k: v for k, v in os.environ.items()
                   if not k.startswith(('PYTHON', 'PYINSTALLER', '_PYI', 'VIRTUAL_ENV'))}
    if packaged:
        environment['PATH'] = str(Path(os.environ.get('SystemRoot', r'C:\Windows'))/'System32')
    checks = []
    report = {'mode': 'windows-extracted-package-smoke' if packaged else 'source-service-smoke', 'version': VERSION,
        'platform': platform.platform(), 'architecture': platform.machine(),
        'python': platform.python_version(), 'schoolRequests': 0, 'checks': checks,
        'passed': False, 'notTested': ['real school login', 'actual catalog query', 'sound', 'long-running monitoring']}
    process = None
    background_wait = None
    background_stopped = False
    with test_directory(report) as root:
        log_path = root/'service.log'
        try:
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
            base = f'http://127.0.0.1:{port}'
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            def request(path, payload=None, token=None):
                headers = {'Origin': base}
                data = None
                if payload is not None:
                    data = json.dumps(payload).encode()
                    headers.update({'Content-Type': 'application/json', 'X-Watch-Token': token})
                with opener.open(urllib.request.Request(base + path, data=data, headers=headers), timeout=3) as res:
                    return res.read()
            def check(name, value):
                if not value: raise AssertionError(name)
                checks.append({'check': name, 'passed': True})
            with log_path.open('wb') as log:
                process = subprocess.Popen([*command,
                    '--serve', '--no-audio', '--runtime', str(root/'runtime'), '--port', str(port)],
                    stdin=subprocess.DEVNULL, stdout=log, stderr=log, cwd=root, env=environment,
                    creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
                deadline = time.monotonic() + timeout
                while True:
                    try:
                        state = json.loads(request('/api/state')); break
                    except OSError:
                        if process.poll() is not None:
                            raise RuntimeError(f'Child service exited before startup (exit code {process.returncode}). See serviceLog.') from None
                        if time.monotonic() > deadline:
                            raise RuntimeError('Child service did not become ready before timeout. See serviceLog.') from None
                        time.sleep(.1)
                check('real launcher starts local service', state.get('version') == VERSION)
                check('fresh package has no login, catalog or monitoring', not state['connected'] and not state['running'] and state['catalog']['status'] == 'empty')
                check('dashboard and alarm resource included', b'<!doctype html>' in request('/').lower() and verify_alarm(request('/assets/alarm.wav')))
                for asset in ('/i18n.js', '/locales.js', '/opencc.js'):
                    check('bundled localization resource ' + asset, len(request(asset)) > 1000)
                manifest = json.loads((root/'browser-extension/manifest.json').read_text(encoding='utf-8'))
                check('matching Chrome extension exported', manifest['version'] == VERSION)
                from verify_extension_bridge import verify_fragmented_bridge
                check('450 KB fragmented bridge messages and interleaved heartbeat', verify_fragmented_bridge(base, state['token']))
                request('/api/quit', {}, state['token'])
                check('quit shuts down service', process.wait(timeout=10) == 0)
                # The bundle must restore synthetic queues without restoring login.
                context_key = '1' * 64
                (root/'runtime/catalog.json').write_text(json.dumps({
                    'status': 'complete', 'context': {'key': context_key, 'term': 'synthetic', 'round': 'test', 'accountLabel': 'test'},
                    'updatedAt': 1000, 'categories': [{'id': 'test-category', 'label': '测试类别', 'complete': True}],
                    'courses': [{'id': 'test-class', 'code': 'TEST100', 'name': '测试课程', 'className': 'synthetic-class',
                                 'categoryIds': ['test-category'], 'detailsComplete': True, 'teachers': '测试教师', 'schedule': '测试时间'}]
                }), encoding='utf-8')
                (root/'runtime/targets.json').write_text(json.dumps({'contextKey': context_key,
                    'targets': {'categoryIds': [], 'classIds': ['test-class']}}), encoding='utf-8')
                restarted = subprocess.run([*command,
                    '--headless', '--no-audio', '--runtime', str(root/'runtime'), '--port', str(port)],
                    stdin=subprocess.DEVNULL, stdout=log, stderr=log, cwd=root, env=environment, timeout=75,
                    creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
                check('normal launcher starts background service', restarted.returncode == 0)
                restarted_state = json.loads(request('/api/state'))
                check('background service healthy and idle', restarted_state.get('version') == VERSION and not restarted_state['running'])
                background_wait = WindowsExitWait(root/'runtime')
                pid = (root/'runtime/server.pid').read_text(encoding='ascii')
                duplicate = subprocess.run([*command, '--headless', '--no-audio', '--runtime', str(root/'runtime'), '--port', str(port)],
                    stdin=subprocess.DEVNULL, stdout=log, stderr=log, cwd=root, env=environment, timeout=75,
                    creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == 'win32' else 0)
                check('reopening reuses the existing process', duplicate.returncode == 0 and pid == (root/'runtime/server.pid').read_text(encoding='ascii'))
                check('restart preserves pairing without monitoring', restarted_state['token'] == state['token'] and not restarted_state['running'])
                check('restart restores queue without live login', restarted_state['targets']['classIds'] == ['test-class']
                      and restarted_state['targets']['resolvedCount'] == 1 and not restarted_state['connected'])
                for endpoint in ('/api/stop', '/api/ack'):
                    request(endpoint, {}, restarted_state['token'])
                    restored = json.loads(request('/api/state'))
                    check(endpoint + ' retains queue and stays idle', restored['targets']['classIds'] == ['test-class'] and not restored['running'])
                request('/api/quit', {}, restarted_state['token'])
                background_wait.wait()
                background_stopped = True
                shutdown_deadline = time.monotonic() + 10
                while True:
                    try: request('/api/health')
                    except OSError: break
                    if time.monotonic() > shutdown_deadline:
                        raise RuntimeError('Background service did not stop after quit.')
                    time.sleep(.1)
                check('background service stops after quit', True)
                report['passed'] = True
        except Exception as exc:
            report['error'] = f'{type(exc).__name__}: {exc}'
        finally:
            # Attempt graceful shutdown of this test's own isolated service on
            # failures too; never terminate unrelated user application processes.
            if (root/'runtime/server.pid').exists() and not background_stopped:
                try:
                    if background_wait is None:
                        background_wait = WindowsExitWait(root/'runtime')
                    test_token = json.loads((root/'runtime/pairing.json').read_text(encoding='utf-8'))['token']
                    request('/api/quit', {}, test_token)
                    background_wait.wait()
                except Exception as exc:
                    report['shutdownWarning'] = type(exc).__name__
            if background_wait is not None:
                background_wait.close()
            if process is not None:
                if process.poll() is None:
                    process.terminate()
                    try: process.wait(timeout=5)
                    except subprocess.TimeoutExpired: process.kill(); process.wait()
                report['childExitCode'] = process.returncode
            if not report['passed']:
                log = log_path.read_bytes().decode('utf-8', errors='replace') if log_path.exists() else '(No child log was created.)'
                background_log = root/'runtime/server.log'
                if background_log.exists():
                    log += '\nBackground service log:\n' + background_log.read_bytes().decode('utf-8', errors='replace')
                # This service uses a fresh empty directory and never connects to school.
                # Remove local user and temporary paths before asking for a report.
                for path, replacement in [(str(ROOT), '<package-source>'), (str(root), '<temporary-test-data>'), (str(Path.home()), '<user-home>')]:
                    log = log.replace(path, replacement)
                    report['error'] = report.get('error', '').replace(path, replacement)
                report['serviceLog'] = log[-16000:]
    return report


def main():
    report = run_check()
    output = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT/'build/verification-local.json'
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print('PASS' if report['passed'] else 'FAILED - actual child startup diagnostics follow:')
    if not report['passed']:
        print(report.get('error', ''))
        print(report.get('serviceLog', ''))
    if report.get('cleanupWarning'): print(report['cleanupWarning'])
    print(f'Report saved: {output.name}')
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
