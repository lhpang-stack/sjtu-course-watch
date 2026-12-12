"""Offline native duplicate launch check, against source or an extracted executable."""
from pathlib import Path
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[2]


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def check_collision():
    """An unrelated listener must receive no probes or writes to personal settings."""
    from unittest.mock import patch
    sys.path.insert(0, str(ROOT / "src"))
    from sjtu_course_watch.launcher import main

    with tempfile.TemporaryDirectory() as temp, socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        other.setblocking(False)
        port = str(other.getsockname()[1])
        runtime = Path(temp)
        with patch("sjtu_course_watch.launcher.display_error") as error:
            assert main(["--runtime", temp, "--no-audio", "--port", port]) == 1
            assert port in error.call_args.args[0]
        assert not (runtime / "pairing.json").exists()
        assert not (runtime / "alarm-settings.json").exists()
        try:
            client, _ = other.accept()
        except BlockingIOError:
            pass
        else:
            client.close()
            raise AssertionError("Desktop contacted the unrelated listener")
    print("PASS unrelated listener untouched, no settings written")


def run(binary=None):
    command = [str(Path(binary).resolve())] if binary else [sys.executable, str(ROOT / "scripts/run_app.py")]
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("PYTHON", "PYINSTALLER", "_PYI", "VIRTUAL_ENV", "SJTU_TRANSLATION"))}
    env.update(QT_QPA_PLATFORM="offscreen", QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu")
    if binary:
        env["PATH"] = (str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32")
                       if os.name == "nt" else "/usr/bin:/bin:/usr/sbin:/sbin")
    with tempfile.TemporaryDirectory(prefix="sjtu-launch-") as name:
        work = Path(name)
        runtime = work / "应用数据"
        port = free_port()
        base = "http://127.0.0.1:" + str(port)
        command += ["--runtime", str(runtime), "--no-audio", "--port", str(port)]
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def state():
            with opener.open(base + "/api/state", timeout=2) as response:
                return json.load(response)

        def quit_app(token):
            req = urllib.request.Request(base + "/api/quit", data=b"{}",
                headers={"Origin": base, "Content-Type": "application/json", "X-Watch-Token": token})
            with opener.open(req, timeout=3) as response:
                assert response.status == 200

        def check_launch(duplicate):
            child = subprocess.Popen(command, cwd=work, env=env, stdin=subprocess.DEVNULL)
            try:
                deadline = time.monotonic()+60
                while child.poll() is None and time.monotonic() < deadline:
                    try:
                        initial = state()
                        if initial.get("desktop") and initial["connected"]:
                            break
                    except OSError:
                        pass
                    time.sleep(.1)
                else:
                    raise RuntimeError("Native window did not start")
                assert not initial["running"] and initial["session"]["status"] == "unknown"
                if not duplicate:
                    assert initial["recoveredFiles"] == ["config"]
                    assert initial["config"]["intervalSeconds"] == 5
                    original, = runtime.glob("config.json.*.invalid")
                    assert original.read_bytes() == b'{"intervalSeconds":'
                if duplicate:
                    files = [runtime / filename for filename in ("pairing.json", "alarm-settings.json")]
                    stamps = [path.stat().st_mtime_ns for path in files]
                    for next_port in (port, free_port()):
                        result = subprocess.run(command[:-1]+[str(next_port)], cwd=work, env=env,
                                                stdin=subprocess.DEVNULL, timeout=45)
                        assert result.returncode == 0 and child.poll() is None
                        current = state()
                        assert current["catalogVersion"] == initial["catalogVersion"]
                        assert current["token"] == initial["token"] and not current["running"]
                        assert stamps == [path.stat().st_mtime_ns for path in files]
                    print("PASS duplicate launches: same and different ports, original process and settings intact")
                quit_app(initial["token"])
                assert child.wait(timeout=15) == 0
            finally:
                if child.poll() is None:
                    child.terminate()
                    child.wait(timeout=10)

        check_launch(True)
        (runtime / "config.json").write_bytes(b'{"intervalSeconds":')
        check_launch(False)
        print("PASS native shutdown, lock release, truncated file recovery and restart")


if __name__ == "__main__":
    if len(sys.argv) == 1:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        check_collision()
    run(sys.argv[1] if len(sys.argv)>1 else None)
