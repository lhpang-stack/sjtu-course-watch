#!/usr/bin/env python3
"""Exercise the extracted distributable, not the source checkout or old service."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import tempfile
import time
import urllib.request

VERSION = "2.0.1"
PROTOCOL = "catalog_monitor_v2"


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def request(base, path, data=None, token=None):
    headers = {"Origin": base}
    payload = None
    if data is not None:
        payload = json.dumps(data).encode()
        headers.update({"Content-Type": "application/json", "X-Watch-Token": token})
    req = urllib.request.Request(base + path, data=payload, headers=headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=3) as response:
        return response.read()


def wait_state(base, process=None):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if process is not None and process.poll() is not None:
            raise AssertionError("Extracted app exited before opening its local service")
        try:
            return json.loads(request(base, "/api/state"))
        except (OSError, ValueError):
            time.sleep(.15)
    raise AssertionError("Extracted app did not become ready in 60 seconds")


def wait_closed(base):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            request(base, "/api/state")
        except OSError:
            return
        time.sleep(.1)
    raise AssertionError("Application did not stop after its quit operation")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    archive = args.archive.resolve()
    with tempfile.TemporaryDirectory(prefix="sjtu-package-smoke-") as temp:
        work = Path(temp)
        subprocess.run(["/usr/bin/ditto", "-x", "-k", str(archive), str(work / "extracted")], check=True)
        apps = list((work / "extracted").glob("*/*.app"))
        require(len(apps) == 1, "Package must contain exactly one application")
        app = apps[0]
        subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)], check=True)
        binary = app / "Contents" / "MacOS" / "SJTUCourseWatch"
        runtime = work / "personal-data" / "runtime"
        port = free_port()
        base = f"http://127.0.0.1:{port}"
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("PYTHON", "PYINSTALLER", "_PYI", "VIRTUAL_ENV"))}
        env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
        common = [str(binary), "--runtime", str(runtime), "--port", str(port), "--no-audio"]
        log_path = work / "smoke.log"
        process = None
        state = None
        try:
            with log_path.open("wb") as log:
                process = subprocess.Popen(common + ["--serve"], cwd=work, env=env,
                                           stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                           start_new_session=True)
                state = wait_state(base, process)
                health = json.loads(request(base, "/api/health"))
                require(health == {"product": "sjtu-course-watch", "version": VERSION, "protocol": PROTOCOL}, "Startup health identity mismatch")
                require(state.get("product") == "sjtu-course-watch", "Wrong application answered")
                require(state.get("version") == VERSION and state.get("protocol") == PROTOCOL, "Packaged version mismatch")
                require(not state.get("running") and not state.get("connected"), "Fresh install must stay idle")
                require(state.get("catalog", {}).get("status") == "empty", "Package contains no student catalog")
                require(not state.get("targets", {}).get("classIds"), "Package contains no saved targets")
                token = state.get("token")
                require(bool(token), "Fresh installation did not create its own local pairing token")
                require(b"<!doctype html>" in request(base, "/").lower(), "Dashboard was not bundled")
                require(len(request(base, "/app.js")) > 1000, "Dashboard script missing")
                require(request(base, "/assets/alarm.wav")[:4] == b"RIFF", "Alarm resource missing")
                extension = runtime.parent / "browser-extension"
                manifest = json.loads((extension / "manifest.json").read_text())
                require(manifest.get("version") == VERSION, "Browser component version mismatch")
                require(Path(state.get("extensionPath", "")).resolve() == extension.resolve(), "Dashboard advertises an unstable extension location")
                require(not list(extension.glob("test-*")), "Test fixtures leaked into extension export")
                require(not (app / "runtime").exists(), "Mutable state was written inside the app")
                # A second app launch reuses the service and must not start monitoring.
                duplicate = subprocess.run(common + ["--headless"], cwd=work, env=env,
                                           stdout=log, stderr=log, timeout=15)
                require(duplicate.returncode == 0, "Opening an already-running app failed")
                require(not json.loads(request(base, "/api/state")).get("running"), "Opening the app started observation")
                request(base, "/api/quit", {}, token)
                process.wait(timeout=10)
                require(process.returncode == 0, "App service failed to quit cleanly")
                state = None
                wait_closed(base)
                # Exercise the actual detached launcher after extraction, also without Python on PATH.
                started = subprocess.run(common + ["--headless"], cwd=work, env=env,
                                         stdout=log, stderr=log, timeout=90)
                require(started.returncode == 0, "Detached packaged launcher failed")
                state = wait_state(base)
                require(state.get("token") == token, "Reopening the app lost pairing data")
                require(not state.get("running"), "Reopening the app unexpectedly resumed monitoring")
                request(base, "/api/quit", {}, token)
                state = None
                wait_closed(base)
            print("Package smoke passed: extract → bundled runtime → idle dashboard/resources → stable bridge export → duplicate launch → quit → detached restart → pairing retained → quit.")
            return 0
        except Exception:
            if log_path.exists():
                print(log_path.read_text(errors="replace")[-5000:])
            if state:
                try:
                    request(base, "/api/quit", {}, state.get("token"))
                except OSError:
                    pass
            raise
        finally:
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


if __name__ == "__main__":
    raise SystemExit(main())
