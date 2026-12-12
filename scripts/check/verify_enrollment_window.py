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
        window.follow_login = True
        window.tabs.setCurrentWidget(window.school)
        controller.session.update(status='expired')
        window.school.setHtml('<html><head><title>自主选课</title></head><body>缴费 查询 重置条件 对不起，当前不属于选课阶段，如有需要，请与管理员联系！</body></html>', QUrl(SELECTION_URL))
        settle()
        wait(lambda: controller.activity == 'session')
        controller.tick()
        wait(lambda: controller.activity=='idle')
        print(controller.session,flush=True)
        assert controller.session['status']=='outside_period'
        assert window.tabs.currentWidget()==window.dashboard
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
