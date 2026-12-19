"""School session lifecycle for the in-process desktop reader, independent of Qt."""
from .product import ProductController


GAP_MESSAGE = "应用响应中断，学校状态需要重新确认。请重新连接学校。"


class DesktopSession(ProductController):
    def connect(self, peer, extension_id, protocol=None, version=None):
        with self.lock:
            super().connect(peer, extension_id, protocol, version)
            self.last_gui_wall = self.clock()
            self.waiting_for_gui = False

    def school_interrupted(self, message, *, login_required=False):
        """A lost document needs an explicit recheck. HTTP errors still use backoff."""
        with self.lock:
            active = self.activity in {"monitor", "catalog"}
            if self.activity == "catalog":
                self._invalidate_catalog_run(message)
            else:
                self._cancel_pending("school_interrupted", "failed")
                self._finish_monitor_timer()
                self.running = False
                if self.activity != "alert":
                    self.activity = "idle"
            self.session = {"status": "expired" if login_required else "connection_error", "contextKey": None,
                            "checkedAt": self.clock(), "message": message}
            self.auth_paused = login_required
            self.work_page = None
            self.observations.clear()
            if active:
                self._failure("auth" if login_required else "disconnected", message)
            else:
                self._event({"kind": "school", "title": "需要学校登录" if login_required else "学校连接中断",
                             "message": message})

    def _gui_gap(self):
        # A suspended monotonic clock alone cannot detect sleep on every OS.
        # Check before replacing the previous heartbeat or accepting an old reply.
        if not self.peer:
            return False
        if self.waiting_for_gui:
            return True
        elapsed = self.clock() - self.last_gui_wall
        if 0 <= elapsed < 60 and self.monotonic() - self.last_pong < 60:
            return False
        self.waiting_for_gui = True
        if self.activity in {"monitor", "catalog", "session"} or self.session["status"] == "valid":
            self.school_interrupted(GAP_MESSAGE)
        try:
            self.peer.send_json({"type": "ping", "at": self.clock()})
        except OSError:
            self.disconnect(self.peer)
        return self.waiting_for_gui

    def heartbeat(self, peer):
        with self.lock:
            if peer is None or peer is not self.peer:
                return
            self._gui_gap()
            self.waiting_for_gui = False
            self.last_gui_wall = self.clock()
            super().heartbeat(peer)

    def _peer_unavailable(self, peer, now):
        # The Qt bridge belongs to this process. Closing it would permanently
        # disable the school window, even once the UI starts responding.
        return self._gui_gap()

    def _receive(self, peer, message, final=False):
        with self.lock:
            if self._gui_gap():
                return False
            return super()._receive(peer, message, final)

    def _ready(self):
        if self._gui_gap():
            raise ValueError(GAP_MESSAGE)
        super()._ready()

    def acknowledge_and_open(self, event_id):
        """Only the current availability event may initiate one manual navigation."""
        with self.lock:
            if not isinstance(event_id, str) or not event_id:
                raise ValueError("请确认当前课程提醒")
            if event_id in self.acknowledged_events:
                return
            if (not self.peer or not self.alarm["active"] or self.alarm["kind"] != "availability"
                    or event_id != self.alarm.get("eventId")):
                raise ValueError("提醒已变化，请确认当前弹窗")
            self.acknowledge(event_id)
            self.peer.send_json({"type": "open_selection", "eventId": event_id})

    def handle_notification_click(self):
        """Wake handler for OS notifications: open selection if an availability alert is active."""
        with self.lock:
            if (self.peer and self.alarm["active"] and self.alarm.get("kind") == "availability"
                    and isinstance(self.alarm.get("eventId"), str) and self.alarm["eventId"]):
                self.acknowledge_and_open(self.alarm["eventId"])
                return "opened_selection"
            return "focused_dashboard"

    def check_session(self, action="check"):
        if action != "resume":
            return super().check_session(action)
        with self.lock:
            if (self.session["status"] != "awaiting_login" or self.activity != "idle"
                    or self.pending or not self.session_run_id):
                # A late click must not reopen login after completion or cancellation.
                return
            self._ready()
            self.peer.send_json({"type": "focus_login", "run": self.session_run_id})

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
                self.work_page = None
                self.session.update(status="unknown", message="已取消连接检查，课程库与目标草稿保留。")
                if self.peer:
                    self.peer.send_json({"type": "cancel_login", "run": self.session_run_id})
            super().stop()

    def sync_catalog(self, refresh_details=False):
        with self.lock:
            if self.session["status"] != "valid":
                raise ValueError("请先连接学校，确认当前选课阶段。")
            super().sync_catalog(refresh_details)
