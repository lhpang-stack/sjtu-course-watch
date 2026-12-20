"""Offline verification of manual portal tabs while a sample is active."""
from pathlib import Path
import sys
import tempfile
import threading
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox
from PySide6.QtWebEngineCore import QWebEngineUrlRequestInterceptor
from sjtu_course_watch.desktop import QApplication, DesktopController, DesktopWindow, QUrl, SELECTION_URL, PORTAL_URL
from sjtu_course_watch.server import WatchServer
from test_product import CONTEXT, directory, row
from test_server import SilentNotifier


class Offline(QWebEngineUrlRequestInterceptor):
    def __init__(self):
        super().__init__()
        self.urls = []

    def interceptRequest(self, request):
        if request.requestUrl().scheme() in ("http", "https"):
            self.urls.append(request.requestUrl().toString())
            request.block(True)


app = QApplication([])


def settle(seconds=.6):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(.01)


def wait_document(window, view, origin):
    deadline = time.monotonic() + 8
    host = origin.split("://", 1)[-1]
    expected_text = ("🔒 " if origin.startswith("https://") else "") + host
    while time.monotonic() < deadline:
        settle(.05)
        if (window.tabs.currentWidget() is view and not view.page().isLoading()
                and window.origin_label.text() == expected_text
                and window.origin_label.toolTip() == origin):
            return
    raise AssertionError(("School origin not rendered", origin, window.origin_label.text(), window.origin_label.toolTip()))


def decide(window, leave=False, interrupt=None):
    seen = []
    def click():
        dialog = window.exit_prompt
        if dialog is None:
            return
        seen.append(dialog.defaultButton().text())
        if interrupt:
            interrupt()
        if leave:
            next(b for b in dialog.buttons() if dialog.buttonRole(b) == QMessageBox.ButtonRole.DestructiveRole).click()
        else:
            dialog.defaultButton().click()
    QTimer.singleShot(150, click)
    return seen


def check_home(window, controller):
    settle(1.5)
    controller.session.update(status="outside_period")
    home = window.extra_school_view(manual=True)
    home.setHtml("<p>我的应用</p>", QUrl(PORTAL_URL))
    wait_document(window, home, "https://i.sjtu.edu.cn")
    home.setHtml("<p>我的消息</p>", QUrl(PORTAL_URL + "&lang=zh"))
    wait_document(window, home, "https://i.sjtu.edu.cn")
    settle(.35)
    assert not controller.session.get("accountLabel")
    home.page().runJavaScript("document.body.innerHTML='<p>学号：123456789012</p>'")
    deadline = time.monotonic() + 6
    while not controller.session.get("accountLabel") and time.monotonic() < deadline:
        settle(.05)
    assert controller.session.get("accountLabel") == "123*****012"
    assert not controller.running and not controller.pending
    window.close_school_tab(home)
    controller.session.pop("accountLabel")
    controller.session.update(status="unknown")
    print("PASS delayed home identity resolved on the current document only")



def check_tabs(window, controller):
    settle(1.5)
    assert window.school.url().isEmpty()
    assert [window.tab_pills[v].text() for v in (window.dashboard, window.school)] == ["SJTU选课助手", "自主选课"]
    window.tabs.setCurrentWidget(window.school)
    assert controller.activity == "session" and not controller.running
    controller.stop()
    window.assistant_action.trigger()
    assert window.tabs.currentWidget() == window.dashboard
    print("PASS initial school tab queues one check and returns to the assistant")
    window.school.setHtml("<h1>合成选课页</h1>", QUrl(SELECTION_URL))
    settle()
    controller.catalog.context = CONTEXT.copy()
    controller.catalog.merge(directory(), 1000)
    controller.session.update(status="valid", contextKey=CONTEXT["key"])
    controller.session["checkedAt"] = controller.clock()
    window.dashboard.page().runJavaScript("location.hash='console';refresh(true)")
    settle(.5)
    rendered = []
    window.dashboard.page().runJavaScript(
        "document.getElementById('checkedTime').textContent", rendered.append)
    settle(.25)
    assert rendered and time.strftime("%H:%M", time.localtime(controller.session["checkedAt"])) in rendered[0]
    window.dashboard.page().runJavaScript("location.hash='monitor'")
    settle(.25)
    controller.set_targets({"categoryIds": [], "classIds": [row()["id"]]})
    controller.start()
    run = controller.monitor_run_id
    seen = decide(window)
    assert not window.close() and seen == ["继续使用"]
    assert window.isVisible() and controller.running and not window.peer.closed
    # Exercise the dashboard POST and native message queue, not just closeEvent.
    window.dashboard.page().runJavaScript("document.getElementById('quit').click()")
    seen = []
    def dismiss():
        if window.exit_prompt:
            seen.append(window.exit_prompt.defaultButton().text())
            window.exit_prompt.defaultButton().click()
        elif not seen:
            QTimer.singleShot(50, dismiss)
    QTimer.singleShot(50, dismiss)
    settle(1)
    assert seen == ["继续使用"] and controller.monitor_run_id == run and controller.running
    assert window.heartbeat.isActive() and window.ui_timer.isActive()
    print("PASS cancel native close and dashboard quit without interrupting monitoring")
    window.tabs.setCurrentWidget(window.school)
    window.update_toolbar()
    assert not window.reload_action.isEnabled() and not window.check_action.isEnabled()
    assert window.tab_pills[window.school].close_button is None
    window.assistant_action.trigger()
    assert window.tabs.currentWidget() == window.dashboard
    for activity in ("monitor", "catalog"):
        with patch.object(controller, "activity", activity):
            from PySide6.QtWebEngineWidgets import QWebEngineView
            with patch.object(QWebEngineView, "setUrl") as opened:
                window.tab_pills[window.school].clicked.emit()
                opened.assert_called_once_with(QUrl(SELECTION_URL))
            settle(.2)
            existing = window.tabs.currentWidget()
            assert existing in window.extra_views and existing.page().manual
            existing.setHtml("<input value='pending'>", QUrl(SELECTION_URL))
            wait_document(window, existing, "https://i.sjtu.edu.cn")
            assert not window.tab_pills[window.school].isVisible()
            assert window.tab_pills[existing].text() == "自主选课"
            assert window.tab_pills[existing].isVisible()
            # Ignore unrelated resources (e.g. a late favicon). No navigation
            # or reload of the manual document is permitted here.
            loads = []
            existing.loadStarted.connect(lambda: loads.append(True))
            before = offline.urls.count(SELECTION_URL)
            window.select_workspace(1)
            settle(.1)
            assert window.tabs.currentWidget() is existing and not loads
            assert offline.urls.count(SELECTION_URL) == before
            assert bool(window.tab_pills[existing].property("active")), "Active tab pill no longer matches visible form"
            window.tab_pills[window.dashboard].clicked.emit()
            window.select_workspace(1)
            assert window.tabs.currentWidget() is existing and not loads
            assert offline.urls.count(SELECTION_URL) == before
            if sys.platform in {"darwin", "win32"}:
                from PySide6.QtCore import Qt
                from PySide6.QtTest import QTest
                window.activateWindow()
                settle(.1)
                def command(key):
                    QTest.keyClick(window, key, Qt.KeyboardModifier.ControlModifier)
                    settle(.1)
                command(Qt.Key.Key_1)
                assert window.tabs.currentWidget() is window.dashboard
                command(Qt.Key.Key_W)
                assert window.isVisible() and existing in window.extra_views
                command(Qt.Key.Key_2)
                assert window.tabs.currentWidget() is existing and not loads
                with patch.object(existing.page(), "isLoading", return_value=True):
                    command(Qt.Key.Key_W)
                    assert existing in window.extra_views
                command(Qt.Key.Key_W)
                assert existing not in window.extra_views
            else:
                window.close_school_tab(existing)
            assert window.tabs.currentWidget() is window.dashboard
            assert bool(window.tab_pills[window.dashboard].property("active")) and window.tabs.count() == 2
            assert window.tab_pills[window.school].isVisible()
    assert controller.running and controller.monitor_run_id == run
    print("PASS repeated portal navigation keeps the active manual form and tab selection aligned")
    for selector in ("#selectionLink", ".schoolShortcuts a:last-child"):
        window.dashboard.page().runJavaScript("document.querySelector('" + selector + "').click()")
        settle()
        print("shortcut", selector, "active", controller.running, "tabs", window.tabs.count(), flush=True)
        assert controller.running and controller.monitor_run_id == run
        manual = window.tabs.currentWidget()
        assert manual in window.extra_views and manual is not window.school
        expected = SELECTION_URL if selector == "#selectionLink" else PORTAL_URL
        deadline = time.monotonic() + 8
        while (expected not in offline.urls or manual.page().isLoading()) and time.monotonic() < deadline:
            settle(.05)
        assert expected in offline.urls, offline.urls
        assert not manual.page().isLoading()
        window.update_toolbar()
        assert window.tab_pills[manual].close_button is not None and window.tab_pills[manual].close_button.isVisible()
        if selector == "#selectionLink":
            assert not window.reload_action.isVisible() and not window.check_action.isVisible()
            with patch.object(manual, "setUrl") as navigate:
                window.open_official(SELECTION_URL)
                assert window.tabs.currentWidget() is manual and window.tabs.count() == 3
                navigate.assert_not_called()
                window.verify_official()
                navigate.assert_called_once_with(QUrl(SELECTION_URL))
                controller.school_retry_at = controller.monotonic() + 30
                window.verify_official()
                assert navigate.call_count == 1
                controller.school_retry_at = controller.monotonic()
            fixture = """<span id="xkxn">2026</span><span id="xkxq">2</span>
                <span id="yxkcs">1</span><span id="yxxfs">2.5</span>
                <div class="choosedBox"><div id="right_TEST"><ul id="right_ul_TEST"></ul></div></div>"""
            manual.setHtml(fixture, QUrl(SELECTION_URL))
            wait_document(window, manual, "https://i.sjtu.edu.cn")
            settle(.3)
            assert "官网已选 1 门，2.5 学分" in window.statusBar().currentMessage()
            manual.setHtml(fixture, QUrl(SELECTION_URL))
            settle(.4)
            assert not window.statusBar().currentMessage()
            manual.review_generation = manual.home_generation + 1
            manual.setHtml(fixture.replace('class="choosedBox"', 'id="choosedBox"'), QUrl(SELECTION_URL))
            settle(.6)
            assert "官网已选 1 门，2.5 学分" in window.statusBar().currentMessage()
            manual.review_generation = manual.home_generation + 1
            manual.setHtml(fixture.replace('>1</span>', '>2</span>'), QUrl(SELECTION_URL))
            settle(4.5)
            assert "未核实" in window.statusBar().currentMessage()
            print("PASS review totals require matching rows, clear on navigation and reject partial lists")
        else:
            assert window.reload_action.isEnabled() and not window.check_action.isEnabled()
        assert manual.page().profile() == window.school_profile
        assert manual.page().webChannel() is None and manual.page().scripts().count() == 0
        assert window.school.url().toString() == SELECTION_URL
        manual.setHtml("<p>合成页面</p>", QUrl("https://i.sjtu.edu.cn/xtgl/index_initMenu.html?private=never-display"))
        wait_document(window, manual, "https://i.sjtu.edu.cn")
        window.reload_action.trigger()
        settle()
        assert controller.running and controller.monitor_run_id == run
        window.back_action.trigger()
        settle()
        assert controller.running and controller.monitor_run_id == run
        window.tab_pills[manual].close_button.click()
        settle()
        assert window.tabs.count() == 2 and not window.extra_views
        assert window.tabs.currentWidget() == window.dashboard
    print("PASS both shortcuts, same private school profile, isolated reader, back/reload/close preserve monitoring")
    window.dashboard.page().runJavaScript("document.getElementById('selectionLink').click()")
    settle()
    manual = window.tabs.currentWidget()
    manual.setHtml("<p>模拟认证</p>", QUrl("https://jaccount.sjtu.edu.cn/login?private=never-display"))
    wait_document(window, manual, "https://jaccount.sjtu.edu.cn")
    # 1.1.0 debounces transient SSO bounces for 3.5s before interrupting.
    assert controller.running and controller.session["status"] == "valid"
    deadline = time.monotonic() + 5.5
    while (controller.running or controller.session["status"] != "expired") and time.monotonic() < deadline:
        settle(.05)
    assert not controller.running and not controller.pending and controller.targets["resolvedCount"] == 1
    assert controller.session["status"] == "expired" and controller.alarm["kind"] == "auth"
    assert window.origin_label.text() == "🔒 jaccount.sjtu.edu.cn"
    assert window.origin_label.toolTip() == "https://jaccount.sjtu.edu.cn"
    if sys.platform in {"darwin", "win32"}:
        window.workspace_shortcut(-1)
        assert window.tabs.currentWidget() is manual
        assert manual in window.extra_views
    print("PASS login redirect invalidates the old identity and preserves the queue")
    window.update_toolbar()
    assert window.tabs.currentWidget() is manual and window.assistant_action.text() == "查看提醒"
    for width in (900, 1280, 900):
        window.resize(width, 760)
        settle(.2)
        assert window.tools_below_tabs == (width == 900)
        assert window.tab_pills[window.dashboard].geometry().left() >= 0
        assert window.tab_pills[manual].geometry().right() <= window.tab_track.width()
        assert not window.tab_track.geometry().intersects(window.school_toolbar.geometry())
        assert window.school_toolbar.widgetForAction(window.assistant_action).isVisible()
        assert window.origin_label.text() == "🔒 jaccount.sjtu.edu.cn"
        assert window.tabs.currentWidget() is manual and controller.alarm["active"]
    print("PASS narrow and wide portal layouts retain alert, origin, current tab and login form")
    window.assistant_action.trigger()
    assert window.tabs.currentWidget() is window.dashboard and controller.alarm["active"]
    assert not window.tools_below_tabs and window.workspace_strip.height() == 56
    window.resize(1280, 880)
    seen = decide(window)
    assert not window.close() and seen and controller.alarm["active"]
    controller.acknowledge()
    window.tabs.setCurrentWidget(manual)
    assert window.assistant_action.text() == "返回助手"
    print("PASS visible alert shortcut preserves the school page and requires acknowledgement")
    manual.setHtml("<p>模拟教学信息服务网</p>", QUrl(PORTAL_URL))
    settle()
    controller.school_retry_at = controller.monotonic() + 725
    for lang, label in (("en","University portal"),
                        ("zh-TW","教學資訊服務網"), ("zh-CN","教学信息服务网")):
        window.dashboard.page().runJavaScript("SJTUI18n.change('" + lang + "')")
        settle(.15)
        window.sync_shell()
        settle(.3)
        assert window.tabs.tabText(window.tabs.currentIndex()) == label
        assert not window.check_action.isEnabled() and window.reload_action.isEnabled()
        assert window.reload_action.isVisible() and window.check_action.isVisible()
        prefix = {"zh-CN":"等待检查", "zh-TW":"等待檢查", "en":"Wait"}[lang]
        assert window.check_action.text().startswith(prefix + " 00:12:")
        window.check_action.trigger()
        assert controller.activity=="idle" and not controller.pending
    window.tabs.setCurrentWidget(window.school)
    window.update_toolbar()
    assert not window.reload_action.isEnabled() and not window.check_action.isEnabled()
    controller.school_retry_at = controller.monotonic()
    window.update_toolbar()
    assert window.check_action.isEnabled() and not window.reload_action.isEnabled()
    assert window.check_action.text()=="检查选课状态"
    assert window.check_action.isVisible() and not window.reload_action.isVisible()
    print("PASS primary selection page offers one status refresh action")
    window.tabs.setCurrentWidget(manual)
    print("PASS trilingual toolbar wait expires without requesting school data")
    assert window.check_action.isEnabled()
    window.check_action.trigger()
    assert controller.activity == "session" and not controller.running
    window.tabs.setCurrentWidget(window.school)
    window.update_toolbar()
    assert not window.reload_action.isEnabled() and not window.check_action.isEnabled()
    assert window.check_action.text()=="正在检查…"
    with patch.object(window.school, "reload") as reload:
        window.school_reload()
        window.school_back()
        reload.assert_not_called()
    assert controller.activity=="session"
    window.tabs.setCurrentWidget(manual)
    print("PASS checking locks reader navigation without cancelling the session")
    # Hold the main reader navigation while a manual tab changes the shared login.
    for url, expected in (("https://i.sjtu.edu.cn/xtgl/login_slogin.html", "expired"),
                          ("https://jaccount.sjtu.edu.cn/login?private=never-display", "expired"),
                          (PORTAL_URL, "connection_error")):
        with patch.object(window.school, "setUrl"):
            controller.tick()
            pending_id = controller.pending["id"]
            manual.setHtml("<p>模拟账号切换</p>", QUrl(url))
            deadline = time.monotonic() + (5.5 if expected == "expired" else 1.5)
            while (controller.pending is not None or manual.page().isLoading()) and time.monotonic() < deadline:
                settle(.05)
        assert controller.activity == "idle" and controller.pending is None
        assert controller.session["status"] == expected and not window.follow_login
        assert controller.auth_paused == (expected == "expired")
        assert not controller.receive_result(window.peer, {"id":pending_id, "context":CONTEXT,
            "observations":[], "errors":[], "completionReason":"complete"})
        assert controller.targets["resolvedCount"] == 1 and not controller.running
        assert window.tabs.currentWidget() is manual and window.school.url().toString() == SELECTION_URL
        assert "private" not in controller.session["message"]
        window.update_toolbar()
        window.check_action.trigger()
        assert controller.activity == "session"
    print("PASS manual sign-in and return retire pending checks without accepting the old account")
    controller.stop()
    window.tab_pills[manual].close_button.click()
    assert window.tabs.currentWidget() == window.dashboard
    print("PASS manual check after sign-in and three language labels")
    controller.session.update(status="valid", contextKey=CONTEXT["key"])
    controller.start()
    seen = decide(window, leave=True, interrupt=lambda: controller.school_interrupted("模拟中断"))
    assert not window.close() and seen and controller.alarm["active"] and window.isVisible()
    seen = decide(window, leave=True)
    assert window.close() and seen and window.peer.closed and not window.heartbeat.isActive()
    print("PASS new alert supersedes pending quit, explicit exit closes native window")


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
    runtime = Path(temp)
    controller = DesktopController(runtime=runtime, notifier=SilentNotifier())
    server = WatchServer(controller, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    window = DesktopWindow(controller, server.server_address[1], runtime)
    offline = Offline()
    window.school_profile.setUrlRequestInterceptor(offline)
    window.dashboard.page().setAudioMuted(True)
    try:
        window.show()
        if "--home" in sys.argv:
            check_home(window, controller)
        else:
            check_tabs(window, controller)
    finally:
        controller.stop()
        if controller.alarm["active"]:
            controller.acknowledge(controller.alarm.get("eventId"))
        window.close()
        window.dispose_pages()
        app.processEvents()
        controller.close()
        server.shutdown()
        server.server_close()
