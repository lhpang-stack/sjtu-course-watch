"""Native desktop host with an isolated, application-owned school session."""
from __future__ import annotations

import json
import math
import threading
import time

from PySide6.QtCore import QFile, QIODevice, QObject, QTimer, QUrl, Signal, Slot, QCoreApplication, QEvent
from PySide6.QtNetwork import QLocalServer, QLocalSocket, QNetworkProxyFactory
from PySide6.QtGui import QIcon
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineScript, QWebEngineLoadingInfo
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QMainWindow, QTabWidget, QToolBar, QLabel, QMessageBox

from .instance import channel_name, own_runtime
from .launcher import LaunchError
from .native_peer import NativePeer, is_selection_url
from .platform_paths import resource_directory
from .desktop_session import DesktopSession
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


PORTAL_URL = "https://i.sjtu.edu.cn/xtgl/index_initMenu.html?jsdm=xs"
PORTAL_LABELS = {
    "zh-CN": ("学校页面", "关闭此页", "返回助手", "检查选课状态"),
    "zh-TW": ("學校頁面", "關閉此頁", "返回助手", "檢查選課狀態"),
    "en": ("University portal", "Close tab", "Assistant", "Check enrollment"),
}


ALERT_LABELS = {"zh-CN": "查看提醒", "zh-TW": "查看提醒", "en": "View alert"}


def is_login_page(url):
    return (url.scheme() == "https" and url.port(443) == 443 and not url.userInfo()
            and (url.host() == "jaccount.sjtu.edu.cn" or
                 (url.host() == "i.sjtu.edu.cn" and "login" in url.path().lower())))


def school_load_error(info):
    # Never expose redirect URLs, request parameters or server-provided text.
    domains = QWebEngineLoadingInfo.ErrorDomain
    domain, code = info.errorDomain(), info.errorCode()
    if domain == domains.CertificateErrorDomain:
        return "学校网站证书验证失败。请检查系统时间和网络连接后重试。"
    if domain == domains.DnsErrorDomain:
        return "无法解析学校网址。请检查网络或系统代理后重试。"
    if domain == domains.HttpStatusCodeDomain:
        if code in (401, 403):
            return "学校拒绝了访问。请核对登录状态与选课权限。"
        if code == 429:
            return "学校提示访问过于频繁，请稍后重新连接。"
        if 500 <= code <= 599:
            return "学校系统暂不可用，请稍后重新检查。"
    return "学校页面未能打开，请检查网络或系统代理后重新连接。"


class SchoolPage(QWebEnginePage):
    def __init__(self, profile, host, manual=False):
        super().__init__(profile, host)
        self.host = host
        self.manual = manual

    def createWindow(self, window_type):
        # Only login popups from the reader participate in its return flow.
        return self.host.extra_school_view(manual=self.manual, login_run=getattr(self, "login_run", None)).page()


class DashboardPage(QWebEnginePage):
    def __init__(self, profile, host):
        super().__init__(profile, host)
        self.host = host
        self.newWindowRequested.connect(self.open_school_shortcut)

    def open_school_shortcut(self, request):
        # Qt cannot adopt a new window between profiles. Start a clean
        # navigation in the ephemeral school profile instead. Never copy
        # dashboard storage, POST bodies, arbitrary URLs or redirect tokens.
        url = request.requestedUrl().toString()
        if url in (SELECTION_URL, PORTAL_URL):
            self.host.extra_school_view(manual=True).setUrl(QUrl(url))


EXIT_LABELS = {
    "zh-CN": ("退出选课助手？", "继续使用", "退出应用", "退出会停止当前任务并结束学校会话。监测队列会保留。",
              "还有未确认的提醒。退出会停止铃声并关闭提醒。", "登录尚未完成。退出后需要重新登录。"),
    "zh-TW": ("退出選課助手？", "繼續使用", "退出應用程式", "退出會停止目前的工作並結束學校連線。監測佇列會保留。",
              "還有未確認的提醒。退出會停止鈴聲並關閉提醒。", "登入尚未完成。退出後需要重新登入。"),
    "en": ("Quit SJTU Course Watch?", "Keep open", "Quit", "Quitting stops the current task and ends your school session. Your queue will be kept.",
           "An alert is pending. Quitting will silence and close it.", "Sign-in is incomplete. You will need to sign in again."),
}


class DesktopController(DesktopSession):
    def request_window_close(self):
        with self.lock:
            if self.peer is None:
                raise ValueError("窗口已关闭")
            self.peer.send_json({"type": "close_window"})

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
            if locale == 'en':
                return tuple(self.translator.translate([{'text': title}, {'text': message}], locale))
            return title, message
        except (ImportError, OSError, ValueError, RuntimeError):
            return ('SJTU Course Watch', {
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
        self.exit_prompt = None
        from .startup_ui import read_locale
        self.locale = read_locale(runtime)
        self.setWindowTitle("SJTU选课助手")
        self.setWindowIcon(QIcon(str(resource_directory() / 'web/app-icon.png')))
        self.resize(1280, 880)
        self.tabs = QTabWidget(self)
        self.setCentralWidget(self.tabs)
        self.school_toolbar = QToolBar(self)
        self.school_toolbar.setMovable(False)
        self.addToolBar(self.school_toolbar)
        self.assistant_action = self.school_toolbar.addAction("返回助手")
        self.assistant_action.triggered.connect(lambda: self.tabs.setCurrentWidget(self.dashboard))
        self.back_action = self.school_toolbar.addAction("返回")
        self.reload_action = self.school_toolbar.addAction("刷新学校页面")
        self.origin_label = QLabel(self.school_toolbar)
        self.origin_label.setMargin(8)
        self.school_toolbar.addWidget(self.origin_label)
        self.check_action = self.school_toolbar.addAction("检查选课状态")
        self.check_action.triggered.connect(self.check_from_school)
        self.close_tab_action = self.school_toolbar.addAction("关闭此页")
        self.close_tab_action.triggered.connect(lambda: self.close_school_tab(self.tabs.currentWidget()))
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
        self.dashboard_url = QUrl(f"http://127.0.0.1:{port}/")
        self.dashboard_generation = 0
        self.dashboard_ready = False
        self.dashboard_retries = []
        self.dashboard_retry = QTimer(self)
        self.dashboard_retry.setSingleShot(True)
        self.dashboard_retry.timeout.connect(self.reload_dashboard)
        self.recovery_bar = QToolBar(self)
        self.recovery_bar.setMovable(False)
        self.addToolBar(self.recovery_bar)
        self.retry_action = self.recovery_bar.addAction("重新打开助手")
        self.retry_action.triggered.connect(self.retry_dashboard)
        self.recovery_bar.hide()
        self.dashboard.page().renderProcessTerminated.connect(self.dashboard_interrupted)
        self.dashboard.loadStarted.connect(self.dashboard_loading)
        self.dashboard.loadFinished.connect(self.dashboard_loaded)
        self.dashboard.setUrl(self.dashboard_url)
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
        self.tabs.currentChanged.connect(self.open_empty_school)

    def dashboard_loading(self):
        self.dashboard_generation += 1
        self.dashboard_ready = False

    def dashboard_interrupted(self, *_):
        self.dashboard_loading()
        # The local dashboard is independent of the school profile and native scheduler.
        if not self.ui_timer.isActive() or self.dashboard_retry.isActive():
            return
        now = time.monotonic()
        self.dashboard_retries = [stamp for stamp in self.dashboard_retries if now - stamp < 60]
        if len(self.dashboard_retries) < 2:
            self.dashboard_retries.append(now)
            self.dashboard_retry.start(400 * len(self.dashboard_retries))
            return
        self.retry_action.setText({
            "zh-CN": "助手界面加载失败，点击重新打开",
            "zh-TW": "助手介面載入失敗，點擊重新開啟",
            "en": "Dashboard unavailable. Click to reopen",
        }[self.locale])
        self.recovery_bar.show()

    def dashboard_loaded(self, ok):
        if not ok:
            self.dashboard_interrupted()
            return
        # A successful HTML load can still have missing scripts or styles.
        generation = self.dashboard_generation

        def checked(ready):
            if generation != self.dashboard_generation or not self.ui_timer.isActive():
                return
            if ready is not True:
                self.dashboard_interrupted()
                return
            self.dashboard_ready = True
            self.dashboard_retry.stop()
            self.recovery_bar.hide()
            self.sync_shell()

        self.dashboard.page().runJavaScript(
            "!!(globalThis.sjtuDashboardReady && globalThis.SJTUI18n && globalThis.SJTU_MESSAGES?.en"
            " && document.querySelector('link[rel=stylesheet]')?.sheet?.cssRules.length)", checked)

    def retry_dashboard(self):
        self.dashboard_retries.clear()
        self.tabs.setCurrentWidget(self.dashboard)
        self.reload_dashboard()

    def reload_dashboard(self):
        if self.ui_timer.isActive():
            self.dashboard.setUrl(self.dashboard_url)

    def open_empty_school(self, index):
        if self.tabs.widget(index) is self.school and self.school.url().isEmpty() and not self.active:
            self.check_from_school()

    def check_from_school(self):
        with self.controller.lock:
            if (self.controller.activity == "idle" and not self.controller.pending
                    and not self.controller.alarm["active"] and self.controller.compatible):
                try:
                    self.controller.check_session()
                except ValueError:
                    self.tabs.setCurrentWidget(self.dashboard)

    def update_toolbar(self):
        view = self.tabs.currentWidget()
        if view is self.dashboard or not isinstance(view, QWebEngineView):
            return
        with self.controller.lock:
            alarm_active = self.controller.alarm["active"]
            remaining = max(0, math.ceil(self.controller.school_retry_at - self.controller.monotonic()))
            checking = self.controller.activity == "session"
            checking_allowed = (not remaining and self.controller.activity == "idle" and self.controller.compatible
                                and not alarm_active and not self.controller.pending)
            reading = self.controller.activity in {"monitor", "catalog"}
        label = PORTAL_LABELS[self.locale][3]
        if remaining:
            hours, rest = divmod(remaining, 3600)
            minutes, seconds = divmod(rest, 60)
            wait = {"zh-CN": "等待检查", "zh-TW": "等待檢查", "en": "Wait"}[self.locale]
            label = f"{wait} {hours:02}:{minutes:02}:{seconds:02}"
        elif checking:
            label = {"zh-CN": "正在检查…", "zh-TW": "正在檢查…", "en": "Checking…"}[self.locale]
        self.check_action.setText(label)
        self.assistant_action.setText(ALERT_LABELS[self.locale] if alarm_active else PORTAL_LABELS[self.locale][2])
        can_navigate = view is not self.school or not (reading or checking)
        waiting_selection = view is self.school and remaining and is_selection_url(view.url().toString())
        self.back_action.setEnabled(can_navigate and view.history().canGoBack())
        self.reload_action.setEnabled(can_navigate and not waiting_selection)
        self.check_action.setEnabled(checking_allowed and not view.page().isLoading())
        self.close_tab_action.setVisible(view in self.extra_views)

    def sync_shell(self):
        self.update_toolbar()
        if not self.dashboard_ready:
            return
        generation = self.dashboard_generation

        def update(value):
            if generation != self.dashboard_generation:
                return
            if isinstance(value, str):
                try:
                    value = json.loads(value)
                except ValueError:
                    return
            if not isinstance(value, list) or len(value) != 2 or value == self.chrome_state:
                return
            self.chrome_state = value
            locale, dark = value
            self.locale = locale if locale in PORTAL_LABELS else "zh-CN"
            locale = self.locale
            portal, close, _, _ = PORTAL_LABELS[locale]
            self.update_toolbar()
            self.close_tab_action.setText(close)
            from .startup_ui import save_locale
            save_locale(self.controller.runtime, locale)
            labels = {"zh-CN": ["SJTU选课助手", "学校教学信息服务网", "学校登录"],
                      "zh-TW": ["SJTU選課助手", "學校教學資訊服務網", "學校登入"],
                      "en": ["SJTU Course Watch", "School enrollment", "School sign-in"]}.get(locale, ["SJTU Course Watch", "School enrollment", "School sign-in"])
            self.setWindowTitle(labels[0])
            for index in range(self.tabs.count()):
                page = self.tabs.widget(index).page()
                self.tabs.setTabText(index, portal if getattr(page, "manual", False) else labels[min(index, 2)])
            toolbar_labels = {"zh-CN": ["返回", "刷新学校页面"], "zh-TW": ["返回", "重新整理學校頁面"],
                "en": ["Back", "Reload school page"]}[locale]
            self.back_action.setText(toolbar_labels[0])
            self.reload_action.setText(toolbar_labels[1])
            background, surface, text, muted, border = ("#141922", "#202936", "#edf3ff", "#adbbcf", "#364356") if dark else ("#f5f7fb", "#ffffff", "#202b3e", "#68778e", "#dbe2ed")
            self.setStyleSheet(f"QMainWindow, QTabWidget {{background:{background};}} QToolBar {{background:{surface};color:{text};border:0;border-bottom:1px solid {border};padding:6px;}} QToolButton {{color:{text};padding:6px 12px;}} QLabel {{color:{muted};}} QTabWidget::pane {{border:0;}} QTabBar::tab {{background:{background};color:{muted};padding:12px 22px;border:0;border-bottom:2px solid transparent;}} QTabBar::tab:selected {{background:{surface};color:{text};border-bottom-color:#718cbd;}} QTabBar::tab:hover {{color:{text};}}")
        self.dashboard.page().runJavaScript("JSON.stringify([globalThis.SJTUI18n?.locale()||'zh-CN',!!document.body?.classList.contains('darkTheme')])", update)

    def show_school_origin(self, *args):
        view = self.tabs.currentWidget()
        self.school_toolbar.setVisible(view is not self.dashboard)
        if view is not self.dashboard and isinstance(view, QWebEngineView):
            self.update_toolbar()
            url = view.url()
            # Authentication query strings are never displayed or logged.
            origin = url.scheme() + "://" + url.host() if url.host() else "—"
            self.origin_label.setText(origin)

    def extra_school_view(self, manual, login_run=None):
        view = QWebEngineView(self)
        page = SchoolPage(self.school_profile, self, manual=manual)
        if not manual:
            page.login_run = login_run or self.controller.session_run_id
        view.setPage(page)
        view.urlChanged.connect(self.show_school_origin)
        self.extra_views.append(view)
        label = PORTAL_LABELS[self.locale][0] if manual else {
            "zh-CN": "学校登录", "zh-TW": "學校登入",
            "en": "School sign-in"}[self.locale]
        self.tabs.addTab(view, label)
        self.tabs.setCurrentWidget(view)
        page.windowCloseRequested.connect(lambda: self.close_school_tab(view))
        if manual:
            page.login_pending = False
            view.urlChanged.connect(lambda url: self.manual_navigation(view, url))
        else:
            page.loadFinished.connect(lambda ok: self.login_popup_loaded(view, ok))
        return view

    def manual_navigation(self, view, url):
        if view not in self.extra_views or not view.page().manual:
            return
        page = view.page()
        if is_login_page(url):
            page.login_pending = True
            message = "学校页面要求登录。完成认证后请重新检查选课状态。"
        elif (page.login_pending and url.scheme() == "https" and url.host() == "i.sjtu.edu.cn"
              and url.port(443) == 443 and not url.userInfo()):
            # A check started in another tab while sign-in was open may describe
            # the previous account. A return URL is not proof of the new one.
            page.login_pending = False
            message = "学校登录页面已返回，请重新检查选课状态并核对账号。"
        else:
            return
        with self.controller.lock:
            if (self.controller.activity in {"monitor", "catalog", "session"}
                    or self.controller.session["status"] == "valid"):
                self.controller.school_interrupted(message)

    def close_school_tab(self, view):
        if view not in self.extra_views:
            return
        if self.tabs.currentWidget() is view:
            self.tabs.setCurrentWidget(self.dashboard if view.page().manual else self.school)
        self.extra_views.remove(view)
        self.tabs.removeTab(self.tabs.indexOf(view))
        view.page().deleteLater()
        view.deleteLater()

    def login_popup_loaded(self, view, ok):
        if (not ok or not self.follow_login or view not in self.extra_views or view.page().manual
                or view.page().login_run != self.controller.session_run_id):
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
        self.close_school_tab(view)

    def school_back(self):
        view = self.tabs.currentWidget()
        if view is not self.dashboard and isinstance(view, QWebEngineView):
            if view is self.school:
                if self.controller.activity in {"monitor", "catalog", "session"}:
                    return
                self.follow_login = False
                self.controller.stop()
            view.back()

    def school_reload(self):
        view = self.tabs.currentWidget()
        if view is not self.dashboard and isinstance(view, QWebEngineView):
            if view is self.school and self.controller.activity in {"monitor", "catalog", "session"}:
                return
            if view is self.school and is_selection_url(view.url().toString()):
                with self.controller.lock:
                    if self.controller.activity == "idle" and not self.controller.alarm["active"]:
                        self.check_from_school()
                        return
            if view is self.school and self.controller.session["status"] != "awaiting_login":
                self.controller.stop()
            view.reload()

    @Slot(dict)
    def dispatch(self, message):
        if message["type"] == "ping":
            self.controller.heartbeat(self.peer)
        elif message["type"] == "open_selection":
            with self.controller.lock:
                if (self.controller.alarm["active"] or self.controller.activity != "idle"
                        or message["eventId"] != self.controller.alarm.get("eventId")):
                    return
            self.extra_school_view(manual=True).setUrl(QUrl(SELECTION_URL))
        elif message["type"] == "close_window":
            self.close()
        elif message["type"] == "focus_login":
            with self.controller.lock:
                if (message["run"] != self.controller.session_run_id or not self.follow_login
                        or self.controller.session["status"] != "awaiting_login"):
                    return
            # Focus an existing tab without reloading a QR code or in-progress form.
            for view in reversed(self.extra_views):
                if (not view.page().manual and view.page().login_run == message["run"]
                        and is_login_page(view.url())):
                    self.tabs.setCurrentWidget(view)
                    return
            self.tabs.setCurrentWidget(self.school)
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
        checking = self.controller.activity == "session" or self.controller.session["status"] == "awaiting_login"
        self.waiting_navigation = False
        self.school_failed = True
        self.follow_login = False
        self.ready_timer.stop()
        self.active = None
        self.controller.school_interrupted(message)
        if checking and self.tabs.currentWidget() is self.school:
            self.tabs.setCurrentWidget(self.dashboard)

    def school_navigating(self):
        # A user navigation replaces the document that supplied the last
        # context. Never keep showing a verified identity from a previous page.
        with self.controller.lock:
            if self.controller.activity in {"monitor", "catalog"}:
                self.controller.school_interrupted("查询页面已切换。请重新连接学校并核对监测队列。")
            if (self.controller.activity == "idle"
                    and self.controller.session["status"] in {"valid", "outside_period"}):
                self.controller.session.update(status="unknown", contextKey=None,
                    message="请先连接学校，确认当前选课阶段。")
                self.controller.observations.clear()

    def school_loading(self, information):
        # Aborted navigations are normal during school login redirects.
        if (information.status() == QWebEngineLoadingInfo.LoadStatus.LoadFailedStatus
                and information.errorCode() != -3):
            # Cancellation or a previous failure may have already retired this load.
            with self.controller.lock:
                if (self.controller.activity == "idle" and not self.follow_login
                        and self.controller.session["status"] in {"unknown", "connection_error"}):
                    return
                self.fail_school_query(school_load_error(information))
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
                    if (is_login_page(url) and not self.school.page().isLoading()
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

    def exit_context(self):
        c = self.controller
        if c.alarm["active"]:
            return ("alert", c.alarm.get("eventId"), c.alarm.get("at"), c.alarm["kind"])
        if c.session["status"] == "awaiting_login" or c.activity == "session":
            return ("login", c.session_run_id)
        if c.running or c.activity in {"monitor", "catalog"}:
            return (c.activity, c.monitor_run_id, getattr(c, "catalog_run_id", None))
        return None

    def closeEvent(self, event):
        if self.exit_prompt is not None:
            event.ignore()
            self.exit_prompt.raise_()
            return
        with self.controller.lock:
            context = self.exit_context()
        if context:
            title, keep, quit_label, work, alert, login = EXIT_LABELS[self.locale]
            prompt = QMessageBox(self)
            self.exit_prompt = prompt
            prompt.setWindowTitle(self.windowTitle())
            prompt.setText(title)
            prompt.setInformativeText({"alert": alert, "login": login}.get(context[0], work))
            cancel = prompt.addButton(keep, QMessageBox.ButtonRole.RejectRole)
            leave = prompt.addButton(quit_label, QMessageBox.ButtonRole.DestructiveRole)
            prompt.setDefaultButton(cancel)
            prompt.setEscapeButton(cancel)
            try:
                # Keep the scheduler and the Qt reader running during the decision.
                prompt.exec()
                if prompt.clickedButton() != leave:
                    event.ignore()
                    return
            finally:
                self.exit_prompt = None
                prompt.deleteLater()
        with self.controller.lock:
            # A late alert or new task needs its own explicit decision.
            if self.exit_context() not in (None, context):
                event.ignore()
                self.tabs.setCurrentWidget(self.dashboard)
                return
            self.ready_timer.stop()
            self.heartbeat.stop()
            self.ui_timer.stop()
            self.dashboard_retry.stop()
            self.controller.stop()
            self.controller.disconnect(self.peer)
            self.peer.close()
            event.accept()

    def dispose_pages(self):
        self.dashboard_loading()
        self.ui_timer.stop()
        self.dashboard_retry.stop()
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
