"""Exercise the search UI using a private synthetic catalog, without school access."""
from pathlib import Path
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT/'src'), str(ROOT/'tests')]
from sjtu_course_watch.desktop import QApplication, DesktopController, DesktopWindow
from sjtu_course_watch.server import WatchServer
from test_product import CONTEXT, directory, row
from test_server import SilentNotifier

output = ROOT / 'build' / 'search-check'
output.mkdir(parents=True, exist_ok=True)
app = QApplication([])
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    controller = DesktopController(runtime=Path(tmp), notifier=SilentNotifier())
    controller.catalog.context = CONTEXT.copy()
    courses = []
    for index in range(1, 121):
        code = 'DEMO' + str(1000+index)
        item = row(index)
        item.update(code=code, className=code+'-01', campus='闵行', location='东中院',
                    name='合成课程 '+str(index), teachers='张老师' if index%2 else '林老师',
                    schedule='星期一第1-2节' if index%3 else '星期二第3-4节')
        courses.append(item)
    controller.catalog.merge(directory(courses), 1000)
    server = WatchServer(controller,port=0)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    window = DesktopWindow(controller,server.server_address[1],Path(tmp))
    window.dashboard.page().setAudioMuted(True)

    def pump(seconds):
        end = time.monotonic()+seconds
        while time.monotonic()<end:
            app.processEvents()
            time.sleep(.01)

    def js(source):
        values = []
        window.dashboard.page().runJavaScript(source, values.append)
        deadline = time.monotonic()+5
        while not values and time.monotonic()<deadline:
            pump(.01)
        if not values:
            raise TimeoutError('No dashboard response')
        return values[0]

    def search(value):
        import json
        js("document.getElementById('filter').value="+json.dumps(value)+";document.getElementById('filter').dispatchEvent(new Event('input'))")

    try:
        window.show()
        deadline = time.monotonic()+12
        while js("!!globalThis.sjtuDashboardReady") is not True:
            if time.monotonic() > deadline:
                raise TimeoutError('Dashboard not ready')
            pump(.1)
        js("location.hash='#catalog';document.getElementById('pageSize').value='40';document.getElementById('pageSize').dispatchEvent(new Event('change'))")
        while js("document.querySelectorAll('.courseCard').length") != 40:
            if time.monotonic() > deadline:
                raise TimeoutError('No synthetic cards')
            pump(.1)
        for page in ("records", "connection", "monitor"):
            js("location.hash='#"+page+"'")
            pump(.12)
            js("document.dispatchEvent(new KeyboardEvent('keydown',{key:'f',metaKey:true}))")
            pump(.12)
            assert js("location.hash === '#catalog' && document.activeElement.id === 'filter'")
        assert js("document.activeElement.id") == 'filter'
        js("document.getElementById('topNext').click()")
        assert js("document.querySelector('.courseName').textContent.startsWith('DEMO1041')")
        js("document.querySelector('.courseMain').click()")
        search('ＤＥＭＯ１０４１ 张老师 闵行 周一')
        assert js("document.querySelectorAll('.courseCard').length") == 1
        assert js("document.querySelector('.courseCard').classList.contains('selected')")
        assert js("document.querySelector('.teacherTime').textContent.includes('东中院')")
        search('张老师 闵行')
        js("document.getElementById('catalogSection').scrollIntoView()")
        pump(.5)
        assert window.grab().save(str(output/'search.png'))
        js("document.getElementById('onlyQueued').click()")
        assert js("document.querySelectorAll('.courseCard').length") == 1
        js("document.getElementById('resetSearch').click()")
        assert js("document.querySelectorAll('.queueRow').length") == 1
        assert js("document.querySelectorAll('.courseCard').length") == 40
        js("document.dispatchEvent(new KeyboardEvent('keydown',{key:'f',ctrlKey:true}))")
        assert js("document.activeElement.id") == 'filter'
        for lang in ('zh-CN','zh-TW','en'):
            js("SJTUI18n.change('"+lang+"')")
            search('DEMO')
            js("location.hash='#monitor'")
            pump(.2)
            js("document.querySelector('.queueRow').scrollIntoView({block:'center'})")
            for width in (1280, 1024, 915, 900):
                window.resize(width,800)
                pump(.25)
                assert js("document.documentElement.scrollWidth <= innerWidth"), (lang,width)
                assert js("['.queueCard','.monitorQueue','.queueRow'].every(s=>{const e=document.querySelector(s);return !e||e.scrollWidth<=e.clientWidth+1})"), (lang,width)
                assert js("['.queueDetails','.queueRemove'].every(s=>{const e=document.querySelector(s);if(!e)return true;const r=e.getBoundingClientRect();return r.width>0&&r.right<=document.querySelector('.queueCard').getBoundingClientRect().right})"), (lang,width)
                js("location.hash='#catalog'")
                pump(.15)
                assert js("document.getElementById('filter').getClientRects().length>0")
                assert js("Array.from(document.querySelectorAll('#searchTools button,#topPages button')).every(e=>e.scrollWidth<=e.clientWidth+2)"), (lang,width)
                js("location.hash='#monitor'")
                pump(.15)
        assert not controller.running and window.school.url().isEmpty()
        print("PASS 120 synthetic classes, shortcut events, paging, combined search, selected-only, reset and 12 layouts")
    finally:
        window.close()
        window.dispose_pages()
        app.processEvents()
        controller.close()
        server.shutdown()
        server.server_close()
