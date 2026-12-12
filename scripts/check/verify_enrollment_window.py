"""Offline integration test for the native reader using a synthetic page."""
from pathlib import Path
import sys
import threading
import tempfile
import time

output = Path("build/enrollment-check")
output.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(Path.cwd()/'src'))
from sjtu_course_watch.desktop import QApplication, DesktopController, DesktopWindow, QUrl, SELECTION_URL
from sjtu_course_watch.server import NativeAlarm, WatchServer
from PySide6.QtWebEngineCore import QWebEngineUrlRequestInterceptor

class Offline(QWebEngineUrlRequestInterceptor):
    def interceptRequest(self, info):
        if info.requestUrl().scheme() in ('http','https'):
            info.block(True)

app = QApplication([])
def wait(condition, seconds=8):
    end = time.monotonic()+seconds
    while time.monotonic()<end:
        app.processEvents()
        if condition():
            return
        time.sleep(.01)
    raise RuntimeError(str(controller.session))

def settle():
    end = time.monotonic()+1.3
    wait(lambda: time.monotonic()>end)

with tempfile.TemporaryDirectory() as tmp:
    controller = DesktopController(runtime=Path(tmp), notifier=NativeAlarm(no_audio=True))
    server = WatchServer(controller,port=0)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    window = DesktopWindow(controller,server.server_address[1],Path(tmp))
    offline = Offline()
    window.school_profile.setUrlRequestInterceptor(offline)
    window.show()
    try:
        settle()
        window.grab().save(str(output/'welcome.png'))
        def login_page():
            controller.check_session()
            controller.session_action = 'inspect'
            controller.tick()
            window.school.setHtml('<html><body>jAccount</body></html>',
                                  QUrl('https://jaccount.sjtu.edu.cn/login'))
            wait(lambda: controller.session['status'] == 'awaiting_login')
            assert not controller.pending and not window.ready_timer.isActive()
            assert not controller.last_error and not controller.running
            controller.tick()
            assert not controller.pending

        login_page()
        controller.stop()
        assert not window.follow_login
        window.school.setHtml('<html><body>当前不属于选课阶段</body></html>', QUrl(SELECTION_URL))
        settle()
        assert controller.session['status'] == 'unknown' and controller.activity == 'idle'
        login_page()
        window.school.setHtml('<html><head><title>自主选课</title></head><body>缴费 查询 重置条件 对不起，当前不属于选课阶段，如有需要，请与管理员联系！</body></html>', QUrl(SELECTION_URL))
        settle()
        wait(lambda: controller.activity == 'session')
        controller.tick()
        wait(lambda: controller.activity=='idle')
        print(controller.session,flush=True)
        assert controller.session['status']=='outside_period'
        assert window.tabs.currentWidget()==window.dashboard
        # Navigation and the dashboard HTTP refresh finish independently.
        # Verify the rendered state, not just the controller's status.
        def rendered():
            values = []
            window.dashboard.page().runJavaScript(
                "document.getElementById('schoolAction')?.textContent", values.append)
            wait(lambda: bool(values), 2)
            return values[0] == '重新检查'
        wait(rendered, 5)
        for page in ['monitor','connection','records']:
            window.dashboard.page().runJavaScript("location.hash='#"+page+"'")
            settle()
            result = []
            window.dashboard.page().runJavaScript(
                "JSON.stringify([document.getElementById('page-'+location.hash.slice(1)).hidden,"
                "document.getElementById('start').disabled,document.getElementById('syncCatalog').disabled,"
                "document.getElementById('schoolAction').textContent,"
                "document.getElementById('sampleState').textContent])", result.append)
            wait(lambda: bool(result))
            assert result[0] == '[false,true,true,"重新检查","已暂停学校查询，开放后请重新检查。"]', result
            assert window.grab().save(str(output/(page+'.png')))
        print('PASS')
    finally:
        window.close()
        window.dispose_pages()
        controller.close()
        server.shutdown()
        server.server_close()
