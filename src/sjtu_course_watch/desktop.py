"""Native desktop host with an isolated, application-owned school session."""
from __future__ import annotations

import ctypes
import hashlib
import re
import json
import math
import os
import threading
import sys
import time

from PySide6.QtCore import QFile, QIODevice, QObject, QTimer, QUrl, Signal, Slot, QCoreApplication, QEvent
from PySide6.QtNetwork import QLocalServer, QLocalSocket, QNetworkProxyFactory
from PySide6.QtGui import QIcon, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QSizePolicy, QTabBar, QGridLayout, QWidget
from PySide6.QtCore import Qt, QSize, QVariantAnimation, QEasingCurve
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineScript, QWebEngineLoadingInfo, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QMainWindow, QTabWidget, QToolBar, QToolButton, QLabel, QMessageBox, QProgressBar, QSystemTrayIcon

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
            message = envelope["message"]
            if not isinstance(message, dict):
                raise ValueError("invalid school message")
            if message.get("type") == "sample_result" and self.host.home_identity:
                run, identity = self.host.home_identity
                if run == self.host.controller.session_run_id and not message.get("identity"):
                    message["identity"] = identity
                if self.host.controller.pending and message.get("id") == self.host.controller.pending["id"]:
                    self.host.home_identity = None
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
    "zh-CN": ("教学信息服务网", "关闭此页", "返回助手", "检查选课状态"),
    "zh-TW": ("教學資訊服務網", "關閉此頁", "返回助手", "檢查選課狀態"),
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


class ToolMotion(QObject):
    """Animate toolbar glyphs without moving their clickable areas."""
    def __init__(self, button, name):
        super().__init__(button)
        self.button, self.name = button, name
        self.motion = QVariantAnimation(self)
        self.motion.setDuration(180)
        self.motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.motion.valueChanged.connect(self.draw)
        self.position = 0.0
        self.source = None
        button.installEventFilter(self)

    def set_icon(self, icon):
        self.source = icon.pixmap(QSize(54, 54))
        self.draw(self.position)

    def draw(self, position):
        if self.source is None:
            return
        from PySide6.QtGui import QPainter, QPixmap
        self.position = position
        canvas = QPixmap(66, 66)
        canvas.fill(Qt.GlobalColor.transparent)
        painter = QPainter(canvas)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.translate(33, 33)
        if self.name == "back":
            painter.translate(-4.5 * position, 0)
        elif self.name == "refresh":
            painter.rotate(90 * position)
        else:
            painter.scale(1 + .1 * position, 1 + .1 * position)
        painter.drawPixmap(-27, -27, self.source)
        painter.end()
        canvas.setDevicePixelRatio(3)
        self.button.setIcon(QIcon(canvas))

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind in (QEvent.Type.Enter, QEvent.Type.Leave, QEvent.Type.MouseButtonPress,
                    QEvent.Type.MouseButtonRelease, QEvent.Type.EnabledChange):
            target = 1.0 if obj.isEnabled() and obj.underMouse() and kind != QEvent.Type.Leave else 0.0
            if kind == QEvent.Type.MouseButtonPress:
                target = 2.0 if self.name == "refresh" else -.6
            self.motion.stop()
            self.motion.setStartValue(self.position)
            self.motion.setEndValue(target)
            self.motion.start()
        return False


class TabPill(QFrame):
    """Self-contained browser-style pill tab with tightly coupled close button."""
    clicked = Signal()
    closed = Signal()

    def __init__(self, label, icon, closable=False, parent=None):
        super().__init__(parent)
        self.setObjectName("tabPill")
        self.setProperty("active", False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(32)
        row = QHBoxLayout(self)
        row.setContentsMargins(11, 0, 6 if closable else 12, 0)
        row.setSpacing(6)
        self.icon_label = QLabel(self)
        self.icon_label.setFixedSize(16, 16)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_label.setPixmap(icon.pixmap(QSize(16, 16)))
        self.icon_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(self.icon_label)
        self.text_label = QLabel(label, self)
        self.text_label.setObjectName("tabPillText")
        self.text_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(self.text_label)
        self.close_button = None
        if closable:
            btn = QToolButton(self)
            btn.setObjectName("tabCloseBtn")
            btn.setFixedSize(18, 18)
            btn.setIconSize(QSize(10, 10))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(self.closed.emit)
            row.addWidget(btn)
            self.close_button = btn

    def text(self):
        return self.text_label.text()

    def set_text(self, text):
        self.text_label.setText(text)

    def set_icon(self, icon):
        self.icon_label.setPixmap(icon.pixmap(QSize(16, 16)))

    def set_active(self, active):
        if bool(self.property("active")) == bool(active):
            return
        self.setProperty("active", bool(active))
        self.style().unpolish(self)
        self.style().polish(self)
        self.text_label.style().unpolish(self.text_label)
        self.text_label.style().polish(self.text_label)
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class SchoolPage(QWebEnginePage):
    def __init__(self, profile, host, manual=False):
        super().__init__(profile, host)
        self.host = host
        self.manual = manual

    def createWindow(self, window_type):
        # Only login popups from the reader participate in its return flow.
        view = self.host.extra_school_view(manual=self.manual, login_run=getattr(self, "login_run", None))
        view.opener_view = next((v for v in self.host.extra_views if v.page() is self), None)
        return view.page()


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
            self.host.open_official(url)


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


def _apply_windows_titlebar_theme(window, dark):
    """Sync the native Win32 title bar with the active Light/Dark theme."""
    if sys.platform != "win32":
        return False
    try:
        hwnd = int(window.winId())
        dwmapi = ctypes.windll.dwmapi
        value = ctypes.c_int(1 if dark else 0)
        for attribute in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (Win11/20H1+, Win10 1809+)
            if dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), attribute, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                return True
    except (AttributeError, OSError, ValueError):
        return False
    return False


def _desktop_font_families():
    if sys.platform == "win32":
        return ["Segoe UI Variable", "Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC"]
    return [".AppleSystemUIFont", "PingFang SC", "SF Pro Text", "Hiragino Sans GB", "Microsoft YaHei", "Segoe UI"]


def _desktop_font_css():
    families = _desktop_font_families()
    return ",".join(f'"{name}"' for name in families) + ",sans-serif"


def _shortcut_label(key):
    return f"⌘{key}" if sys.platform == "darwin" else f"Ctrl+{key}"


def _school_cookie_file_exists(runtime):
    if not runtime:
        return False
    school_dir = runtime / "webview/school"
    return (school_dir / "Cookies").is_file() or (school_dir / "Network/Cookies").is_file()


class DesktopWindow(QMainWindow):
    notification_requested = Signal(str, str)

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
        self.home_identity = None
        self.portal_redirected = False
        self.wait_started = 0
        self.extra_views = []
        self.exit_prompt = None
        from .startup_ui import read_locale
        self.locale = read_locale(runtime)
        self.setWindowTitle("SJTU选课助手")
        self.setWindowIcon(QIcon(str(resource_directory() / 'web/app-icon.png')))
        self.setMinimumSize(900, 620)
        self.resize(1280, 880)
        self.tabs = QTabWidget(self)
        font = QFont()
        font.setFamilies(_desktop_font_families())
        font.setPixelSize(14)
        self.setFont(font)
        self.tabs.tabBar().hide()
        self.setCentralWidget(self.tabs)
        # Keep the portal tools beside the tabs only when both fit.
        strip = QWidget(self)
        strip.setObjectName("workspace")
        strip.setFixedHeight(56)
        self.workspace_strip = strip
        self.tools_below_tabs = False
        layout = QGridLayout(strip)
        self.workspace_layout = layout
        layout.setContentsMargins(16, 0, 16, 2)
        layout.setHorizontalSpacing(12)
        layout.setVerticalSpacing(0)
        self.tab_track = QWidget(strip)
        self.tab_track.setObjectName("tabTrack")
        self.tab_track.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.tab_track_layout = QHBoxLayout(self.tab_track)
        self.tab_track_layout.setContentsMargins(3, 3, 3, 3)
        self.tab_track_layout.setSpacing(3)
        self.tab_pills = {}
        self.tabs.currentChanged.connect(self.sync_tab_pills)
        layout.addWidget(self.tab_track, 0, 0)
        layout.setColumnStretch(1, 1)
        self.load_bar = QProgressBar(strip)
        self.load_bar.setObjectName("schoolLoadBar")
        self.load_bar.setRange(0, 100)
        self.load_bar.setValue(0)
        self.load_bar.setTextVisible(False)
        self.load_bar.setFixedHeight(2)
        self.load_bar.hide()
        layout.addWidget(self.load_bar, 2, 0, 1, 3)
        self.school_toolbar = QToolBar(strip)
        self.school_toolbar.setMovable(False)
        self.school_toolbar.setObjectName("schoolBar")
        self.school_toolbar.setIconSize(QSize(18,18))
        self.school_toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        layout.addWidget(self.school_toolbar, 0, 2)
        self.setMenuWidget(strip)
        self.assistant_action = self.school_toolbar.addAction("返回助手")
        self.assistant_action.triggered.connect(lambda: self.tabs.setCurrentWidget(self.dashboard))
        self.back_action = self.school_toolbar.addAction("返回")
        self.reload_action = self.school_toolbar.addAction("刷新学校页面")
        self.origin_label = QLabel(self.school_toolbar)
        self.origin_label.setMargin(0)
        self.origin_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.origin_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.origin_label.setMinimumWidth(96)
        self.school_toolbar.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.origin_action = self.school_toolbar.insertWidget(self.back_action, self.origin_label)
        self.check_action = self.school_toolbar.addAction("检查选课状态")
        self.check_action.triggered.connect(self.check_from_school)
        self.tabs.currentChanged.connect(self.clear_review)
        self.back_action.triggered.connect(self.school_back)
        self.reload_action.triggered.connect(self.school_reload)
        self.tabs.currentChanged.connect(self.show_school_origin)
        self.school_toolbar.hide()
        self.origin_label.setObjectName("origin")
        self.school_toolbar.widgetForAction(self.check_action).setObjectName("checkPortal")
        alert_button = self.school_toolbar.widgetForAction(self.assistant_action)
        alert_button.setObjectName("viewAlert")
        alert_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.assistant_action.setVisible(False)
        self.tool_motion = {}
        for action, name in ((self.back_action, "back"), (self.reload_action, "refresh")):
            button = self.school_toolbar.widgetForAction(action)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFixedSize(30, 30)
            button.setIconSize(QSize(20, 20))
            self.tool_motion[action] = ToolMotion(button, name)
        self.school_toolbar.widgetForAction(self.check_action).setCursor(Qt.CursorShape.PointingHandCursor)
        self.ui_profile = QWebEngineProfile("assistant-ui", self)
        self.ui_profile.setPersistentStoragePath(str(runtime / "webview/ui"))
        self.ui_profile.setCachePath(str(runtime / "webview/cache"))
        self.ui_profile.setHttpCacheMaximumSize(64 * 1024 * 1024)
        self.ui_profile.settings().setAttribute(QWebEngineSettings.WebAttribute.ScrollAnimatorEnabled, True)
        self.ui_profile.settings().setAttribute(QWebEngineSettings.WebAttribute.Accelerated2dCanvasEnabled, True)
        self.dashboard = QWebEngineView(self)
        self.dashboard.setPage(DashboardPage(self.ui_profile, self))
        self.tabs.addTab(self.dashboard, "SJTU选课助手")
        self.dashboard_url = QUrl(f"http://127.0.0.1:{port}/")
        self.dashboard_generation = 0
        self.dashboard_ready = False
        self.startup_reconnected = False
        self.login_debounce_gen = 0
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
        self.school_profile = QWebEngineProfile("school-session", self)
        # Keep school cookies in the app-private 0o700 runtime directory, isolated from
        # system browsers, so jAccount SSO and enrollment sessions survive restarts.
        school_storage = runtime / "webview/school"
        school_storage.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.school_profile.setPersistentStoragePath(str(school_storage))
        self.school_profile.setCachePath(str(runtime / "webview/school-cache"))
        self.school_profile.setHttpCacheMaximumSize(128 * 1024 * 1024)
        self.school_profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.AllowPersistentCookies)
        self.school_profile.settings().setAttribute(QWebEngineSettings.WebAttribute.ScrollAnimatorEnabled, True)
        self.school_profile.settings().setAttribute(QWebEngineSettings.WebAttribute.Accelerated2dCanvasEnabled, True)
        typography = QWebEngineScript()
        typography.setName("portal-typography")
        typography.setWorldId(WORLD)
        typography.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)
        typography.setRunsOnSubFrames(True)
        typography.setSourceCode(r"""
        if(location.protocol==='https:' && location.hostname.endsWith('.sjtu.edu.cn')){
          const style=document.createElement('style');
          style.textContent='body,button,input,textarea,select,td,th,p,label,h1,h2,h3,h4,h5,h6,a:where(:not([class*="icon"],[class*="fa-"])),div:where(:not([class*="icon"],[class*="fa-"])),span:where(:not([class*="icon"],[class*="fa-"])){font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text","PingFang SC","Microsoft YaHei",sans-serif!important}';
          // Frame a plain closed-period notice only. Forms and QR pages keep their layout.
          const body=document.body;
          if(location.origin==='https://i.sjtu.edu.cn' && location.pathname==='/xsxk/zzxkyzb_cxZzxkYzbIndex.html'
             && body && body.innerText.length<200 && /当前不属于选课阶段/.test(body.innerText)
             && !body.querySelector('iframe,img,canvas,button,input:not([type=hidden]),a,select,textarea')){
            style.textContent+='html{min-height:100%;background:linear-gradient(145deg,#e3e8f1,#f2f4f7)}'
              +'body:not(:has(iframe,img,canvas,button,input:not([type=hidden]),a,select,textarea)){box-sizing:border-box;'
              +'width:min(90%,720px);height:fit-content!important;min-height:0!important;display:flow-root;margin:12vh auto;padding:clamp(22px,5vw,56px);background:#fff;color:#162b48;'
              +'border:1px solid #d3d9e4;border-top:4px solid #0b3571;border-radius:16px;box-shadow:0 16px 46px #13294812;font-size:18px;line-height:2}';
          }
          document.head?.append(style);
        }""")
        self.school_profile.scripts().insert(typography)
        self.school = QWebEngineView(self)
        self.school.setPage(SchoolPage(self.school_profile, self))
        self.school.urlChanged.connect(self.show_school_origin)
        self.track_school_load(self.school)
        self.school.loadStarted.connect(self.school_navigating)
        self.school.page().loadingChanged.connect(self.school_loading)
        self.school.page().renderProcessTerminated.connect(self.school_crashed)
        self.tabs.addTab(self.school, "自主选课")
        self.chrome_state = None
        self._add_tab_pill(self.dashboard, "SJTU选课助手", "desk", closable=False)
        self._add_tab_pill(self.school, "自主选课", "school", closable=False)
        self.decorate_navigation(False)
        self.sync_tab_pills()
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
        # Gentle read-only keepalive prevents i.sjtu.edu.cn Tomcat session expiry
        # while the student is browsing courses or editing the queue.
        self.keepalive_timer = QTimer(self)
        self.keepalive_timer.setInterval(300000)
        self.keepalive_timer.timeout.connect(self.keep_school_session_alive)
        self.keepalive_timer.start()
        self.chrome_state = None
        self.shell_ticks = 0
        self.ui_timer = QTimer(self)
        self.ui_timer.setInterval(750)
        self.ui_timer.timeout.connect(self.sync_shell)
        self.ui_timer.start()
        self.peer.connect()
        self.tray_icon = None
        self.notification_requested.connect(self._show_tray_notification)
        if QSystemTrayIcon.isSystemTrayAvailable() and QSystemTrayIcon.supportsMessages():
            self.tray_icon = QSystemTrayIcon(self.windowIcon(), self)
            self.tray_icon.setToolTip("SJTU选课助手")
            self.tray_icon.messageClicked.connect(self.on_notification_clicked)
            self.tray_icon.activated.connect(self._on_tray_activated)
            self.tray_icon.show()
            if isinstance(controller.notifier, NativeAlarm):
                controller.notifier.desktop_notifier = self.request_desktop_notification
        self.tabs.currentChanged.connect(self.open_empty_school)
        if sys.platform in {"darwin", "win32"}:
            # Qt maps ControlModifier to Command on macOS and Ctrl on Windows.
            # Avoid overriding editing commands or passing shortcuts into the school document.
            for sequence, route in (("Ctrl+1", 0), ("Ctrl+2", 1), ("Ctrl+W", -1)):
                shortcut = QShortcut(QKeySequence(sequence), self)
                shortcut.setAutoRepeat(False)
                shortcut.activated.connect(lambda index=route: self.workspace_shortcut(index))

    def wake_window(self):
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()

    def request_desktop_notification(self, title, message):
        if self.tray_icon is None or not self.tray_icon.isVisible():
            return False
        self.notification_requested.emit(title[:200], message[:500])
        return True

    @Slot(str, str)
    def _show_tray_notification(self, title, message):
        if self.tray_icon is not None and self.tray_icon.isVisible():
            self.tray_icon.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 10000)

    @Slot()
    def on_notification_clicked(self):
        self.wake_window()
        outcome = self.controller.handle_notification_click()
        if outcome != "opened_selection":
            self.tabs.setCurrentWidget(self.dashboard)

    @Slot(QSystemTrayIcon.ActivationReason)
    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.wake_window()

    def workspace_shortcut(self, index):
        if self.exit_prompt is not None or QApplication.activeModalWidget():
            return
        view = self.tabs.currentWidget()
        if index == -1:
            # The two permanent pages, authentication windows and a form that
            # is still waiting for a server response must not be closed.
            if (view in self.extra_views and getattr(view.page(), "manual", False)
                    and not view.page().isLoading() and not is_login_page(view.url())
                    and not getattr(view.page(), "login_pending", False)
                    and not self.controller.alarm["active"]):
                self.close_school_tab(view)
                self.dashboard.setFocus()
            return
        if index == 1:
            if self.controller.alarm["active"]:
                return
            # Prefer an existing sign-in popup or a manual course form.
            for candidate in reversed(self.extra_views):
                if is_login_page(candidate.url()):
                    self.tabs.setCurrentWidget(candidate)
                    candidate.setFocus()
                    return
            for candidate in reversed(self.extra_views):
                if getattr(candidate.page(), "manual", False) and is_selection_url(candidate.url().toString()):
                    self.tabs.setCurrentWidget(candidate)
                    candidate.setFocus()
                    return
        self.select_workspace(index)
        self.tabs.currentWidget().setFocus()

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
            if not self.startup_reconnected:
                self.startup_reconnected = True
                QTimer.singleShot(250, self.try_startup_reconnect)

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

    def track_school_load(self, view):
        def progress(percent):
            if view is self.tabs.currentWidget():
                if 0 < percent < 100:
                    self.load_bar.setValue(percent)
                    self.load_bar.show()
                    url = view.url()
                    host = url.host()
                    if host:
                        prefix = "🔒 " if url.scheme() == "https" else ""
                        self.origin_label.setText(f"{prefix}{host}  ·  {percent}%")
                else:
                    self.load_bar.hide()

        def finished(ok):
            if view is not self.tabs.currentWidget():
                return
            self.load_bar.hide()
            self.show_school_origin()
            if not ok:
                self.origin_label.setText({"zh-CN":"加载失败", "zh-TW":"載入失敗", "en":"Load failed"}[self.locale])

        view.loadProgress.connect(progress)
        view.loadFinished.connect(finished)

    def select_workspace(self, index):
        # Never turn the document being read into a manual form mid-query.
        if (index == 1 and self.tabs.currentIndex() != index
                and (self.controller.activity in {"catalog", "monitor"} or
                     (self.controller.session["status"] == "valid" and self.controller.activity == "idle") or
                     any(getattr(v.page(), "manual", False) and is_selection_url(v.url().toString())
                         for v in self.extra_views))):
            self.open_official(SELECTION_URL)
            self.sync_tab_pills()
            return
        self.tabs.setCurrentIndex(index)
        self.sync_tab_pills()

    def _add_tab_pill(self, view, label, icon_name, closable=False):
        dark = bool(getattr(self, "chrome_state", None) and self.chrome_state[1])
        pill = TabPill(label, self.nav_icon(icon_name, dark), closable=closable, parent=self.tab_track)
        if closable and pill.close_button is not None:
            close_label = PORTAL_LABELS[self.locale][1]
            pill.close_button.setIcon(self.nav_icon("close", dark))
            pill.close_button.setToolTip(f"{close_label}   {_shortcut_label('W')}" if sys.platform in {"darwin", "win32"} else close_label)
            pill.closed.connect(lambda target=view: self.close_school_tab(target))
        pill.clicked.connect(lambda target=view: self.select_workspace(self.tabs.indexOf(target)))
        self.tab_pills[view] = pill
        self.tab_track_layout.addWidget(pill)
        return pill

    def sync_tab_pills(self, *_):
        current = self.tabs.currentWidget()
        for view, pill in self.tab_pills.items():
            pill.set_active(view is current)

    def open_official(self, url):
        if url not in (SELECTION_URL, PORTAL_URL):
            return
        # Switching to an existing form preserves unfinished user actions.
        for view in self.extra_views:
            if not getattr(view.page(), "manual", False):
                continue
            current = view.url().toString()
            home = (url == PORTAL_URL and view.url().scheme() == "https"
                    and view.url().host() == "i.sjtu.edu.cn" and view.url().port(443) == 443
                    and not view.url().userInfo() and view.url().path() == QUrl(PORTAL_URL).path())
            if home or current == url or (url == SELECTION_URL and is_selection_url(current)):
                self.tabs.setCurrentWidget(view)
                return
        view = self.extra_school_view(manual=True)
        view.setUrl(QUrl(url))

    def verify_official(self):
        # Fresh GET of the official page, never replay a form POST or infer
        # enrollment from the local timetable, availability, or a click.
        view = self.tabs.currentWidget()
        if (view not in self.extra_views or not getattr(view.page(), "manual", False) or view.page().isLoading()
                or not is_selection_url(view.url().toString())
                or self.controller.school_retry_at > self.controller.monotonic()):
            return
        view.review_generation = view.home_generation + 1
        view.setUrl(QUrl(SELECTION_URL))

    def clear_review(self, *args):
        message = getattr(self, "review_bar_message", None)
        if message and self.statusBar().currentMessage() == message:
            self.statusBar().clearMessage()
        self.review_bar_message = None

    def review_loaded(self, view, ok):
        if view not in self.extra_views or view.review_generation != view.home_generation:
            return
        view.review_generation = None
        generation = view.home_generation
        if not ok or not is_selection_url(view.url().toString()):
            return

        def current():
            return (view in self.extra_views and self.tabs.currentWidget() is view
                    and view.home_generation == generation and not view.page().isLoading()
                    and is_selection_url(view.url().toString()))

        def inspect(attempt=0):
            if not current():
                return
            # Only read rendered totals. Never click a school control or collect
            # student data. A trial selection is not a confirmed enrollment.
            view.page().runJavaScript(r"""
                (() => {
                    const read = id => document.getElementById(id)?.textContent.trim() || "";
                    const n = read("yxkcs"), credits = read("yxxfs");
                    const rows = document.querySelectorAll(':is(#choosedBox, .choosedBox) [id^="right_"]:not([id^="right_ul_"])');
                    if (!/^\d{1,3}$/.test(n) || !/^\d{1,3}(?:\.\d{1,2})?$/.test(credits)
                        || !read("xkxn") || !read("xkxq") || !rows.length || rows.length !== Number(n))
                        return "";
                    return n + "|" + credits;
                })()
            """, WORLD, lambda value: report(value, attempt))

        def report(value, attempt):
            if not current():
                return
            if not value and attempt < 5:
                QTimer.singleShot(250 * (attempt + 1), lambda: inspect(attempt + 1))
                return
            if value:
                n, credits = value.split("|")
                messages = {"zh-CN": f"官网已选 {n} 门，{credits} 学分。请查看右侧选课信息确认结果。",
                            "zh-TW": f"官網已選 {n} 門，{credits} 學分。請查看右側選課資訊確認結果。",
                            "en": f"Portal selections: {n}    Credits: {credits}    Check results in the right panel."}
            else:
                messages = {"zh-CN": "未核实清单，请查看右侧选课信息。",
                            "zh-TW": "未核實清單，請查看右側選課資訊。",
                            "en": "List unverified. Check the selection panel on the right."}
            bar = self.statusBar()
            if not bar.property("autoHide"):
                bar.setProperty("autoHide", True)
                bar.setSizeGripEnabled(False)
                bar.messageChanged.connect(lambda message: bar.setVisible(bool(message)))

            bar.show()
            bar.showMessage(messages[self.locale], 8000)
            self.review_bar_message = messages[self.locale]

        inspect()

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
        self.assistant_action.setVisible(alarm_active)
        self.assistant_action.setText(ALERT_LABELS[self.locale] if alarm_active else PORTAL_LABELS[self.locale][2])
        can_navigate = view is not self.school or not (reading or checking)
        primary_selection = view is self.school and is_selection_url(view.url().toString())
        self.back_action.setEnabled(can_navigate and not view.page().isLoading() and view.history().canGoBack())
        self.reload_action.setEnabled(can_navigate and not (primary_selection and remaining))
        self.check_action.setEnabled(checking_allowed and not view.page().isLoading())
        manual_selection = view in self.extra_views and getattr(view.page(), "manual", False) and is_selection_url(view.url().toString())
        self.reload_action.setVisible(not (manual_selection or primary_selection))
        self.check_action.setVisible(not manual_selection)
        if view.page().isLoading():
            self.reload_action.setEnabled(False)
        for extra_view, pill in list(getattr(self, "tab_pills", {}).items()):
            if pill.close_button is not None:
                pill.close_button.setEnabled(not extra_view.page().isLoading())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "school_toolbar"):
            self.layout_workspace()

    def layout_workspace(self):
        # Keep the complete origin visible and reserve space for a pending
        # alert, without moving controls under the cursor when an alert arrives.
        narrow = self.width() < (1080 if self.locale == "en" else 940)
        below = narrow and self.tabs.currentWidget() is not self.dashboard
        if below == self.tools_below_tabs:
            return
        self.tools_below_tabs = below
        self.workspace_layout.removeWidget(self.school_toolbar)
        if below:
            self.workspace_layout.addWidget(self.school_toolbar, 1, 0, 1, 3)
        else:
            self.workspace_layout.addWidget(self.school_toolbar, 0, 2)
        self.workspace_strip.setFixedHeight(102 if below else 56)
        self.workspace_strip.updateGeometry()

    def sync_shell(self):
        self.update_toolbar()
        self.shell_ticks = getattr(self, "shell_ticks", 0) + 1
        if self.shell_ticks % 2 == 1:
            self.sync_theme()

    def decorate_navigation(self, dark):
        current = self.tabs.currentWidget()
        for view, pill in self.tab_pills.items():
            name = "desk" if view is self.dashboard else "school"
            pill.set_icon(self.nav_icon(name, dark, active=(view is current)))
            if pill.close_button is not None:
                pill.close_button.setIcon(self.nav_icon("close", dark, active=(view is current)))
        for action, name in ((self.back_action, "back"), (self.reload_action, "refresh")):
            icon = self.nav_icon(name, dark)
            action.setIcon(icon)
            self.tool_motion[action].set_icon(icon)

    @staticmethod
    def nav_icon(name, dark, active=True):
        from PySide6.QtSvg import QSvgRenderer
        from PySide6.QtGui import QPixmap, QPainter
        path = resource_directory() / "web" / ("nav-" + name + ".svg")
        if dark:
            color = b"#dceaff" if active else b"#8fa6c6"
        else:
            color = b"#0f3366" if active else b"#5b708c"
        svg = path.read_bytes().replace(b"currentColor", color)
        image = QPixmap(54, 54)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        QSvgRenderer(svg).render(painter)
        painter.end()
        image.setDevicePixelRatio(3)
        return QIcon(image)

    def sync_theme(self):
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
            if not isinstance(value, list) or len(value) < 2:
                return
            locale, dark = value[0], value[1]
            state_key = [locale, dark]
            if state_key == self.chrome_state:
                return
            self.chrome_state = state_key
            self.locale = locale if locale in PORTAL_LABELS else "zh-CN"
            self.layout_workspace()
            locale = self.locale
            portal, close, _, _ = PORTAL_LABELS[locale]
            self.update_toolbar()
            from .startup_ui import save_locale
            save_locale(self.controller.runtime, locale)
            labels = {"zh-CN": ["SJTU选课助手", "自主选课", "学校登录"],
                      "zh-TW": ["SJTU選課助手", "自主選課", "學校登入"],
                      "en": ["SJTU Course Watch", "Course enrollment", "School sign-in"]}.get(locale, ["SJTU Course Watch", "Course enrollment", "School sign-in"])
            self.setWindowTitle(labels[0])
            for index in range(self.tabs.count()):
                view = self.tabs.widget(index)
                page = view.page()
                text = portal if getattr(page, "manual", False) else labels[min(index, 2)]
                self.tabs.setTabText(index, text)
                if view in self.tab_pills:
                    self.tab_pills[view].set_text(text)
                if getattr(page, 'manual', False):
                    self.set_manual_label(view)
            self.decorate_navigation(dark)
            _apply_windows_titlebar_theme(self, dark)
            if sys.platform in {"darwin", "win32"}:
                for index, view in ((0, self.dashboard), (1, self.school)):
                    if view in self.tab_pills:
                        self.tab_pills[view].setToolTip(f"{labels[index]}   {_shortcut_label(index + 1)}")
            for view, pill in self.tab_pills.items():
                if pill.close_button is not None:
                    pill.close_button.setToolTip(f"{close}   {_shortcut_label('W')}" if sys.platform in {"darwin", "win32"} else close)
            toolbar_labels = {"zh-CN": ["返回", "刷新学校页面"], "zh-TW": ["返回", "重新整理學校頁面"],
                "en": ["Back", "Reload school page"]}[locale]
            self.back_action.setText(toolbar_labels[0])
            self.reload_action.setText(toolbar_labels[1])
            if dark:
                surface, text, muted, border, tint, pill_bg, selected_bg, accent, hover_bg, alert_bg, alert_fg, alert_border, track_bg = (
                    "#0f1b2d", "#edf3fc", "#93a6c2", "#263850", "#18283e", "#142236",
                    "#203450", "#dceaff", "#1c2e47", "#3a2811", "#fbbf24", "#7c5a1e", "#091322")
            else:
                surface, text, muted, border, tint, pill_bg, selected_bg, accent, hover_bg, alert_bg, alert_fg, alert_border, track_bg = (
                    "#f8fafc", "#10243e", "#5a6e88", "#d7e0eb", "#ebf0f7", "#f0f4f8",
                    "#ffffff", "#0f3366", "#e4ebf5", "#fef3d6", "#9a5006", "#ecc05d", "#eaf0f6")
            self.setStyleSheet(f"""
                QWidget {{font-family:{_desktop_font_css()};font-size:13.5px;}}
                QMainWindow,QTabWidget {{background:{surface};}}
                QWidget#workspace {{background:{surface};border-bottom:1px solid {border};}}
                QTabWidget::pane {{border:0;}}
                QWidget#tabTrack {{background:{track_bg};border:1px solid {border};border-radius:11px;}}
                QFrame#tabPill {{background:transparent;border:1px solid transparent;border-radius:8px;}}
                QFrame#tabPill:hover {{background:{hover_bg};}}
                QFrame#tabPill[active="true"] {{background:{selected_bg};border:1px solid {border};}}
                QLabel#tabPillText {{color:{muted};font-size:13px;font-weight:500;background:transparent;}}
                QFrame#tabPill[active="true"] QLabel#tabPillText {{color:{accent};font-weight:600;}}
                QProgressBar#schoolLoadBar {{background:transparent;border:0;margin:0;padding:0;}}
                QProgressBar#schoolLoadBar::chunk {{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #1d57a5,stop:1 #4f94e8);border-radius:1px;}}

                QToolBar {{background:transparent;border:0;padding:0;spacing:6px;}}
                QToolButton {{color:{text};background:transparent;border:1px solid transparent;padding:5px;border-radius:8px;}}
                QToolButton:hover {{background:{hover_bg};border-color:{border};}}
                QToolButton:pressed {{background:{tint};}}
                QToolButton:disabled {{color:{muted};}}
                QToolButton#checkPortal {{padding:6px 12px;background:{pill_bg};color:{muted};border:1px solid {border};border-radius:9px;font-size:13px;font-weight:500;}}
                QToolButton#checkPortal:enabled {{background:{selected_bg};color:{accent};border:1px solid {border};font-weight:600;}}
                QToolButton#checkPortal:hover:enabled {{background:{hover_bg};}}
                QToolButton#viewAlert {{color:{alert_fg};background:{alert_bg};border:1px solid {alert_border};
                    font-weight:600;border-radius:9px;padding:6px 12px;font-size:13px;}}
                QToolButton#viewAlert:hover {{border-color:{alert_fg};}}
                QToolButton#tabCloseBtn {{border:0;background:transparent;padding:0;margin:0;border-radius:9px;}}
                QToolButton#tabCloseBtn:hover {{background:{tint};}}
                QToolButton#tabCloseBtn:pressed {{background:{border};}}
                QStatusBar {{background:{tint};color:{accent};padding:5px 14px;border-top:1px solid {border};font-size:13px;}}
                QLabel {{color:{muted};}}
                QLabel#origin {{color:{muted};background:{pill_bg};border:1px solid {border};border-radius:8px;
                                padding:4px 12px;margin-right:4px;font-size:12.5px;font-weight:500;}}
                QMessageBox {{background:{surface};}}
                QMessageBox QLabel {{color:{text};font-size:13.5px;}}
                QMessageBox QPushButton {{background:{selected_bg};color:{text};padding:7px 16px;border:1px solid {border};border-radius:8px;font-weight:500;}}
                QMessageBox QPushButton:hover {{background:{hover_bg};}}
            """)
        self.dashboard.page().runJavaScript("JSON.stringify([globalThis.SJTUI18n?.locale()||'zh-CN',!!document.body?.classList.contains('darkTheme')])", update)

    def show_school_origin(self, *args):
        view = self.tabs.currentWidget()
        self.sync_selection_tab()
        self.school_toolbar.setVisible(view is not self.dashboard)
        if view is self.dashboard:
            self.load_bar.hide()
        self.layout_workspace()
        if view is not self.dashboard and isinstance(view, QWebEngineView):
            self.update_toolbar()
            url = view.url()
            # Authentication query strings are never displayed or logged.
            if url.host():
                prefix = "🔒 " if url.scheme() == "https" else ""
                origin = prefix + url.host()
                tooltip = url.scheme() + "://" + url.host()
            else:
                origin = tooltip = "—"
            self.origin_label.setText(origin)
            self.origin_label.setToolTip(tooltip)
            if view in self.extra_views and getattr(view.page(), "manual", False):
                self.set_manual_label(view)

    def sync_selection_tab(self):
        # The automatic reader and the user's form share a profile. Keep the
        # reader off the tab strip while a manual selection form is open.
        school = getattr(self, "school", None)
        if school is None:
            return
        pill = self.tab_pills.get(school)
        if pill is None:
            return
        manual = any(getattr(v.page(), "manual", False) and is_selection_url(v.url().toString())
                     for v in self.extra_views)
        show = not manual or self.tabs.currentWidget() is school
        if pill.isVisible() != show:
            pill.setVisible(show)
        self.sync_tab_pills()

    def set_manual_label(self, view):
        index = self.tabs.indexOf(view)
        if index < 0:
            return
        label = ({"zh-CN":"自主选课", "zh-TW":"自主選課", "en":"Course enrollment"}
                 [self.locale] if is_selection_url(view.url().toString()) else PORTAL_LABELS[self.locale][0])
        if self.tabs.tabText(index) != label:
            self.tabs.setTabText(index, label)
        if view in self.tab_pills:
            self.tab_pills[view].set_text(label)

    def extra_school_view(self, manual, login_run=None):
        view = QWebEngineView(self)
        page = SchoolPage(self.school_profile, self, manual=manual)
        if not manual:
            page.login_run = login_run or self.controller.session_run_id
        view.setPage(page)
        view.urlChanged.connect(self.show_school_origin)
        self.extra_views.append(view)
        self.track_school_load(view)
        label = PORTAL_LABELS[self.locale][0] if manual else {
            "zh-CN": "学校登录", "zh-TW": "學校登入",
            "en": "School sign-in"}[self.locale]
        self.tabs.addTab(view, label)
        self._add_tab_pill(view, label, "school", closable=True)
        self.tabs.setCurrentWidget(view)
        self.decorate_navigation(bool(self.chrome_state and self.chrome_state[1]))
        page.windowCloseRequested.connect(lambda: self.close_school_tab(view))
        if manual:
            # Never replay a submission automatically after a renderer failure.
            page.renderProcessTerminated.connect(lambda *_: self.manual_load_failed(view))
            page.login_pending = False
            view.home_generation = 0
            view.review_generation = None
            view.loadFinished.connect(lambda ok: self.review_loaded(view, ok))

            def invalidate_home():
                view.home_generation += 1
                if self.tabs.currentWidget() is view:
                    self.clear_review()

            view.loadStarted.connect(invalidate_home)
            view.urlChanged.connect(lambda url: self.manual_navigation(view, url))
            page.loadFinished.connect(lambda ok: self.link_from_homepage(view) if ok else None)
        else:
            page.loadFinished.connect(lambda ok: self.login_popup_loaded(view, ok))
        return view

    def manual_load_failed(self, view):
        if view not in self.extra_views or view is not self.tabs.currentWidget():
            return
        self.clear_review()
        self.update_toolbar()
        self.origin_label.setText({"zh-CN":"页面中断", "zh-TW":"頁面中斷", "en":"Page interrupted"}[self.locale])
        pill = self.tab_pills.get(view)
        if pill is not None and pill.close_button is not None:
            pill.close_button.setEnabled(True)

    def try_startup_reconnect(self):
        """Silently verify saved school session once on startup when cookies exist."""
        if not _school_cookie_file_exists(self.controller.runtime):
            return
        with self.controller.lock:
            can_check = (self.controller.activity == "idle"
                         and self.controller.session["status"] == "unknown"
                         and self.controller.catalog.context is not None
                         and not self.controller.pending
                         and not self.controller.alarm["active"]
                         and self.controller.compatible
                         and self.controller.school_retry_at <= self.controller.monotonic())
        if not can_check:
            return
        try:
            self.controller.check_session("check")
        except ValueError:
            pass

    def keep_school_session_alive(self):
        with self.controller.lock:
            idle_valid = (self.controller.activity == "idle"
                          and self.controller.session["status"] == "valid"
                          and not self.controller.alarm["active"]
                          and not self.controller.pending
                          and self.controller.school_retry_at <= self.controller.monotonic())
        if not idle_valid or self.school.page().isLoading() or not is_selection_url(self.school.url().toString()):
            return
        def handled(outcome):
            if outcome != "renew":
                return
            with self.controller.lock:
                still_idle = (self.controller.activity == "idle"
                              and self.controller.session["status"] == "valid"
                              and not self.controller.alarm["active"]
                              and not self.controller.pending
                              and self.controller.school_retry_at <= self.controller.monotonic())
            if still_idle:
                # Re-run the official check flow so persistent jAccount SSO renews silently
                # without triggering school_navigating() false disconnection.
                try:
                    self.controller.check_session("check")
                except ValueError:
                    pass
        self.school.page().runJavaScript(r"""
            fetch('/xsxk/zzxkyzb_cxZzxkYzbIndex.html?gnmkdm=N253512', {
              method: 'HEAD', credentials: 'same-origin', cache: 'no-store', redirect: 'manual'
            }).then(r => (r.type === 'opaqueredirect' || [301, 302, 303, 307, 308, 401, 403].includes(r.status)) ? 'renew' : 'ok')
              .catch(() => 'err')
        """, WORLD, handled)

    def manual_navigation(self, view, url):
        if view not in self.extra_views or not getattr(view.page(), "manual", False):
            return
        self.set_manual_label(view)
        page = view.page()
        if is_login_page(url):
            if getattr(page, "login_confirmed", False):
                with self.controller.lock:
                    if (self.controller.activity in {"monitor", "catalog", "session"}
                            or self.controller.session["status"] in {"valid", "outside_period"}):
                        self.controller.school_interrupted(
                            "学校页面要求登录。完成认证后请重新检查选课状态。", login_required=True)
                return
            if not page.login_pending:
                page.login_pending = True
                page.login_confirmed = False
                page.login_generation = getattr(page, "login_generation", 0) + 1
                gen = page.login_generation
                # Debounce transparent jAccount SSO bounces (typically <1s). Only interrupt
                # if the tab remains on the sign-in page waiting for user interaction.
                def confirm_login_required():
                    if (view not in self.extra_views or getattr(page, "login_generation", 0) != gen
                            or not page.login_pending or not is_login_page(view.url())):
                        return
                    page.login_confirmed = True
                    with self.controller.lock:
                        if (self.controller.activity in {"monitor", "catalog", "session"}
                                or self.controller.session["status"] in {"valid", "outside_period"}):
                            self.controller.school_interrupted(
                                "学校页面要求登录。完成认证后请重新检查选课状态。", login_required=True)
                QTimer.singleShot(3500, confirm_login_required)
            return
        if (page.login_pending and url.scheme() == "https" and url.host() == "i.sjtu.edu.cn"
                and url.port(443) == 443 and not url.userInfo()):
            confirmed = getattr(page, "login_confirmed", False)
            page.login_pending = False
            page.login_confirmed = False
            page.login_generation = getattr(page, "login_generation", 0) + 1
            if confirmed:
                with self.controller.lock:
                    if (self.controller.activity in {"monitor", "catalog", "session"}
                            or self.controller.session["status"] in {"valid", "outside_period"}):
                        self.controller.school_interrupted(
                            "登录状态已变化，请重新检查选课状态。", login_required=False)
            return

    def close_school_tab(self, view):
        if view not in self.extra_views:
            return
        if self.tabs.currentWidget() is view:
            parent = getattr(view, "opener_view", None)
            if parent not in self.extra_views or parent is view:
                parent = self.dashboard if getattr(view.page(), "manual", False) else self.school
            self.tabs.setCurrentWidget(parent)
        self.extra_views.remove(view)
        pill = self.tab_pills.pop(view, None)
        if pill is not None:
            self.tab_track_layout.removeWidget(pill)
            pill.deleteLater()
        index = self.tabs.indexOf(view)
        self.tabs.removeTab(index)
        self.sync_selection_tab()
        self.decorate_navigation(bool(self.chrome_state and self.chrome_state[1]))
        view.page().deleteLater()
        view.deleteLater()

    def login_popup_loaded(self, view, ok):
        if (not ok or not self.follow_login or view not in self.extra_views or getattr(view.page(), "manual", False)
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
            if view.page().isLoading():
                return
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
            self.open_official(SELECTION_URL)
        elif message["type"] == "close_window":
            self.close()
        elif message["type"] == "focus_login":
            with self.controller.lock:
                if (message["run"] != self.controller.session_run_id or not self.follow_login
                        or self.controller.session["status"] != "awaiting_login"):
                    return
            # Focus an existing tab without reloading a QR code or in-progress form.
            for view in reversed(self.extra_views):
                if (not getattr(view.page(), "manual", False) and view.page().login_run == message["run"]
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
                self.home_identity = None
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
        # context. Ignore redirects while an explicit session check or SSO bounce is active.
        url = self.school.url().toString()
        with self.controller.lock:
            if self.controller.activity in {"monitor", "catalog"}:
                self.controller.school_interrupted("查询页面已切换。请重新连接学校并核对监测队列。")
            elif (self.controller.activity == "idle"
                    and self.controller.session["status"] in {"valid", "outside_period"}
                    and not self.follow_login
                    and not is_selection_url(url)):
                self.controller.work_page = None
                self.controller.session.update(status="unknown", contextKey=None, checkedAt=None,
                    message="请先连接学校，确认当前选课阶段。")
                self.controller.observations.clear()

    def link_from_homepage(self, view):
        if (view not in self.extra_views or self.controller.session["status"] != "outside_period"
                or self.controller.session.get("accountLabel")):
            return
        session = self.controller.session
        run = self.controller.session_run_id
        generation = view.home_generation
        delays = (300, 650, 1200, 2000)

        def current():
            if (view not in self.extra_views or generation != view.home_generation
                    or session is not self.controller.session or run != self.controller.session_run_id
                    or session["status"] != "outside_period" or session.get("accountLabel")
                    or self.controller.activity != "idle" or self.controller.alarm["active"]):
                return False
            url = view.url()
            return (not view.page().isLoading() and url.scheme() == "https" and not url.userInfo()
                    and url.host() == "i.sjtu.edu.cn" and url.port(443) == 443
                    and url.path() == "/xtgl/index_initMenu.html")

        def inspect(attempt=0):
            if current():
                self.read_homepage_identity(view, lambda identity: linked(identity, attempt))

        def linked(identity, attempt):
            with self.controller.lock:
                if not current():
                    return
                if not identity and attempt < len(delays):
                    # Observe the already loaded page only. Never reload or poll the portal.
                    QTimer.singleShot(delays[attempt], lambda: inspect(attempt + 1))
                    return
                if identity:
                    self.controller._link_closed_account(identity)
                    labels = ("学号已关联", "學號已關聯", "Student ID linked")
                else:
                    session["message"] = "平台首页未显示可核实的学号。当前不在选课阶段，开放后请重新检查。"
                    labels = ("未读到学号，开放后请重新检查", "未讀到學號，開放後請重新檢查",
                              "Student ID unavailable. Check again when enrollment opens.")
            if self.tabs.currentWidget() is view:
                bar = self.statusBar()
                if not bar.property("autoHide"):
                    bar.setProperty("autoHide", True)
                    bar.setSizeGripEnabled(False)
                    bar.messageChanged.connect(lambda message: bar.setVisible(bool(message)))
                bar.show()
                bar.showMessage(labels[{"zh-CN":0, "zh-TW":1, "en":2}[self.locale]], 6500)
        inspect()

    def read_portal_return(self):
        # Only the trusted home page may supply a fallback for a closed selection page.
        run = self.controller.session_run_id
        original = self.school.url()
        def loaded(identity):
            if (not self.follow_login or self.controller.session_run_id != run
                    or self.school.url() != original or self.school.page().isLoading()):
                return
            if identity:
                self.home_identity = (run, identity)
            self.school.setUrl(QUrl(SELECTION_URL))
        self.read_homepage_identity(self.school, loaded)

    @staticmethod
    def read_homepage_identity(view, callback):
        def loaded(value):
            if isinstance(value, str) and re.fullmatch(r"[0-9]{7,20}", value) and value.strip("0"):
                raw = json.dumps(["sjtu-account", value], separators=(",", ":")).encode()
                callback({"accountKey": hashlib.sha256(raw).hexdigest(),
                          "accountLabel": value[:3] + "*****" + value[-3:]})
            else:
                callback(None)
        view.page().runJavaScript(r"""
          (()=>{
            if(location.origin!=='https://i.sjtu.edu.cn'||location.pathname!=='/xtgl/index_initMenu.html'
               ||document.querySelector('input[type=password]'))return '';
            const ids=Array.from(document.querySelectorAll('#xh_id,#xh,input[name="xh"],input[name="xh_id"]'))
              .map(field=>field.value?.trim()).filter(value=>/^[0-9]{7,20}$/.test(value)&&!/^0+$/.test(value));
            const match=document.body?.innerText.match(/(?:^|\s)学号\s*[:：]\s*(\d{7,20})(?!\d)/);
            if(match)ids.push(match[1]);
            return new Set(ids).size===1?ids[0]:'';
          })()
        """, WORLD, loaded)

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
                    self.read_portal_return()
                    return
                self.home_identity = None
                if self.active and self.active["config"]["mode"] == "session":
                    # Only a known school login origin can suspend the check.
                    # Give persistent jAccount SSO bounces a brief grace window to auto-redirect
                    # before switching tabs or declaring interactive login required.
                    if is_login_page(url) and not self.school.page().isLoading():
                        command_id = self.active["id"]
                        action = self.active["config"].get("sessionAction", "check")
                        self.login_debounce_gen += 1
                        gen = self.login_debounce_gen
                        delay_ms = 2200 if action == "check" else 1100

                        def confirm_sso_needed():
                            if (gen != self.login_debounce_gen or not self.active
                                    or self.active["id"] != command_id
                                    or not is_login_page(self.school.url())
                                    or self.school.page().isLoading()):
                                return
                            if action == "open":
                                self.tabs.setCurrentWidget(self.school)
                            if self.controller.await_login(command_id):
                                self.active = None
                                self.ready_timer.stop()

                        QTimer.singleShot(delay_ms, confirm_sso_needed)
                    elif not is_login_page(url):
                        self.tabs.setCurrentWidget(self.school)
                return
            # A normal jAccount sign-in may outlast the initial check. Inspect
            # the returned page once, without reopening it or starting a scan.
            with self.controller.lock:
                if (self.follow_login and not self.active and not self.controller.pending
                        and self.controller.activity == "idle" and not self.controller.alarm["active"]
                        and self.controller.session["status"] == "awaiting_login"):
                    self.controller.check_session()
                    self.controller.session_action = "inspect"
                    if self.home_identity:
                        self.home_identity = (self.controller.session_run_id, self.home_identity[1])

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
            self.keepalive_timer.stop()
            self.ui_timer.stop()
            self.dashboard_retry.stop()
            self.controller.stop()
            self.controller.disconnect(self.peer)
            self.peer.close()
            if (isinstance(self.controller.notifier, NativeAlarm)
                    and self.controller.notifier.desktop_notifier == self.request_desktop_notification):
                self.controller.notifier.desktop_notifier = None
            if self.tray_icon is not None:
                self.tray_icon.hide()
            event.accept()

    def dispose_pages(self):
        self.dashboard_loading()
        self.ui_timer.stop()
        self.dashboard_retry.stop()
        if getattr(self, "tray_icon", None) is not None:
            self.tray_icon.hide()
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
    # The school tab remains the active data source while the dashboard is
    # visible. Avoid Chromium batching its timers into minute-long wakeups.
    flag = "--disable-background-timer-throttling"
    flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
    if flag not in flags.split():
        os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (flags + " " + flag).strip()
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("edu.sjtu.CourseWatch")
        except (AttributeError, OSError):
            pass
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
