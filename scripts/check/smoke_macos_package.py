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

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from sjtu_course_watch.version import VERSION, PROTOCOL
from check_packaged_desktop import check_desktop
from verify_local_service import verify_alarm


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
                for asset in ("/i18n.js", "/locales.js", "/opencc.js"):
                    require(len(request(base, asset)) > 1000, f"Localization resource missing: {asset}")
                html = request(base, "/").decode("utf-8")
                require('value="zh-CN"' in html and 'value="en"' in html and 'value="fr"' not in html and 'value="zh-TW"' in html and 'value="ja"' not in html and 'value="de"' not in html, "Three-language selector mismatch")
                require('id="courseDialog"' in html and 'id="languageSetting"' in html, "New UI controls missing")
                require('class="monitorQueue"' in html and 'id="processIcon"' in html and 'id="page-console"' in html and 'id="phaseDates"' in html, "Queue and status UI missing")
                require('id="monitorElapsed"' in html and 'id="pairingGuide"' in html, "Timer or pairing guide missing")
                require(state.get("monitorTimer") == {"active": False, "elapsedSeconds": 0}, "Fresh timer must be idle")
                require('id="headerMonitorActions"' in html and all(f'id="{name}"' in html for name in ('page-help','helpQuery','stepHelp','preferences','appearance','addVisible','pageSize','weekday','building','filter')) and html.count('type="search"') == 1, "Settings or course controls missing")
                require('class="card monitorControls"' not in html and 'id="systemVersion"' not in html and 'id="componentVersions"' not in html, "Removed UI returned")
                require('<details class="technical"' not in html, "Diagnostics must remain expanded")
                require(verify_alarm(request(base, "/assets/alarm.wav")), "Alarm resource missing, silent or incomplete")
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
                # Seed synthetic saved targets to exercise restoration in the bundled binary.
                context_key = "1" * 64
                (runtime / "catalog.json").write_text(json.dumps({
                    "status": "complete", "context": {"key": context_key, "term": "synthetic", "round": "test", "accountLabel": "test"},
                    "updatedAt": 1000, "categories": [{"id": "test-category", "label": "测试类别", "complete": True}],
                    "courses": [{"id": "test-class", "code": "TEST100", "name": "测试课程", "className": "synthetic-class",
                                 "categoryIds": ["test-category"], "detailsComplete": True, "teachers": "测试教师", "schedule": "测试时间"}]
                }), encoding="utf-8")
                (runtime / "targets.json").write_text(json.dumps({"contextKey": context_key,
                    "targets": {"categoryIds": [], "classIds": ["test-class"]}}), encoding="utf-8")
                # Exercise the actual detached launcher after extraction, also without Python on PATH.
                started = subprocess.run(common + ["--headless"], cwd=work, env=env,
                                         stdout=log, stderr=log, timeout=90)
                require(started.returncode == 0, "Detached packaged launcher failed")
                state = wait_state(base)
                require(state.get("token") == token, "Reopening the app lost pairing data")
                require(not state.get("running"), "Reopening the app unexpectedly resumed monitoring")
                require(state.get("targets", {}).get("classIds") == ["test-class"], "Reopening lost saved queue")
                require(state.get("targets", {}).get("resolvedCount") == 1, "Saved queue did not resolve")
                for endpoint in ("/api/stop", "/api/ack"):
                    request(base, endpoint, {}, token)
                    restored = json.loads(request(base, "/api/state"))
                    require(restored.get("targets", {}).get("classIds") == ["test-class"], endpoint + " cleared queue")
                    require(not restored.get("running"), endpoint + " started monitoring")
                request(base, "/api/quit", {}, token)
                state = None
                wait_closed(base)
            print("Package smoke passed: extract → bundled runtime → idle dashboard/resources → stable bridge export → duplicate launch → quit → detached restart → pairing and queue retained → stop/ack retain queue → quit.")
            check_desktop(binary, archive, work)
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
