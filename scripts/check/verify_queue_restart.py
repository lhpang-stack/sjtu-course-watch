"""Check draft selection, cancellation and restart with synthetic local data."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]


def run_stage(stage, runtime):
    from sjtu_course_watch.desktop import QApplication, DesktopController, DesktopWindow
    from sjtu_course_watch.server import WatchServer
    from test_product import CONTEXT, directory
    from test_server import SilentNotifier

    app = QApplication([])
    if stage == "resume":
        (runtime / "config.json").write_bytes(b'{"intervalSeconds":')
        (runtime / "alarm-settings.json").write_bytes(b'{"volumePercent":120}')
    controller = DesktopController(runtime=runtime, notifier=SilentNotifier())
    port_file = runtime / "test-port"
    if stage in ("select", "return"):
        controller.catalog.context = CONTEXT.copy()
        controller.catalog.merge(directory(), 1000)
        controller._persist_catalog()
    port = 0 if stage == "select" else int(port_file.read_text())
    server = WatchServer(controller, port=port)
    port_file.write_text(str(server.server_address[1]))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    window = DesktopWindow(controller, server.server_address[1], runtime)
    window.dashboard.page().setAudioMuted(True)

    def evaluate(script):
        result = []
        window.dashboard.page().runJavaScript(script, result.append)
        deadline = time.monotonic() + 5
        while not result and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.01)
        if not result:
            raise TimeoutError("No response from dashboard")
        return result[0]

    def expect(script):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            app.processEvents()
            if evaluate(script) is True:
                return
            time.sleep(.05)
        raise AssertionError(f"{stage}: {script}")

    try:
        window.show()
        expect("!!globalThis.sjtuDashboardReady")
        evaluate("location.hash='catalog'")
        expect("document.querySelectorAll('#courses .courseMain').length === 2")
        if stage == "resume":
            expect("!document.getElementById('recoveryNotice').hidden && document.querySelectorAll('#recoveryItems li').length===2")
            assert controller.alarm_settings["volumePercent"] == 80
            assert len(list(runtime.glob("*.invalid"))) == 2
            evaluate("document.getElementById('dismissRecovery').click()")
            expect("document.getElementById('recoveryNotice').hidden")
        elif stage == "cleared":
            expect("document.getElementById('recoveryNotice').hidden")
            assert controller.recovered_files == []
        if stage == "select":
            evaluate("document.querySelectorAll('#courses .courseMain')[1].click()")
            evaluate("document.querySelectorAll('#courses .courseMain')[0].click()")
        order = "Array.from(document.querySelectorAll('.queueCode'), el=>el.textContent).join(',')"
        if stage in ("cleared", "return"):
            expect(order + " === ''")
            expect("document.getElementById('draftOrigin').hidden")
        else:
            expect(order + " === 'TEST2,TEST1'")
            expect("!document.getElementById('draftOrigin').hidden")
            if stage == "select":
                expect("document.getElementById('catalogUpdatedTime').textContent.includes('1970')")
            else:
                expect("document.getElementById('catalogUpdated').hidden")
        if stage == "select":
            # Simulate an interrupted refresh with no connection to the school.
            controller.catalog.begin_refresh()
            controller.catalog.status = "partial"
            controller._persist_catalog()
        elif stage == "resume":
            assert controller.catalog.status == "partial"
            controller.catalog.begin_refresh()
            controller.catalog.merge(directory(), 2000)
            controller._persist_catalog()
            evaluate("refresh(true)")
            expect("!document.getElementById('clearSelection').disabled")
            expect(order + " === 'TEST2,TEST1'")
            evaluate("document.getElementById('clearSelection').click()")
            expect(order + " === ''")
        if stage == "cleared":
            evaluate("document.querySelectorAll('#courses .courseMain')[0].click()")
            expect(order + " === 'TEST1'")
            controller.catalog.context = {**CONTEXT, "key": "2" * 64}
            controller.catalog.begin_refresh()
            controller.catalog.status = "partial"
            controller._persist_catalog()
            evaluate("refresh(true)")
            expect("localStorage.getItem('sjtu-monitor-queue') === null")
        assert not controller.running and controller.session["status"] == "unknown"
        assert not controller.selected_ids and window.school.url().isEmpty()
        expect("document.getElementById('start').disabled")
        print("PASS", stage, flush=True)
    finally:
        window.close()
        window.dispose_pages()
        app.processEvents()
        controller.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        with tempfile.TemporaryDirectory(prefix="sjtu-restart-", ignore_cleanup_errors=True) as tmp:
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu")
            for stage in ("select", "resume", "cleared", "return"):
                subprocess.run([sys.executable, __file__, stage, tmp], check=True, env=env, timeout=60)
    else:
        run_stage(sys.argv[1], Path(sys.argv[2]))
