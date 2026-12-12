"""Exercise local dashboard resource failures with Qt and a loopback fixture."""
from pathlib import Path
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from sjtu_course_watch.desktop import QApplication, DesktopController, DesktopWindow
from sjtu_course_watch.server import Handler, NativeAlarm, WatchServer


class FaultHandler(Handler):
    def do_GET(self):
        if self.path == "/":
            self.server.pages += 1
        if self.path == self.server.failing:
            self.server.faults += 1
            self._reply(503, {"error": "offline fixture"})
            return
        super().do_GET()


def wait(predicate, seconds=8):
    end = time.monotonic() + seconds
    while not predicate():
        app.processEvents()
        time.sleep(.01)
        if time.monotonic() > end:
            raise AssertionError((server.failing, server.pages, server.faults, window.dashboard_retries))


app = QApplication([])
with tempfile.TemporaryDirectory() as tmp:
    controller = DesktopController(runtime=Path(tmp), notifier=NativeAlarm(no_audio=True))
    server = WatchServer(controller, port=0)
    server.RequestHandlerClass = FaultHandler
    server.pages = server.faults = 0
    server.failing = "/app.js"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    locale_file = Path(tmp) / "ui-locale.txt"
    locale_file.write_text("en", encoding="utf-8")
    window = DesktopWindow(controller, server.server_port, Path(tmp))
    try:
        window.show()
        for index, path in enumerate(("/app.js", "/", "/style.css", "/i18n.js", "/locales.js", "/opencc.js")):
            if index:
                server.failing = path
                window.reload_dashboard()
            wait(lambda: not window.recovery_bar.isHidden())
            assert server.faults == 3 and not window.dashboard_retry.isActive()
            assert server.pages == 3
            if not index:
                assert "Click to reopen" in window.retry_action.text()
                assert locale_file.read_text(encoding="utf-8") == "en"
            server.failing = None
            window.retry_action.trigger()
            wait(lambda: window.recovery_bar.isHidden() and server.pages == 4)
            result = []
            window.dashboard.page().runJavaScript(
                "typeof document.getElementById('start')?.onclick==='function' && !!globalThis.SJTUI18n", result.append)
            wait(lambda: bool(result))
            assert result == [True]
            assert window.school.url().isEmpty() and controller.activity == "idle"
            assert not controller.pending and not controller.running
            print("PASS", path, "two retries, manual recovery, school untouched", flush=True)
            server.pages = server.faults = 0
        server.failing = "/app.js"
        window.reload_dashboard()
        wait(lambda: window.dashboard_retry.isActive())
        server.failing = None
        wait(lambda: window.dashboard_ready and server.pages == 2)
        assert server.faults == 1 and window.recovery_bar.isHidden()
        print("PASS transient script failure resolves with a single automatic retry")
    finally:
        window.close()
        window.dispose_pages()
        controller.close()
        server.shutdown()
        server.server_close()
