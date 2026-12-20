"""Offline validation of the actual embedded engine and bundled language models."""
from __future__ import annotations
import json
from pathlib import Path
import tempfile
import threading
import time

from .desktop import QApplication, QTimer, DesktopController, DesktopWindow
from .server import NativeAlarm, WatchServer
from .installation_check import LIGHT_SHELL_CHECK, _diagnosis


def run_check(output):
    report = {"product": "sjtu-course-watch", "schoolRequestsMade": False, "checks": []}
    def check(name, passed):
        report["checks"].append({"name": name, "passed": bool(passed)})
    app = QApplication.instance() or QApplication([])
    app.setApplicationName("SJTU Course Watch validation")
    window = controller = server = None
    thread = None
    model_thread = None
    try:
        with tempfile.TemporaryDirectory(prefix="sjtu-native-check-", ignore_cleanup_errors=True) as temporary:
            controller = DesktopController(runtime=Path(temporary), notifier=NativeAlarm(no_audio=True))
            server = WatchServer(controller, port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            window = DesktopWindow(controller, server.server_address[1], Path(temporary))
            ui_done = threading.Event()
            models_done = threading.Event()
            def models():
                try:
                    check("offline models bundled", controller.translator.available)
                    check("native traditional translation bundled", controller.translator.traditional('课程监测') == '課程監測')
                    check("only the English model is bundled", not (controller.translator.models / "en_fr").exists())
                    items = [{"text": "大学物理"}, {"text": "PHY1262大学物理"}]
                    values = controller.translator.translate(items, "en")
                    check("English inference works locally", bool(values[0].strip()) and
                          not any("\u3400" <= letter <= "\u9fff" for letter in values[0]))
                    check("English preserves course identifiers", values[1].startswith("PHY1262"))
                except Exception as error:
                    check("offline translation engine " + type(error).__name__, False)
                    # Only an isolated runtime is used here, so diagnostics contain
                    # dependency paths, never school identifiers or credentials.
                    report["translationError"] = str(error)[:2000]
                finally:
                    models_done.set()
            def loaded(ok):
                check("embedded dashboard loads without external browser", ok)
                if not ok:
                    ui_done.set()
                    return
                def inspected(value):
                    # Qt WebEngine reliably transfers primitive values; serialize
                    # compound results explicitly across the JavaScript boundary.
                    if isinstance(value, str):
                        try:
                            value = json.loads(value)
                        except ValueError:
                            value = None
                    check("dashboard renders monitoring view", isinstance(value, list) and value[0] == "监测中心")
                    check("dashboard cannot access school native channel", isinstance(value, list) and value[1] == "undefined")
                    def shell_checked():
                        check("native tabs follow English interface", window.tabs.tabText(1) == "Course enrollment" and window.tab_pills[window.school].text() == "Course enrollment")
                        check(LIGHT_SHELL_CHECK, window.chrome_state == ["en", False])
                        ui_done.set()
                    window.dashboard.page().runJavaScript(
                        "SJTUI18n.change('en')")
                    QTimer.singleShot(1500, shell_checked)
                window.dashboard.page().runJavaScript("JSON.stringify([document.getElementById('pageTitle')?.textContent,typeof qt])", inspected)
            window.dashboard.loadFinished.connect(loaded)
            check("native transport connected", controller.peer is window.peer)
            school_dir = (Path(temporary) / "webview/school").resolve()
            check(
                "school session uses isolated private storage",
                not window.school_profile.isOffTheRecord()
                and window.school_profile.storageName() == "school-session"
                and Path(window.school_profile.persistentStoragePath()).resolve() == school_dir,
            )
            check("isolated reader installed", window.school.page().scripts().count() == 1)
            check("school page untouched during check", window.school.url().isEmpty())
            model_thread = threading.Thread(target=models, daemon=True)
            model_thread.start()
            deadline = time.monotonic() + 45
            timer = QTimer(window)
            timer.setInterval(100)
            def finished():
                if ui_done.is_set() and models_done.is_set():
                    app.quit()
                elif time.monotonic() >= deadline:
                    check("desktop check completed within deadline", False)
                    app.quit()
            timer.timeout.connect(finished)
            timer.start()
            window.show()
            app.exec()
            window.close()
            window.dispose_pages()
            app.processEvents()
            controller.close()
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)
            model_thread.join(timeout=3)
            controller = server = window = None
    except Exception as error:
        check("desktop startup " + type(error).__name__, False)
    finally:
        if window:
            window.close()
            window.dispose_pages()
        if controller:
            controller.close()
        if server:
            server.shutdown()
            server.server_close()
        if thread:
            thread.join(timeout=3)
        report["passed"] = bool(report["checks"]) and all(item["passed"] for item in report["checks"])
        # A partial report must also fail packaging, even when every reported
        # result is positive. Use the installed self-check's required set.
        if report["passed"] and _diagnosis(report, 0):
            report["passed"] = False
            check("incomplete desktop self-check report", False)
        Path(output).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if report["passed"] else 1
