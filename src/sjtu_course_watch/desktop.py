"""Native desktop host with an isolated, application-owned school session."""
from __future__ import annotations

import json
import threading
import time

from PySide6.QtCore import QFile, QIODevice, QObject, QTimer, QUrl, Signal, Slot, QCoreApplication, QEvent
from PySide6.QtNetwork import QLocalServer, QLocalSocket, QNetworkProxyFactory
from PySide6.QtGui import QIcon
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineScript, QWebEngineLoadingInfo
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QMainWindow, QTabWidget, QToolBar, QLabel

from .instance import channel_name, own_runtime
from .launcher import LaunchError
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
        if answer.get("ok") and envelope["message"].get("type") == "sample_result" and self.host.follow_login:
            self.host.follow_login = False
            if self.host.controller.session["status"] in {"valid", "outside_period"}:
                self.host.tabs.setCurrentWidget(self.host.dashboard)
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
        page.windowCloseRequested.connect(lambda: self.host.close_login_popup(view))
        page.loadFinished.connect(lambda ok: self.host.login_popup_loaded(view, ok))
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

    def await_login(self, command_id):
        """End the timed document check while the user authenticates."""
        with self.lock:
            if (self.activity != "session" or not self.pending
                    or self.pending["id"] != command_id):
                return False
            self._finish_cycle("complete", "login_required", False)
            self.pending = None
            self.activity = "idle"
            self.session = {"status": "awaiting_login", "contextKey": None, "checkedAt": None,
                            "message": "请在学校窗口完成登录，返回自主选课页后将自动检查。"}
            self.work_page = {"state": "login"}
            self.observations.clear()
            return True

    def stop(self):
        with self.lock:
            if self.session["status"] == "awaiting_login":
                self.session.update(status="unknown", message="已取消连接检查，课程库与目标草稿保留。")
                if self.peer:
                    self.peer.send_json({"type": "cancel_login", "run": self.session_run_id})
            super().stop()

    def sync_catalog(self, refresh_details=False):
        with self.lock:
            if self.session["status"] != "valid":
                raise ValueError("请先连接学校，确认当前选课阶段。")
            super().sync_catalog(refresh_details)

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
        self.waiting_navigation = False
        self.follow_login = False
        self.portal_redirected = False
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
        self.school.loadStarted.connect(self.school_navigating)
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
        self.dashboard.page().runJavaScript("JSON.stringify([globalThis.SJTUI18n?.locale()||'zh-CN',!!document.body?.classList.contains('darkTheme')])", update)

    def show_school_origin(self, *args):
        view = self.tabs.currentWidget()
        self.school_toolbar.setVisible(view is not self.dashboard)
        if view is not self.dashboard and isinstance(view, QWebEngineView):
            url = view.url()
            # Authentication query strings are never displayed or logged.
            origin = url.scheme() + "://" + url.host() if url.host() else "—"
            self.origin_label.setText(origin)
            self.back_action.setEnabled(view.history().canGoBack())

    def close_login_popup(self, view):
        if view not in self.extra_views:
            return
        self.extra_views.remove(view)
        self.tabs.removeTab(self.tabs.indexOf(view))
        view.page().deleteLater()
        view.deleteLater()

    def login_popup_loaded(self, view, ok):
        if not ok or not self.follow_login or view not in self.extra_views:
            return
        # Popups share the ephemeral school profile. Only the main school
        # view owns a reader, so never transfer a redirect URL or credentials.
        url = view.url()
        home = (url.scheme() == "https" and url.host() == "i.sjtu.edu.cn"
                and url.port(443) == 443 and url.path() == "/xtgl/index_initMenu.html")
        if not home and not is_selection_url(url.toString()):
            return
        if not self.school.page().isLoading() and not is_selection_url(self.school.url().toString()):
            self.waiting_navigation = True
            self.school.setUrl(QUrl(SELECTION_URL))
        self.tabs.setCurrentWidget(self.school)
        self.close_login_popup(view)

    def school_back(self):
        view = self.tabs.currentWidget()
        if view is not self.dashboard and isinstance(view, QWebEngineView):
            self.follow_login = False
            self.controller.stop()
            view.back()

    def school_reload(self):
        view = self.tabs.currentWidget()
        if view is not self.dashboard and isinstance(view, QWebEngineView):
            if view is self.school and is_selection_url(view.url().toString()):
                with self.controller.lock:
                    if self.controller.activity == "idle" and not self.controller.alarm["active"]:
                        self.controller.check_session()
                        return
            self.controller.stop()
            view.reload()

    @Slot(dict)
    def dispatch(self, message):
        if message["type"] == "ping":
            self.controller.heartbeat(self.peer)
        elif message["type"] == "cancel_login":
            if self.controller.session_run_id == message["run"]:
                self.follow_login = False
        elif message["type"] == "cancel":
            if not self.active or self.active["id"] == message["id"]:
                self.follow_login = False
            self.school.page().runJavaScript(
                f"globalThis.SJTUDesktopReader?.cancel({json.dumps(message['id'])})", WORLD)
            if self.active and self.active["id"] == message["id"]:
                self.active = None
                self.ready_timer.stop()
        elif message["type"] == "sample":
            with self.controller.lock:
                if not self.controller.pending or self.controller.pending["id"] != message["id"]:
                    return
            self.active = message
            self.wait_started = time.monotonic()
            config = message["config"]
            self.waiting_navigation = False
            if config["mode"] == "session" and config.get("sessionAction") == "inspect":
                self.follow_login = True
            elif config["mode"] == "session":
                # Explicit checks need a fresh document, including across opening time.
                self.follow_login = True
                self.portal_redirected = False
                self.waiting_navigation = True
                self.school_failed = False
                if config.get("sessionAction") == "open":
                    self.tabs.setCurrentWidget(self.school)
                self.school.setUrl(QUrl(SELECTION_URL))
            self.ready_timer.start()
            self.check_ready()

    def fail_school_query(self, message):
        self.school_failed = True
        self.follow_login = False
        self.ready_timer.stop()
        self.active = None
        with self.controller.lock:
            pending = self.controller.pending
            query_id = pending["id"] if pending else None
            if not pending and self.controller.session["status"] in {"awaiting_login", "valid"}:
                self.controller.session.update(status="connection_error", contextKey=None,
                                               checkedAt=self.controller.clock(), message=message)
                self.controller.observations.clear()
        if query_id:
            self.controller.receive_result(self.peer, {"type": "sample_result", "id": query_id,
                "observations": [], "errors": [{"id": "*", "kind": "network", "message": message}]})

    def school_navigating(self):
        # A user navigation replaces the document that supplied the last
        # context. Never keep showing a verified identity from a previous page.
        with self.controller.lock:
            if self.controller.activity in {"monitor", "catalog"}:
                self.controller.stop()
            if (self.controller.activity == "idle"
                    and self.controller.session["status"] in {"valid", "outside_period"}):
                self.controller.session.update(status="unknown", contextKey=None,
                    message="请先连接学校，确认当前选课阶段。")
                self.controller.observations.clear()

    def school_loading(self, information):
        # Aborted navigations are normal during school login redirects.
        if (information.status() == QWebEngineLoadingInfo.LoadStatus.LoadFailedStatus
                and information.errorCode() != -3):
            self.fail_school_query("学校页面未能打开，请检查网络或系统代理后重新连接。")
        elif information.status() == QWebEngineLoadingInfo.LoadStatus.LoadSucceededStatus:
            self.school_failed = False
            self.waiting_navigation = False
            url = self.school.url()
            if not is_selection_url(url.toString()):
                # Some jAccount flows return to the portal home first. Never
                # redirect arbitrary pages or loop if the portal refuses entry.
                if (self.follow_login and not self.portal_redirected and url.scheme() == "https"
                        and url.host() == "i.sjtu.edu.cn" and url.port(443) == 443
                        and url.path() == "/xtgl/index_initMenu.html"):
                    self.portal_redirected = self.waiting_navigation = True
                    self.school.setUrl(QUrl(SELECTION_URL))
                    return
                if self.active and self.active["config"]["mode"] == "session":
                    self.tabs.setCurrentWidget(self.school)
                    # Only a known school login origin can suspend the check.
                    # A redirect by itself never authenticates the user.
                    if (url.scheme() == "https" and url.port(443) == 443
                            and (url.host() == "jaccount.sjtu.edu.cn" or
                                 (url.host() == "i.sjtu.edu.cn" and "login" in url.path().lower()))
                            and not url.userInfo() and not self.school.page().isLoading()
                            and self.controller.await_login(self.active["id"])):
                        self.active = None
                        self.ready_timer.stop()
                return
            # A normal jAccount sign-in may outlast the initial check. Inspect
            # the returned page once, without reopening it or starting a scan.
            with self.controller.lock:
                if (self.follow_login and not self.active and not self.controller.pending
                        and self.controller.activity == "idle" and not self.controller.alarm["active"]
                        and self.controller.session["status"] == "awaiting_login"):
                    self.controller.check_session()
                    self.controller.session_action = "inspect"

    def school_crashed(self, status, code):
        self.fail_school_query("内置学校页面已中断，请重新连接学校。")

    def check_ready(self):
        command = self.active
        if not command:
            self.ready_timer.stop()
            return
        if time.monotonic() - self.wait_started > 50:
            if self.waiting_navigation or is_selection_url(self.school.url().toString()):
                self.fail_school_query("学校页面加载超时，请检查网络后重试。")
                return
            self.fail_school_query("学校页面未返回自主选课，请检查页面后重试。")
            return
        if self.waiting_navigation or self.school.page().isLoading() or not is_selection_url(self.school.url().toString()):
            return
        def ready(result):
            if (self.active is not command or result is not True or self.school.page().isLoading()
                    or not is_selection_url(self.school.url().toString())):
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


def _activate_existing(name, timeout=6):
    """Focus only. No tokens, URLs, session data or remote commands."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        client = QLocalSocket()
        try:
            client.connectToServer(name)
            if client.waitForConnected(250):
                if client.bytesAvailable() or client.waitForReadyRead(1500):
                    return bytes(client.readAll()) == b"shown"
        finally:
            client.abort()
        time.sleep(.1)
    return False


def _show_existing(window, channel):
    while channel.hasPendingConnections():
        client = channel.nextPendingConnection()
        if window.isMinimized():
            window.showNormal()
        else:
            window.show()
        window.raise_()
        window.activateWindow()
        client.write(b"shown")
        client.flush()
        client.disconnectFromServer()
        client.deleteLater()


def run_desktop(runtime, port, no_audio=False):
    application = QApplication.instance() or QApplication([])
    application.setApplicationName("SJTU Course Watch")
    name = channel_name(runtime)
    with own_runtime(runtime) as primary:
        if not primary:
            if _activate_existing(name):
                return 0
            raise LaunchError("已有程序正在使用选课助手数据目录，暂时无法唤回窗口。")
        # Only the file lock owner may clear a stale local socket after a crash.
        channel = QLocalServer()
        channel.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        QLocalServer.removeServer(name)
        if not channel.listen(name):
            raise LaunchError("无法建立本机窗口连接。")
        try:
            return _run_primary(application, channel, runtime, port, no_audio)
        finally:
            channel.close()


def _run_primary(application, channel, runtime, port, no_audio):
    QNetworkProxyFactory.setUseSystemConfiguration(True)
    # Reserve the endpoint before accessing any settings. Never send an HTTP
    # probe to whatever unrelated process may already be using this port.
    try:
        server = WatchServer(None, port=port)
    except OSError as exc:
        raise LaunchError(f"无法使用本机端口 {port}。") from exc
    controller = window = thread = notifier = None
    try:
        notifier = NativeAlarm(no_audio=no_audio)
        controller = DesktopController(runtime=runtime, notifier=notifier)
        server.controller = controller
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .25}, daemon=True)
        thread.start()
        controller.run_scheduler()
        window = DesktopWindow(controller, server.server_address[1], runtime)
        channel.newConnection.connect(lambda: _show_existing(window, channel))
        exit_timer = QTimer(window)
        exit_timer.setInterval(500)
        exit_timer.timeout.connect(lambda: application.quit() if not thread.is_alive() else None)
        exit_timer.start()
        window.show()
        _show_existing(window, channel)
        return application.exec()
    finally:
        channel.close()
        if window:
            window.close()
            window.dispose_pages()
            application.processEvents()
        if controller:
            controller.close()
        elif notifier:
            notifier.close()
        if thread and thread.is_alive():
            server.shutdown()
            thread.join(timeout=3)
        server.server_close()
