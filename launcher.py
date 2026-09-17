"""Launch a detached local watcher and open its dashboard."""
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

URL = 'http://127.0.0.1:17321'

def is_watcher():
    try:
        with urllib.request.urlopen(URL + '/api/state', timeout=1) as response:
            data = json.load(response)
        return 'detector' in data and 'config' in data and 'connected' in data
    except (OSError, ValueError):
        return False

def open_dashboard():
    for _ in range(40):
        if is_watcher():
            subprocess.run(['/usr/bin/open', '-a', 'Google Chrome', URL], check=False)
            return True
        time.sleep(.25)
    return False

def start_background():
    if is_watcher():
        return
    root = Path(__file__).resolve().parent
    runtime = root / 'runtime'
    runtime.mkdir(exist_ok=True, mode=0o700)
    log_fd = os.open(runtime / 'server.log', os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(log_fd, 'ab') as log:
        process = subprocess.Popen([sys.executable, str(root / 'server.py')], cwd=root,
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                   start_new_session=True)
    (runtime / 'server.pid').write_text(str(process.pid))

if __name__ == '__main__':
    start_background()
    if open_dashboard():
        print('观察台已在本机后台运行，可以关闭此终端窗口。在观察台点击“关闭本机程序”可退出。')
    else:
        print('本机程序未能启动。请查看工具文件夹 runtime/server.log。', file=sys.stderr)
        raise SystemExit(1)
