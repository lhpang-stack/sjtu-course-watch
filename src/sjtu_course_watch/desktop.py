"""Native desktop host with an isolated, application-owned school session."""
from __future__ import annotations

import json
import threading
import time

from PySide6.QtCore import QFile, QIODevice, QObject, QTimer, QUrl, Signal, Slot, QCoreApplication, QEvent
from PySide6.QtNetwork import QNetworkProxyFactory
from PySide6.QtGui import QIcon
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineScript, QWebEngineLoadingInfo
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QMainWindow, QTabWidget, QToolBar, QLabel

from .native_peer import NativePeer, is_selection_url
from .platform_paths import resource_directory
from .product import ProductController
from .server import NativeAlarm, SELECTION_URL, WatchServer

WORLD = QWebEngineScript.ScriptWorldId.ApplicationWorld.value


class Commands(QObject):
    received = Signal(dict)


class ReaderChannel(QObject):
    answered = Signal(str)

    def __init__(self, host):
        super().__init__(host)
        self.host = host

    @Slot(str)
    def receive(self, raw):
        request = None
        try:
            if len(raw.encode("utf-8")) > 1_060_000:
                raise ValueError("reader message too large")
            envelope = json.loads(raw)
            request = envelope["request"]
            if not isinstance(request, int):
                raise ValueError("invalid acknowledgement id")
            answer = self.host.peer.accept(json.dumps(envelope["message"], ensure_ascii=False),
                self.host.school.url().toString())
        except (ValueError, TypeError, KeyError) as error:
            answer = {"ok": False, "kind": "network", "message": str(error)[:200]}
        self.answered.emit(json.dumps({"request": request, "value": answer}, ensure_ascii=False))


def reader_script():
    resources = resource_directory()
    channel = QFile(":/qtwebchannel/qwebchannel.js")
    if not channel.open(QIODevice.OpenModeFlag.ReadOnly):
        raise RuntimeError("Qt WebChannel resource missing")
    source = bytes(channel.readAll()).decode("utf-8")
    channel.close()
    # School JavaScript cannot access this world or its native channel.
    guard = "if (location.origin === 'https://i.sjtu.edu.cn' && location.pathname === '/xsxk/zzxkyzb_cxZzxkYzbIndex.html') {\n"
    parts = [source, (resources / "web/native-reader.js").read_text(encoding="utf-8")]
    for name in ["query-context.js", "query-data.js", "query-transport.js", "query-runner.js", "reader.js"]:
        parts.append((resources / "extension" / name).read_text(encoding="utf-8"))
    return guard + "\n".join(parts) + "\n}"


class SchoolPage(QWebEnginePage):
    def __init__(self, profile, host):
        super().__init__(profile, host)
        self.host = host

    def createWindow(self, window_type):
        # School login windows stay within the same app-owned session.
        view = QWebEngineView(self.host)
        page = SchoolPage(self.profile(), self.host)
        view.setPage(page)
        view.urlChanged.connect(self.host.show_school_origin)
        self.host.tabs.addTab(view, "学校登录")
        self.host.tabs.setCurrentWidget(view)
        self.host.extra_views.append(view)
        return page


class DashboardPage(QWebEnginePage):
    def __init__(self, profile, host):
        super().__init__(profile, host)
        self.host = host

    def createWindow(self, window_type):
        self.host.tabs.setCurrentWidget(self.host.school)
        return self.host.school.page()


class DesktopController(ProductController):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from .translation import OfflineTranslator
        self.translator = OfflineTranslator()
        if isinstance(self.notifier, NativeAlarm):
            self.notifier.notification_formatter = self.format_notification

    def format_notification(self, title, message):
        from .startup_ui import read_locale
        locale = read_locale(self.runtime)
        try:
            if locale == 'zh-TW':
                return self.translator.traditional(title), self.translator.traditional(message)
            if locale in {'en', 'fr'}:
                return tuple(self.translator.translate([{'text': title}, {'text': message}], locale))
            return title, message
        except (ImportError, OSError, ValueError, RuntimeError):
            return ('SJTU Course Watch', {'fr': 'Traduction indisponible. Consultez l’application.',
                'en': 'Translation unavailable. See the application.',
                'zh-TW': '翻譯暫時無法使用，請查看應用程式。'}.get(locale, '翻译暂时无法使用，请查看应用。'))

    def state(self, *args, **kwargs):
        result = super().state(*args, **kwargs)
        result["desktop"] = True
        result["extensionPath"] = ""
        result["offlineTranslation"] = self.translator.available
        return result

    def translate_text(self, payload):
        if not isinstance(payload, dict) or set(payload) != {"locale", "items"}:
            raise ValueError("Invalid translation request")
        return self.translator.translate(payload["items"], payload["locale"])


class DesktopWindow(QMainWindow):
    def __init__(self, controller, port, runtime):
        super().__init__()
        self.controller = controller
        self.command = Commands(self)
        self.peer = NativePeer(controller, self.command.received.emit)
        self.command.received.connect(self.dispatch)
        self.active = None
        self.school_failed = False
        self.wait_started = 0
        self.extra_views = []
        self.setWindowTitle("SJTU选课助手")
        self.setWindowIcon(QIcon(str(resource_directory() / 'web/app-icon.png')))
        self.resize(1280, 880)
        self.tabs = QTabWidget(self)
        self.setCentralWidget(self.tabs)
        self.school_toolbar = QToolBar(self)
        self.school_toolbar.setMovable(False)
        self.addToolBar(self.school_toolbar)
        self.back_action = self.school_toolbar.addAction("返回")
        self.reload_action = self.school_toolbar.addAction("刷新学校页面")
        self.origin_label = QLabel(self.school_toolbar)
        self.origin_label.setMargin(8)
        self.school_toolbar.addWidget(self.origin_label)
        self.back_action.triggered.connect(self.school_back)
        self.reload_action.triggered.connect(self.school_reload)
        self.tabs.currentChanged.connect(self.show_school_origin)
        self.school_toolbar.hide()
        self.ui_profile = QWebEngineProfile("assistant-ui", self)
        self.ui_profile.setPersistentStoragePath(str(runtime / "webview/ui"))
        self.ui_profile.setCachePath(str(runtime / "webview/cache"))
        self.dashboard = QWebEngineView(self)
        self.dashboard.setPage(DashboardPage(self.ui_profile, self))
        self.tabs.addTab(self.dashboard, "SJTU选课助手")
        self.dashboard.setUrl(QUrl(f"http://127.0.0.1:{port}/"))
        self.school_profile = QWebEngineProfile(self)
        # Session credentials stay in RAM, independent from all installed browsers.
        self.school_profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
        self.school = QWebEngineView(self)
        self.school.setPage(SchoolPage(self.school_profile, self))
        self.school.urlChanged.connect(self.show_school_origin)
        self.school.page().loadingChanged.connect(self.school_loading)
        self.school.page().renderProcessTerminated.connect(self.school_crashed)
        self.tabs.addTab(self.school, "学校教学信息服务网")
        self.reader_channel = ReaderChannel(self)
        self.channel = QWebChannel(self.school.page())
        self.channel.registerObject("reader", self.reader_channel)
        self.school.page().setWebChannel(self.channel, WORLD)
        script = QWebEngineScript()
        script.setName("sjtu-read-only-reader")
        script.setWorldId(WORLD)
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)
        script.setRunsOnSubFrames(False)
        script.setSourceCode(reader_script())
        self.school.page().scripts().insert(script)
        self.ready_timer = QTimer(self)
        self.ready_timer.setInterval(250)
        self.ready_timer.timeout.connect(self.check_ready)
        self.heartbeat = QTimer(self)
        self.heartbeat.setInterval(10000)
        self.heartbeat.timeout.connect(lambda: controller.heartbeat(self.peer))
        self.heartbeat.start()
        self.chrome_state = None
        self.ui_timer = QTimer(self)
        self.ui_timer.setInterval(750)
        self.ui_timer.timeout.connect(self.sync_shell)
        self.ui_timer.start()
        self.peer.connect()

    def sync_shell(self):
        def update(value):
            if isinstance(value, str):
                try:
                    value = json.loads(value)
                except ValueError:
                    return
            if not isinstance(value, list) or len(value) != 2 or value == self.chrome_state:
                return
            self.chrome_state = value
            locale, dark = value
            from .startup_ui import save_locale
            save_locale(self.controller.runtime, locale)
            labels = {"zh-CN": ["SJTU选课助手", "学校教学信息服务网", "学校登录"],
                      "zh-TW": ["SJTU選課助手", "學校教學資訊服務網", "學校登入"],
                      "en": ["SJTU Course Watch", "School enrollment", "School sign-in"],
                      "fr": ["SJTU Course Watch", "Inscription aux cours", "Connexion à l’université"]}.get(locale, ["SJTU Course Watch", "School enrollment", "School sign-in"])
            self.setWindowTitle(labels[0])
            for index in range(self.tabs.count()):
                self.tabs.setTabText(index, labels[min(index, 2)])
            toolbar_labels = {"zh-CN": ["返回", "刷新学校页面"], "zh-TW": ["返回", "重新整理學校頁面"],
                "en": ["Back", "Reload school page"], "fr": ["Retour", "Actualiser la page universitaire"]}[locale]
            self.back_action.setText(toolbar_labels[0])
            self.reload_action.setText(toolbar_labels[1])
            background, surface, text, muted, border = ("#141922", "#202936", "#edf3ff", "#adbbcf", "#364356") if dark else ("#f5f7fb", "#ffffff", "#202b3e", "#68778e", "#dbe2ed")
            self.setStyleSheet(f"QMainWindow, QTabWidget {{background:{background};}} QToolBar {{background:{surface};color:{text};border:0;border-bottom:1px solid {border};padding:6px;}} QToolButton {{color:{text};padding:6px 12px;}} QLabel {{color:{muted};}} QTabWidget::pane {{border:0;}} QTabBar::tab {{background:{background};color:{muted};padding:12px 22px;border:0;border-bottom:2px solid transparent;}} QTabBar::tab:selected {{background:{surface};color:{text};border-bottom-color:#718cbd;}} QTabBar::tab:hover {{color:{text};}}")
        self.dashboard.page().runJavaScript("JSON.stringify([globalThis.SJTUI18n?.locale()||'zh-CN',document.body.classList.contains('darkTheme')])", update)

    def show_school_origin(self, *args):
        view = self.tabs.currentWidget()
        self.school_toolbar.setVisible(view is not self.dashboard)
        if view is not self.dashboard and isinstance(view, QWebEngineView):
            url = view.url()
            # Authentication query strings are never displayed or logged.
            origin = url.scheme() + "://" + url.host() if url.host() else "—"
            self.origin_label.setText(origin)
            self.back_action.setEnabled(view.history().canGoBack())

    def school_back(self):
        view = self.tabs.currentWidget()
        if view is not self.dashboard and isinstance(view, QWebEngineView):
            self.controller.stop()
            view.back()

    def school_reload(self):
        view = self.tabs.currentWidget()
        if view is not self.dashboard and isinstance(view, QWebEngineView):
            self.controller.stop()
            view.reload()

    @Slot(dict)
    def dispatch(self, message):
        if message["type"] == "ping":
            self.controller.heartbeat(self.peer)
        elif message["type"] == "cancel":
            self.school.page().runJavaScript(
                f"globalThis.SJTUDesktopReader?.cancel({json.dumps(message['id'])})", WORLD)
            if self.active and self.active["id"] == message["id"]:
                self.active = None
                self.ready_timer.stop()
        elif message["type"] == "sample":
            self.active = message
            self.wait_started = time.monotonic()
            config = message["config"]
            if config["mode"] == "session" and config.get("sessionAction") == "open":
                self.tabs.setCurrentWidget(self.school)
                if self.school_failed or not is_selection_url(self.school.url().toString()):
                    self.school_failed = False
                    self.school.setUrl(QUrl(SELECTION_URL))
            self.ready_timer.start()
            self.check_ready()

    def fail_school_query(self, message):
        self.school_failed = True
        self.ready_timer.stop()
        self.active = None
        with self.controller.lock:
            pending = self.controller.pending
            query_id = pending["id"] if pending else None
        if query_id:
            self.controller.receive_result(self.peer, {"type": "sample_result", "id": query_id,
                "observations": [], "errors": [{"id": "*", "kind": "network", "message": message}]})

    def school_loading(self, information):
        # Aborted navigations are normal during school login redirects.
        if (information.status() == QWebEngineLoadingInfo.LoadStatus.LoadFailedStatus
                and information.errorCode() != -3):
            self.fail_school_query("学校页面未能打开，请检查网络或系统代理后重新连接。")
        elif information.status() == QWebEngineLoadingInfo.LoadStatus.LoadSucceededStatus:
            self.school_failed = False

    def school_crashed(self, status, code):
        self.fail_school_query("内置学校页面已中断，请重新连接学校。")

    def check_ready(self):
        command = self.active
        if not command:
            self.ready_timer.stop()
            return
        if time.monotonic() - self.wait_started > 18:
            self.ready_timer.stop()
            self.active = None
            self.controller.receive_result(self.peer, {"type": "sample_result", "id": command["id"],
                "observations": [], "errors": [{"id": "*", "kind": "auth",
                    "message": "请在应用内完成学校登录，再检查连接。"}], "workPage": {"state": "login"}})
            return
        if not is_selection_url(self.school.url().toString()):
            return
        def ready(result):
            if self.active is not command or result is not True:
                return
            self.ready_timer.stop()
            self.active = None
            self.school.page().runJavaScript(
                "globalThis.SJTUDesktopReader.sample(" + json.dumps(command, ensure_ascii=False) + ")", WORLD)
        self.school.page().runJavaScript("!!globalThis.SJTUDesktopReader", WORLD, ready)

    def closeEvent(self, event):
        self.ready_timer.stop()
        self.heartbeat.stop()
        self.ui_timer.stop()
        self.controller.stop()
        self.controller.disconnect(self.peer)
        self.peer.close()
        event.accept()

    def dispose_pages(self):
        # Delete pages before their app-owned profile (Qt requires this ordering).
        for view in [self.dashboard, self.school, *self.extra_views]:
            old_page = view.page()
            view.setPage(QWebEnginePage(view))
            old_page.deleteLater()
        self.school_profile.deleteLater()
        self.ui_profile.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def run_desktop(runtime, port, no_audio=False):
    application = QApplication.instance() or QApplication([])
    application.setApplicationName("SJTU Course Watch")
    QNetworkProxyFactory.setUseSystemConfiguration(True)
    controller = DesktopController(runtime=runtime, notifier=NativeAlarm(no_audio=no_audio))
    server = WatchServer(controller, port=port)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .25}, daemon=True)
    thread.start()
    controller.run_scheduler()
    window = DesktopWindow(controller, server.server_address[1], runtime)
    # A dashboard quit command also closes the native application.
    exit_timer = QTimer(window)
    exit_timer.setInterval(500)
    exit_timer.timeout.connect(lambda: application.quit() if not thread.is_alive() else None)
    exit_timer.start()
    window.show()
    try:
        return application.exec()
    finally:
        window.close()
        window.dispose_pages()
        application.processEvents()
        controller.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
