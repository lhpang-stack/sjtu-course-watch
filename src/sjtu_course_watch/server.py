#!/usr/bin/env python3
"""Loopback-only, standard-library bridge for the read-only course watcher."""
from __future__ import annotations

import argparse
import base64
import copy
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import random
import re
import secrets
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs

from .detector import Detector
from .version import VERSION, PROTOCOL

from .platform_paths import resource_directory

ROOT = resource_directory()
MAX_BODY = 1_048_576
# A full queue can contain 10,000 opaque 128-character IDs plus categories.
MAX_TARGET_BODY = 2 * MAX_BODY
MAX_FRAME = 1_048_576
MAX_OBSERVATIONS = 10_000
BRIDGE_PROTOCOL = PROTOCOL
SELECTION_URL = "https://i.sjtu.edu.cn/xsxk/zzxkyzb_cxZzxkYzbIndex.html?gnmkdm=N253512&layout=default"
DEFAULT_CONFIG = {
    "mode": "selection_drop", "categoriesAll": True,
    "intervalSeconds": 5, "jitterPercent": 20, "sampleTimeoutSeconds": 180,
    "selectionUrl": SELECTION_URL,
}
DEFAULT_ALARM_SETTINGS = {
    "volumePercent": 80,
    "muted": False,
    "repeatCount": 0,
    "systemNotification": True,
    "quietHoursEnabled": False,
    "quietHoursStart": "23:00",
    "quietHoursEnd": "07:00",
}


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def parse_clock_minutes(value):
    if not isinstance(value, str):
        raise ValueError("免打扰时间须为 HH:MM 格式（00:00–23:59）")
    match = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)", value.strip())
    if not match:
        raise ValueError("免打扰时间须为 HH:MM 格式（00:00–23:59）")
    return int(match.group(1)) * 60 + int(match.group(2))


def in_quiet_hours(settings, timestamp):
    if not isinstance(settings, dict) or not settings.get("quietHoursEnabled"):
        return False
    start = parse_clock_minutes(settings.get("quietHoursStart", DEFAULT_ALARM_SETTINGS["quietHoursStart"]))
    end = parse_clock_minutes(settings.get("quietHoursEnd", DEFAULT_ALARM_SETTINGS["quietHoursEnd"]))
    if start == end:
        return False
    local = time.localtime(timestamp)
    minute = local.tm_hour * 60 + local.tm_min
    if start < end:
        return start <= minute < end
    return minute >= start or minute < end


def apply_jitter(delay, jitter_percent, *, minimum=2, rng=random.uniform):
    if jitter_percent <= 0 or delay <= 0:
        return delay
    spread = delay * (jitter_percent / 100.0)
    return max(minimum, delay + rng(-spread, spread))


def validate_alarm_settings(patch, previous=None):
    if not isinstance(patch, dict) or not patch or set(patch) - set(DEFAULT_ALARM_SETTINGS):
        raise ValueError("铃声设置包含不支持的字段")
    settings = copy.deepcopy(previous if previous is not None else DEFAULT_ALARM_SETTINGS)
    settings.update(patch)
    volume = settings["volumePercent"]
    if not number(volume) or int(volume) != volume or not 0 <= volume <= 100:
        raise ValueError("铃声音量必须是 0–100 的整数")
    if not isinstance(settings["muted"], bool):
        raise ValueError("静音开关必须是布尔值")
    repeat = settings["repeatCount"]
    if not number(repeat) or int(repeat) != repeat or not 0 <= repeat <= 20:
        raise ValueError("铃声重复次数必须是 0–20 的整数")
    if not isinstance(settings["systemNotification"], bool):
        raise ValueError("系统通知开关必须是布尔值")
    if not isinstance(settings["quietHoursEnabled"], bool):
        raise ValueError("免打扰开关必须是布尔值")
    start = settings["quietHoursStart"]
    end = settings["quietHoursEnd"]
    parse_clock_minutes(start)
    parse_clock_minutes(end)
    return {
        "volumePercent": int(volume),
        "muted": settings["muted"],
        "repeatCount": int(repeat),
        "systemNotification": settings["systemNotification"],
        "quietHoursEnabled": settings["quietHoursEnabled"],
        "quietHoursStart": start.strip(),
        "quietHoursEnd": end.strip(),
    }


def validate_config(previous, patch):
    if not isinstance(patch, dict) or set(patch) - set(DEFAULT_CONFIG):
        raise ValueError("配置包含不支持的字段")
    config = copy.deepcopy(previous)
    config.update(patch)
    for key, low, high in (("intervalSeconds", 2, 3600), ("sampleTimeoutSeconds", 30, 600)):
        value = config[key]
        if not number(value) or not low <= value <= high:
            raise ValueError(f"{key} 必须在 {low}–{high} 之间")
    jitter = config.get("jitterPercent", DEFAULT_CONFIG["jitterPercent"])
    if not number(jitter) or int(jitter) != jitter or not 0 <= jitter <= 50:
        raise ValueError("jitterPercent 必须是 0–50 的整数")
    config["jitterPercent"] = int(jitter)
    if config["selectionUrl"] != SELECTION_URL:
        raise ValueError("仅支持指定的交大自主选课页面")
    if config["mode"] != "selection_drop" or not isinstance(config["categoriesAll"], bool):
        raise ValueError("当前版本仅支持选课人数下降模式，categoriesAll 须为布尔值")
    return config


def migrate_config(saved):
    """Discard obsolete dual-count configuration without touching pairing data."""
    if not isinstance(saved, dict):
        return copy.deepcopy(DEFAULT_CONFIG), True
    legacy = saved.get("mode") != "selection_drop" or bool(set(saved) & {"indicators", "queryUrl", "quorum", "windowSeconds"})
    if legacy:
        config = copy.deepcopy(DEFAULT_CONFIG)
        interval = saved.get("intervalSeconds")
        if number(interval) and 2 <= interval <= 3600:
            config["intervalSeconds"] = interval
        return config, True
    return validate_config(DEFAULT_CONFIG, saved), False


def normalize_count(value):
    if isinstance(value, str) and re.fullmatch(r"\d{1,9}", value.strip()):
        return int(value.strip())
    if number(value) and 0 <= value <= 1_000_000_000 and int(value) == value:
        return int(value)
    return None


def normalize_scope(scope):
    if not isinstance(scope, dict):
        return {"categories": [], "rowsSeen": 0, "partial": True}
    categories = scope.get("categories", [])
    categories = [item[:100] for item in categories[:100] if isinstance(item, str)] if isinstance(categories, list) else []
    return {"categories": categories, "rowsSeen": normalize_count(scope.get("rowsSeen")) or 0,
            "partial": scope.get("partial", False) is True}


def normalize_scan_status(value):
    if (not isinstance(value, dict) or not isinstance(value.get("step"), str)
            or value["step"] not in {"category", "reset", "query", "more", "details", "reuse", "publish", "finish"}):
        return None
    category = value.get("category", "")
    if not isinstance(category, str):
        return None
    status = {"category": category[:100], "step": value["step"]}
    read, total = value.get("read"), value.get("total")
    if type(read) is int and type(total) is int and 0 <= read <= total <= 1000000:
        status.update(read=read, total=total)
    return status


def atomic_json(path, value, *, compact=False):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(value, output, ensure_ascii=False, allow_nan=False, indent=None if compact else 2,
                      separators=(",", ":") if compact else None)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _token_from_saved(value):
    token = value.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{32,128}", token):
        raise ValueError("invalid pairing data")
    return token


def _save_setting(path, value):
    try:
        atomic_json(path, value)
    except OSError as exc:
        raise ValueError("无法保存设置，请检查磁盘空间和数据目录权限后重试。") from exc


class NativeAlarm:
    """Repeat the dedicated alarm sound until acknowledged or paused."""
    def __init__(self, no_audio=False, sound_path=None):
        self.no_audio = no_audio
        self.sound_path = Path(sound_path or ROOT / "audio" / "alarm.wav")
        self.volume_percent = DEFAULT_ALARM_SETTINGS["volumePercent"]
        self.muted = DEFAULT_ALARM_SETTINGS["muted"]
        self.repeat_count = DEFAULT_ALARM_SETTINGS["repeatCount"]
        self.system_notification = DEFAULT_ALARM_SETTINGS["systemNotification"]
        self.played_count = 0
        self.active = threading.Event()
        self.closed = threading.Event()
        self.process_lock = threading.RLock()
        self.audio_process = None
        self.notification_process = None
        self.notification_formatter = None
        self.desktop_notifier = None
        self.notification_generation = 0
        self.notification_error = None
        self.sound_error = None
        self.generation = 0
        self.thread = threading.Thread(target=self._loop, daemon=True, name="watch-alarm")
        self.thread.start()

    def _effective_volume(self):
        return 0 if self.muted else self.volume_percent

    def activate(self, title, message):
        self.resume()
        with self.process_lock:
            self._stop_notification()
            self.notification_error = None
            # Automated --no-audio runs must not show native notifications.
            if not self.no_audio and self.system_notification:
                generation = self.notification_generation
                if self.notification_formatter:
                    threading.Thread(target=self._translated_notification, args=(title, message, generation),
                                     daemon=True, name="watch-notification-translation").start()
                else:
                    self._post_notification(title, message, generation)

    def _translated_notification(self, title, message, generation):
        title, message = self.notification_formatter(title, message)
        self._post_notification(title, message, generation)

    def _post_notification(self, title, message, generation):
        from .platform_services import start_notification
        with self.process_lock:
            if (generation != self.notification_generation or not self.active.is_set()
                    or self.closed.is_set() or not self.system_notification):
                return
            desktop_notifier = self.desktop_notifier
            if desktop_notifier is not None:
                try:
                    if desktop_notifier(title, message):
                        return
                except Exception as exc:
                    self.notification_error = f"系统通知未能启动（{type(exc).__name__}）。"
                    return
            try:
                self.notification_process = start_notification(title, message)
            except OSError as exc:
                self.notification_error = f"系统通知未能启动（{type(exc).__name__}）。"

    def _stop_notification(self):
        self.notification_generation += 1
        process = self.notification_process
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=1)
        self.notification_process = None

    def set_volume(self, percent):
        with self.process_lock:
            self.volume_percent = percent
            self.played_count = 0
            self.generation += 1
            self.sound_error = None
        self._stop_audio()

    def set_settings(self, settings):
        audio_changed = False
        with self.process_lock:
            new_volume = settings["volumePercent"]
            new_muted = settings["muted"]
            new_repeat = settings["repeatCount"]
            new_notify = settings["systemNotification"]
            if (new_volume != self.volume_percent or new_muted != self.muted
                    or new_repeat != self.repeat_count):
                audio_changed = True
                self.volume_percent = new_volume
                self.muted = new_muted
                self.repeat_count = new_repeat
                self.played_count = 0
                self.generation += 1
                self.sound_error = None
            self.system_notification = new_notify
            if not new_notify:
                self._stop_notification()
                self.notification_error = None
        if audio_changed:
            self._stop_audio()

    def resume(self):
        with self.process_lock:
            self.played_count = 0
            self.sound_error = None
        self.active.set()

    def pause(self):
        self.active.clear()
        with self.process_lock:
            self.generation += 1
            self._stop_notification()
        self._stop_audio()

    def acknowledge(self):
        self.pause()

    def status(self):
        with self.process_lock:
            if self.notification_process and self.notification_process.poll() not in (None, 0):
                self.notification_error = "系统通知未能显示，请检查系统通知设置。"
            repeat_completed = self.repeat_count > 0 and self.played_count >= self.repeat_count
            playing = False
            if (self.active.is_set() and not self.no_audio and self._effective_volume() > 0
                    and not repeat_completed and self.sound_error is None
                    and not self.closed.is_set() and self.audio_process is not None):
                try:
                    playing = self.audio_process.poll() is None
                except OSError:
                    # Windows waveOut may fail while releasing a completed buffer.
                    self.sound_error = "无法确认铃声播放状态，请检查音频设备。"
            return {"sounding": playing, "soundError": self.sound_error,
                    "notificationError": self.notification_error,
                    "repeatCompleted": repeat_completed}

    def _stop_audio(self):
        with self.process_lock:
            process = self.audio_process
            if not process:
                return
            try:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=0.7)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=1)
            except (OSError, subprocess.TimeoutExpired):
                self.sound_error = "铃声设备未能正常关闭，请检查音频设备。"

    def _set_error(self, message):
        with self.process_lock:
            self.sound_error = message

    def _loop(self):
        while not self.closed.is_set():
            if not self.active.wait(0.25):
                continue
            if self.no_audio:
                self._set_error("本地服务使用 --no-audio 启动，声音已禁用。")
                self.closed.wait(0.25)
                continue
            if self._effective_volume() == 0:
                self.closed.wait(0.25)
                continue
            with self.process_lock:
                repeat_done = self.repeat_count > 0 and self.played_count >= self.repeat_count
            if repeat_done:
                self.closed.wait(0.25)
                continue
            if sys.platform not in {"darwin", "win32"}:
                self._set_error("当前系统没有可用的原生音频实现。")
                self.closed.wait(1)
                continue
            if not self.sound_path.is_file():
                self._set_error("找不到闹钟铃声文件 assets/alarm.wav。")
                self.closed.wait(1)
                continue
            process = None
            try:
                with self.process_lock:
                    effective_volume = self._effective_volume()
                    if (not self.active.is_set() or self.closed.is_set() or effective_volume == 0
                            or (self.repeat_count > 0 and self.played_count >= self.repeat_count)):
                        continue
                    from .platform_services import start_audio
                    self.audio_process = start_audio(self.sound_path, effective_volume)
                    process = self.audio_process
                    generation = self.generation
                    self.sound_error = None
                try:
                    result = process.wait(timeout=60)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2)
                    raise OSError("音频播放超时")
                if result == 0 and self.active.is_set() and not self.closed.is_set():
                    with self.process_lock:
                        if generation == self.generation:
                            self.played_count += 1
                elif result != 0 and self.active.is_set() and not self.closed.is_set() and generation == self.generation:
                    diagnostic = process.stderr.read(4096).decode("utf-8", errors="replace").strip()[:300] if process.stderr else ""
                    self._set_error(f"原生铃声播放失败（afplay 返回 {result}）：{diagnostic or '音频输出不可用'}")
            except (OSError, subprocess.TimeoutExpired) as exc:
                self._set_error(f"闹钟声音未能播放：{str(exc)[:180]}")
            finally:
                with self.process_lock:
                    if self.audio_process is process:
                        self.audio_process = None
                if process and process.stderr:
                    process.stderr.close()
            self.closed.wait(1 if self.sound_error else 0.15)

    def close(self):
        self.closed.set()
        self.active.set()
        self._stop_audio()
        with self.process_lock:
            self._stop_notification()
        self.thread.join(timeout=3)


class Controller:
    def __init__(self, runtime=None, notifier=None, clock=time.time, monotonic=time.monotonic, rng=random.uniform):
        self.lock = threading.RLock()
        self.runtime = Path(runtime) if runtime else None
        self.clock, self.monotonic, self.rng = clock, monotonic, rng
        self.notifier = notifier or NativeAlarm()
        self.alarm_settings = copy.deepcopy(DEFAULT_ALARM_SETTINGS)
        self.config = copy.deepcopy(DEFAULT_CONFIG)
        self.config_migrated = False
        self.token = secrets.token_urlsafe(32)
        self.recovered_files = []
        if self.runtime:
            self.runtime.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(self.runtime, 0o700)
            token = self._load_local("pairing", _token_from_saved)
            if token is None:
                atomic_json(self.runtime / "pairing.json", {"token": self.token})
            else:
                self.token = token
            config = self._load_local("config", migrate_config)
            if config is not None:
                self.config, self.config_migrated = config
            if self.config_migrated or "config" in self.recovered_files:
                atomic_json(self.runtime / "config.json", self.config)
            settings = self._load_local("alarm-settings", validate_alarm_settings)
            if settings is None:
                atomic_json(self.runtime / "alarm-settings.json", self.alarm_settings)
            else:
                self.alarm_settings = settings
        if hasattr(self.notifier, "set_settings"):
            self.notifier.set_settings(self.alarm_settings)
        elif hasattr(self.notifier, "set_volume"):
            self.notifier.set_volume(0 if self.alarm_settings["muted"] else self.alarm_settings["volumePercent"])
        self.detector = self._new_detector()
        self.detector_state = self.detector.process([], now=self.clock())
        self.peer = None
        self.extension_id = None
        self.extension_protocol = None
        self.extension_version = None
        self.compatible = False
        self.running = False
        self.auth_paused = False
        self.pending = None
        self.next_sample = 0
        self.next_ping = 0
        self.last_pong = 0
        self.last_success = None
        self.last_error = None
        self.last_cycle = None
        self.recovery = {"errorAt": None, "readingResumedAt": None, "completedAt": None}
        self.scope = {"categories": [], "rowsSeen": 0, "partial": True}
        self.failures = 0
        self.busy_since = None
        self.events = []
        self.seen_alerts = set()
        self.acknowledged_refreshes = {}
        self.alarm = self._empty_alarm()
        self.snooze_deadline = None
        self.closed = threading.Event()
        self.scheduler = None

    def _load_local(self, name, decode):
        """Keep invalid data privately before any default can replace it.

        I/O failures propagate: a file we cannot read may still be valid.
        """
        path = self.runtime / (name + ".json")
        if path.is_symlink():
            raise OSError("不能通过软链接读取本机数据。")
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            return None
        try:
            value = strict_json(raw.decode("utf-8"))
            return decode(value)
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
            saved = path.with_name(path.name + "." + secrets.token_hex(12) + ".invalid")
            path.rename(saved)
            self.recovered_files.append(name)
            return None

    def _new_detector(self):
        return Detector(window_seconds=60, stale_seconds=600)

    @staticmethod
    def _empty_alarm():
        return {"active": False, "kind": None, "title": "", "message": "", "at": None,
                      "snoozedUntil": None, "sounding": False, "nativeSounding": False,
                      "soundError": None, "quietHoursActive": False}

    def _jittered_delay(self, delay, *, minimum=2):
        return apply_jitter(delay, self.config.get("jitterPercent", 0), minimum=minimum, rng=self.rng)

    def authenticated(self, token):
        return isinstance(token, str) and len(token) <= 128 and hmac.compare_digest(token, self.token)

    def _event(self, event):
        event = copy.deepcopy(event)
        event.setdefault("at", self.clock())
        self.events.append(event)
        self.events = self.events[-100:]
        self._write_event(event)

    def _write_event(self, event):
        if self.runtime:
            path = self.runtime / "events.jsonl"
            if path.exists() and path.stat().st_size > 1_000_000:
                os.replace(path, self.runtime / "events.previous.jsonl")
            fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as output:
                output.write(json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n")

    def _alert(self, kind, title, message, details=None, record=True):
        signature = (kind, str(details.get("id", details.get("at", self.clock())))) if details and kind == "global_refresh" else (kind, message)
        if signature in self.seen_alerts and kind != "test":
            return
        self.seen_alerts.add(signature)
        alert = {"active": True, "kind": kind, "title": title, "message": message, "at": self.clock(),
                 "snoozedUntil": None, "sounding": False, "nativeSounding": False, "soundError": None}
        if record:
            self._event({**(details or {}), **alert})
        priorities = {"availability": 100, "global_refresh": 100, "auth": 80, "timeout": 70, "disconnected": 60, "test": 0}
        if self.alarm["active"] and priorities.get(self.alarm["kind"], 50) > priorities.get(kind, 50):
            return
        self.alarm = alert
        self.snooze_deadline = None
        if details and details.get("id"):
            self.alarm["eventId"] = details["id"]
        if details and details.get("failureId"):
            self.alarm["failureId"] = details["failureId"]
        quiet_suppressed = kind != "test" and in_quiet_hours(self.alarm_settings, self.clock())
        self.alarm["quietHoursActive"] = quiet_suppressed
        if quiet_suppressed:
            if hasattr(self.notifier, "pause"):
                self.notifier.pause()
            else:
                self.notifier.acknowledge()
        else:
            self.notifier.activate(title, message)
        self._sync_alarm_status()

    def _failure(self, kind, message):
        message = str(message)[:1000]
        previous = self.last_error
        same_fault = previous and previous["kind"] == kind and previous["message"] == message
        episode_id = previous["episodeId"] if same_fault and previous.get("episodeId") else secrets.token_hex(12)
        self.last_error = {"kind": kind, "message": message, "at": self.clock(),
                           "id": secrets.token_hex(12), "episodeId": episode_id}
        self.recovery = {"errorAt": self.last_error["at"], "readingResumedAt": None, "completedAt": None}
        self.failures += 1
        diagnostic = {"kind": "failure", "failureKind": kind, "id": self.last_error["id"],
                      "episodeId": episode_id, "at": self.last_error["at"],
                      "title": "课程查询异常", "message": message, "consecutiveFailures": self.failures,
                      "cycleId": self.pending["id"] if self.pending else (self.last_cycle or {}).get("id")}
        diagnostic["scanStatus"] = copy.deepcopy(self.pending.get("scanStatus") if self.pending else (self.last_cycle or {}).get("scanStatus"))
        diagnostic["acceptedRows"] = self.pending["accepted_rows"] if self.pending else (self.last_cycle or {}).get("acceptedRows", 0)
        # Every occurrence reaches the diagnostic log. The dashboard maintains
        # one summary for this fault episode, not a duplicate diagnostic/alarm.
        self._write_event(diagnostic)
        summary = next((event for event in reversed(self.events)
                        if event.get("kind") == "failure" and event.get("episodeId") == episode_id), None)
        if summary:
            summary.update(lastAt=diagnostic["at"], occurrences=summary.get("occurrences", 1) + 1,
                           consecutiveFailures=self.failures)
        else:
            self.events.append({**diagnostic, "lastAt": diagnostic["at"], "occurrences": 1})
            self.events = self.events[-100:]
        if kind in {"dom", "network"} and self.failures < 2:
            return
        if self.alarm["active"] and self.alarm["kind"] == kind and self.alarm["message"] == message:
            self.alarm["failureId"] = episode_id
        self._alert(kind, "课程观察需要注意", message, details={"failureId": episode_id}, record=False)

    def _finish_cycle(self, outcome, reason, partial=True):
        if not self.pending:
            return
        self.last_cycle = {"id": self.pending["id"], "at": self.clock(),
                           "durationSeconds": max(0, self.monotonic() - self.pending["monotonic"]),
                           "acceptedRows": self.pending["accepted_rows"], "partial": bool(partial),
                           "outcome": outcome, "completionReason": reason,
                           "scanStatus": copy.deepcopy(self.pending.get("scanStatus"))}
        self.scope["partial"] = bool(partial)

    def _accept_progress_metadata(self, message):
        status = normalize_scan_status(message.get("scanStatus"))
        if status:
            self.pending["scanStatus"] = status
            self.pending["lastProgressAt"] = self.clock()
        if "scope" not in message or not isinstance(message["scope"], dict):
            return
        incoming = normalize_scope(message["scope"])
        previous = self.pending["scope"]
        if not incoming["categories"] and not incoming["rowsSeen"]:
            return  # Empty failure/default scopes must not erase prior ranges.
        if previous:
            incoming["categories"] = list(dict.fromkeys(previous["categories"] + incoming["categories"]))
            incoming["rowsSeen"] = max(previous["rowsSeen"], incoming["rowsSeen"])
        incoming["partial"] = True  # The current cycle has not finished yet.
        self.pending["scope"] = incoming
        self.scope = copy.deepcopy(incoming)

    def _complete_recovery(self, pending):
        error = self.last_error
        if error:
            # A normal finish cannot recover a newer fault that occurred after
            # the last accepted reading, nor can a stage-only batch do so.
            if pending.get("recoveryErrorId") != error.get("id"):
                return
            self.recovery["completedAt"] = self.clock()
            if (self.alarm["active"] and self.alarm["kind"] in {"network", "dom", "disconnected"}
                    and self.alarm.get("failureId") == error.get("episodeId")):
                self._silence_alarm()
            for event in reversed(self.events):
                if event.get("kind") == "failure" and event.get("episodeId") == error.get("episodeId"):
                    event["recoveredAt"] = self.clock()
                    break
            self._write_event({"kind": "recovery", "at": self.clock(), "errorId": error.get("id"),
                               "cycleId": pending["id"], **self.recovery})
        self.last_error = None
        self.failures = 0
        self.seen_alerts = {item for item in self.seen_alerts if item[0] == "global_refresh"}

    def connect(self, peer, extension_id, protocol=None, version=None):
        with self.lock:
            old = self.peer
            if old and old is not peer:
                self._cancel_pending()
            self.peer = peer
            self.extension_id = extension_id
            self.extension_protocol = protocol if isinstance(protocol, str) else None
            self.extension_version = version if isinstance(version, str) and re.fullmatch(r"\d{1,4}(?:\.\d{1,4}){1,3}", version) else None
            self.compatible = self.extension_protocol == BRIDGE_PROTOCOL
            self.last_pong = self.monotonic()
            self.next_ping = self.last_pong + 20
            if old and old is not peer:
                old.close(1000, "authenticated replacement")
            if not self.compatible:
                self.running = False
                self.last_error = {"kind": "incompatible", "message": "浏览器扩展版本不兼容，请在 Chrome 扩展管理页重新加载课程观察扩展，再点击开始。", "at": self.clock()}
            elif self.last_error and self.last_error["kind"] == "incompatible":
                self.last_error = None
            self.next_sample = self.monotonic()

    def disconnect(self, peer):
        with self.lock:
            if self.peer is not peer:
                return
            self.peer = None
            self.compatible = False
            self._finish_cycle("failed", "disconnected")
            self.pending = None
            if self.running:
                self._failure("disconnected", "浏览器扩展连接中断，暂时无法查询课程。连接恢复后继续。")

    def heartbeat(self, peer):
        with self.lock:
            if self.peer is peer:
                self.last_pong = self.monotonic()

    def start(self):
        with self.lock:
            if self.peer is None:
                raise ValueError("请先连接浏览器扩展，再开始观察")
            if not self.compatible:
                raise ValueError("浏览器扩展版本不兼容，请在 Chrome 扩展管理页重新加载扩展后再开始")
            if self.running:
                return
            self.running = True
            self.auth_paused = False
            self.pending = None
            self.failures = 0
            self.busy_since = None
            self.detector.reset()
            self.detector_state = self.detector.process([], now=self.clock())
            self.next_sample = self.monotonic()

    def _cancel_pending(self, reason="cancelled", outcome="cancelled"):
        self._finish_cycle(outcome, reason)
        if self.pending and self.peer:
            try:
                self.peer.send_json({"type": "cancel", "id": self.pending["id"]})
            except OSError:
                pass
        self.pending = None

    def stop(self):
        with self.lock:
            self.running = False
            self._cancel_pending()

    def configure(self, patch):
        with self.lock:
            if self.running or self.pending:
                raise ValueError("请先停止观察，再修改配置")
            config = validate_config(self.config, patch)
            if self.runtime:
                _save_setting(self.runtime / "config.json", config)
            self.config = config
            self.detector = self._new_detector()
            self.detector_state = self.detector.process([], now=self.clock())

    def acknowledge(self):
        with self.lock:
            if self.alarm["active"] and self.alarm["kind"] == "global_refresh":
                return self.acknowledge_refresh(self.alarm.get("eventId"))
            self._silence_alarm()

    def _silence_alarm(self):
        self.alarm["active"] = False
        self.alarm["snoozedUntil"] = None
        self.snooze_deadline = None
        self.notifier.acknowledge()
        self._sync_alarm_status()

    def acknowledge_refresh(self, event_id):
        """Confirm exactly one refresh without interrupting the active sample."""
        with self.lock:
            if not isinstance(event_id, str) or not event_id or len(event_id) > 128:
                raise ValueError("请提供有效的刷新事件 eventId")
            # A delayed retry is a no-op, even if another event is now ringing.
            if event_id in self.acknowledged_refreshes:
                return
            if not (self.alarm["active"] and self.alarm["kind"] == "global_refresh"
                    and self.alarm.get("eventId") == event_id):
                raise ValueError("当前刷新事件已变化，请查看最新提醒后确认；本次未停止铃声或重置基线")
            now = self.clock()
            self.detector_state = self.detector.acknowledge_refresh(now=now)
            reset = copy.deepcopy(self.detector_state["baselineReset"])
            confirmation = {"acknowledgedAt": now, "baselineReset": reset}
            self.acknowledged_refreshes[event_id] = confirmation
            self.alarm.update(copy.deepcopy(confirmation))
            self._silence_alarm()
            existing = next((event for event in reversed(self.events) if event.get("id") == event_id), None)
            if existing is not None:
                existing.update(copy.deepcopy(confirmation))
                existing.update(active=False, sounding=False, nativeSounding=False, snoozedUntil=None)
            self._write_event({"kind": "refresh_acknowledged", "at": now, "eventId": event_id,
                               **confirmation})

    def set_alarm_settings(self, patch):
        with self.lock:
            settings = validate_alarm_settings(patch, previous=self.alarm_settings)
            if self.runtime:
                _save_setting(self.runtime / "alarm-settings.json", settings)
            self.alarm_settings = settings
            if hasattr(self.notifier, "set_settings"):
                self.notifier.set_settings(settings)
            elif hasattr(self.notifier, "set_volume"):
                self.notifier.set_volume(0 if settings["muted"] else settings["volumePercent"])
            self._sync_alarm_status()

    def snooze(self, seconds=60):
        with self.lock:
            if not number(seconds) or int(seconds) != seconds or not 1 <= seconds <= 3600:
                raise ValueError("稍后提醒时间必须是 1–3600 秒的整数")
            if not self.alarm["active"]:
                raise ValueError("当前没有可稍后提醒的闹钟")
            self.alarm["snoozedUntil"] = self.clock() + seconds
            self.snooze_deadline = self.monotonic() + seconds
            if hasattr(self.notifier, "pause"):
                self.notifier.pause()
            else:
                self.notifier.acknowledge()
            self._sync_alarm_status()

    def ring_now(self):
        with self.lock:
            if not self.alarm["active"]:
                raise ValueError("当前提醒已停止；可用测试铃声检查声音")
            self.snooze_deadline = None
            self.alarm["snoozedUntil"] = None
            if hasattr(self.notifier, "resume"):
                self.notifier.resume()
            else:
                self.notifier.activate(self.alarm["title"], self.alarm["message"])
            self._sync_alarm_status()

    def _sync_alarm_status(self):
        quiet_now = in_quiet_hours(self.alarm_settings, self.clock())
        quiet_suppressed = quiet_now and self.alarm.get("kind") != "test"
        if self.alarm["active"] and quiet_suppressed:
            if hasattr(self.notifier, "pause"):
                self.notifier.pause()
            else:
                self.notifier.acknowledge()
        audible = (not self.alarm_settings.get("muted", False)
                   and self.alarm_settings["volumePercent"] > 0
                   and not quiet_suppressed)
        status = self.notifier.status() if hasattr(self.notifier, "status") else {
            "sounding": self.alarm["active"] and self.snooze_deadline is None and audible,
            "soundError": None}
        self.alarm["soundError"] = status.get("soundError")
        self.alarm["notificationError"] = status.get("notificationError")
        self.alarm["quietHoursActive"] = quiet_now
        repeat_completed = bool(status.get("repeatCompleted"))
        self.alarm["sounding"] = self.alarm["active"] and self.snooze_deadline is None and audible and not repeat_completed
        self.alarm["nativeSounding"] = bool(status.get("sounding")) and self.alarm["sounding"]

    def _alarm_tick(self):
        if self.alarm["active"] and self.snooze_deadline is not None and self.monotonic() >= self.snooze_deadline:
            self.ring_now()
        else:
            self._sync_alarm_status()

    def test_alarm(self):
        with self.lock:
            if self.alarm["active"] and self.alarm["kind"] != "test":
                raise ValueError("当前有真实提醒，请先处理；测试铃声不会覆盖真实提醒")
            self._alert("test", "课程观察测试提醒", "持续声音测试。点击“我已看到”停止声音。")

    def state(self):
        with self.lock:
            self._alarm_tick()
            self.detector_state = self.detector.process([], now=self.clock())
            warnings = list(self.detector_state.get("warnings", []))
            if not self.detector_state.get("coverage", {}).get("valid", 0):
                warnings.append("尚无有效教学班样本，首次读取将建立人数基线。")
            if self.scope.get("partial"):
                warnings.append("当前保留的是部分扫描范围；未出现的教学班不会按零人处理。")
            self.detector_state["warnings"] = warnings
            return copy.deepcopy({
                "running": self.running, "connected": self.peer is not None,
                "compatible": self.compatible, "protocol": BRIDGE_PROTOCOL,
                "extensionProtocol": self.extension_protocol, "configMigrated": self.config_migrated,
                "extensionVersion": self.extension_version,
                "authPaused": self.auth_paused, "lastSuccess": self.last_success,
                "lastError": self.last_error, "config": self.config, "detector": self.detector_state,
                "lastCycle": self.last_cycle, "recovery": self.recovery,
                "retryInSeconds": max(0, self.next_sample - self.monotonic()) if self.running and not self.pending else None,
                "scope": self.scope, "alarm": self.alarm, "events": self.events, "token": self.token,
                "alarmSettings": self.alarm_settings, "recoveredFiles": self.recovered_files,
                "baselineReset": self.detector_state.get("baselineReset"),
                "extensionId": self.extension_id, "version": VERSION,
                "extensionPath": str(ROOT / "extension"),
                "pending": {**{key: self.pending[key] for key in
                                ("id", "startedAt", "accepted_rows", "progressCount", "scanStatus", "lastProgressAt")},
                            "elapsedSeconds": max(0, self.monotonic() - self.pending["monotonic"])} if self.pending else None,
            })

    def _merge_event(self, latest):
        if not isinstance(latest, dict) or not latest.get("id"):
            return
        existing = next((event for event in reversed(self.events) if event.get("id") == latest["id"]), None)
        if existing is None or all(existing.get(key) == value for key, value in latest.items()):
            return
        existing.update(copy.deepcopy(latest))
        self._write_event({"kind": "event_update", "at": self.clock(), "event": latest})
        if self.alarm.get("eventId") == latest["id"]:
            for key in ("title", "message"):
                if key in latest:
                    self.alarm[key] = latest[key]

    def _process_observations(self, observations):
        if not isinstance(observations, list) or len(observations) > MAX_OBSERVATIONS:
            return 0, 1
        now = self.clock()
        dispatched_at = self.pending["startedAt"]
        complete, rejected = [], 0
        cutoff = (self.detector_state.get("baselineReset") or {}).get("at")
        for row in observations:
            if not isinstance(row, dict):
                rejected += 1
                continue
            timestamp = row.get("selectionAt")
            if cutoff is not None and number(timestamp) and timestamp <= cutoff:
                # A pending browser batch may arrive after its refresh was
                # acknowledged. It neither renews a baseline nor fails a scan.
                self.pending["ignored_rows"] += 1
                continue
            limits = {"id": 32, "code": 30, "className": 160, "name": 200, "category": 100}
            if not all(isinstance(row.get(key), str) and len(row[key]) <= limit for key, limit in limits.items()):
                rejected += 1
                continue
            row_id = row["id"]
            if not re.fullmatch(r"[A-Fa-f0-9]{32}", row_id) or not re.fullmatch(r"[A-Za-z0-9]{2,30}", row["code"]) or row["code"] not in row["className"]:
                rejected += 1
                continue
            selection = normalize_count(row.get("selection"))
            display_state = row.get("displayState", "unknown")
            if not isinstance(display_state, str) or display_state not in {"full", "numeric", "unknown"}:
                rejected += 1
                continue
            display_without_count = display_state in {"full", "unknown"} and row.get("selection") is None
            if (selection is None and not display_without_count) or not number(timestamp) or not dispatched_at - 5 <= timestamp <= now + 5:
                rejected += 1
                continue
            if row_id not in self.pending["accepted_ids"] and len(self.pending["accepted_ids"]) >= MAX_OBSERVATIONS:
                rejected += 1
                continue
            complete.append({**{key: row[key] for key in limits}, "selection": selection,
                             "selectionAt": timestamp, "displayState": display_state})
            self.pending["accepted_ids"].add(row_id)
        if complete:
            self.detector_state = self.detector.process(complete, now=now)
            meaningful = sum(row["selection"] is not None or row["displayState"] == "full" for row in complete)
            if meaningful:
                self.last_success = now
                self.pending["accepted_rows"] += meaningful
                self.pending["lastProgressAt"] = now
                if self.last_error and any(
                    (row["selection"] is not None or row["displayState"] == "full")
                    and row["selectionAt"] >= self.last_error["at"] for row in complete
                ):
                    self.pending["recoveryErrorId"] = self.last_error.get("id")
                    if self.recovery["readingResumedAt"] is None:
                        self.recovery["readingResumedAt"] = now
            event = self.detector_state.get("event")
            if event:
                self._alert("global_refresh", event.get("title", "全局刷新已发生"),
                            event.get("message", "已观察到教学班选课人数下降。"), details=event)
            self._merge_event(self.detector_state.get("latestEvent"))
        return sum(row["selection"] is not None or row["displayState"] == "full" for row in complete), rejected

    def _matching_cycle(self, peer, result):
        return self.compatible and peer is self.peer and self.pending is not None and result.get("id") == self.pending["id"]

    def _auth_error(self, errors):
        auth = next((error for error in errors if error.get("kind") == "auth"), None)
        if not auth:
            return False
        self.running = False
        self.auth_paused = True
        self._cancel_pending(reason="auth", outcome="failed")
        self._failure("auth", "学校登录已失效，请在浏览器中人工重新登录，然后点击开始。" + str(auth.get("message", ""))[:300])
        return True

    @staticmethod
    def _errors(result):
        errors = result.get("errors", [])
        if not isinstance(errors, list) or len(errors) > 100 or any(not isinstance(error, dict) for error in errors):
            return [{"kind": "dom", "message": "扩展返回的错误列表格式不正确"}]
        return errors

    def receive_progress(self, peer, message):
        with self.lock:
            if not self._matching_cycle(peer, message):
                return False
            self._accept_progress_metadata(message)
            errors = self._errors(message)
            if self._auth_error(errors):
                return True
            count, rejected = self._process_observations(message.get("observations", []))
            if count:
                self.pending["progressCount"] += 1
            if rejected:
                self.pending["invalid_rows"] += rejected
            self.pending["errors"].extend(errors[:max(0, 100 - len(self.pending["errors"]))])
            return True

    def receive_result(self, peer, result):
        with self.lock:
            if not self._matching_cycle(peer, result):
                return False
            self._accept_progress_metadata(result)
            errors = self._errors(result)
            observations = result.get("observations", [])
            if not observations and errors and all(error.get("kind") == "busy" for error in errors):
                if self.busy_since is None:
                    self.busy_since = self.monotonic()
                if self.monotonic() - self.busy_since >= self.config["sampleTimeoutSeconds"]:
                    self._finish_cycle("failed", "timeout")
                    self.pending = None
                    self.running = False
                    self._failure("timeout", "上一轮查询一直未结束，观察已暂停。请检查专用监测页后重新开始。")
                else:
                    self._finish_cycle("partial", "busy")
                    self.pending = None
                    self.next_sample = self.monotonic() + 2
                return True
            self.busy_since = None
            if self._auth_error(errors):
                return True
            count, rejected = self._process_observations(observations)
            accepted = self.pending["accepted_rows"]
            ignored = self.pending["ignored_rows"]
            rejected += self.pending["invalid_rows"]
            errors = (errors + self.pending["errors"])[:100]
            reason = result.get("completionReason", "complete")
            if not isinstance(reason, str) or reason not in {"complete", "budget"}:
                errors.append({"kind": "dom", "message": "扩展返回的结束原因无效"})
                reason = "error"
            if errors:
                first = errors[0]
                kind = first.get("kind", "dom")
                if not isinstance(kind, str) or kind not in {"network", "dom", "rate_limit", "busy"}:
                    kind = "dom"
                self._finish_cycle("failed", "error")
                self._failure(kind, str(first.get("message", "课程查询未完成"))[:1000])
            elif rejected:
                self._finish_cycle("failed", "error")
                self._failure("dom", "本轮部分教学班数据无效；无效或缺失人数不会记为零。")
            elif not accepted and not ignored:
                self._finish_cycle("failed", "budget" if reason == "budget" else "error")
                self._failure("dom", "本轮查询预算已用尽，仍未取得有效教学班读数；将降低频率重试。"
                              if reason == "budget" else "本轮没有取得有效教学班人数，未建立或更新基线。")
            else:
                partial = reason == "budget" or (isinstance(result.get("scope"), dict) and result["scope"].get("partial") is True)
                self._finish_cycle("partial" if partial else "complete", reason, partial=partial)
                self._complete_recovery(self.pending)
            self.pending = None
            delay = self.config["intervalSeconds"]
            if self.failures:
                delay = max(15, delay)
                transient_first = self.failures == 1 and self.last_error and self.last_error["kind"] in {"dom", "network"}
                if not transient_first:
                    delay = min(300, delay * 2 ** min(self.failures, 4))
            else:
                delay = self._jittered_delay(delay)
            self.next_sample = self.monotonic() + delay
            return True

    def tick(self):
        with self.lock:
            self._alarm_tick()
            now = self.monotonic()
            peer = self.peer
            if peer and now - self.last_pong >= 60:
                peer.close(1001, "heartbeat timeout")
                self.disconnect(peer)
                return
            if peer and now >= self.next_ping:
                self.next_ping = now + 20
                try:
                    peer.send_json({"type": "ping", "at": self.clock()})
                except OSError:
                    self.disconnect(peer)
                    peer.close()
                    return
            if not self.running or not peer or not self.compatible:
                return
            if self.pending:
                if now - self.pending["monotonic"] >= self.config["sampleTimeoutSeconds"]:
                    self._cancel_pending(reason="timeout", outcome="failed")
                    self.running = False
                    self._failure("timeout", "本轮课程查询超时，观察已暂停。请确认浏览器页面后重新开始；旧数据不会当作最新数据。")
                return
            if now < self.next_sample:
                return
            sample_id = secrets.token_hex(12)
            self.pending = {"id": sample_id, "startedAt": self.clock(), "monotonic": now,
                            "accepted_rows": 0, "progressCount": 0, "accepted_ids": set(),
                            "invalid_rows": 0, "ignored_rows": 0, "errors": [],
                            "scope": None, "scanStatus": None, "lastProgressAt": None,
                            "recoveryErrorId": None}
            try:
                peer.send_json({"type": "sample", "id": sample_id, "config": copy.deepcopy(self.config)})
            except OSError:
                self.disconnect(peer)
                peer.close()

    def run_scheduler(self):
        if self.scheduler:
            return
        def loop():
            while not self.closed.wait(0.25):
                try:
                    self.tick()
                except Exception as exc:
                    with self.lock:
                        self.running = False
                        self._cancel_pending(reason="error", outcome="failed")
                        self._failure("internal", f"本地观察服务异常，已停止：{type(exc).__name__}")
        self.scheduler = threading.Thread(target=loop, daemon=True, name="watch-scheduler")
        self.scheduler.start()

    def close(self):
        self.closed.set()
        with self.lock:
            self.running = False
            if self.peer:
                self.peer.close(1001, "server shutdown")
                self.peer = None
        if self.scheduler:
            self.scheduler.join(timeout=2)
        self.notifier.close()


class WebSocketError(Exception):
    pass


class WebSocketPeer:
    def __init__(self, connection, stream):
        self.connection, self.stream = connection, stream
        self.write_lock = threading.Lock()
        self.closed = False
        self.close_code = None
        self.close_reason = None
        self.frames_received = 0
        self.bytes_received = 0
        self.last_frame = None
        self.fragment = None
        self.fragmented_messages = 0

    def send_frame(self, opcode, payload=b""):
        if self.closed:
            raise OSError("websocket closed")
        length = len(payload)
        header = bytes([0x80 | opcode])
        if length < 126:
            header += bytes([length])
        elif length <= 65535:
            header += b"\x7e" + struct.pack("!H", length)
        else:
            header += b"\x7f" + struct.pack("!Q", length)
        with self.write_lock:
            self.connection.sendall(header + payload)

    def send_json(self, value):
        self.send_frame(1, json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8"))

    def _read(self, size):
        data = self.stream.read(size)
        if len(data) != size:
            raise EOFError()
        return data

    def _receive_frame(self):
        first, second = self._read(2)
        opcode, length = first & 15, second & 127
        self.last_frame = {"opcode": opcode, "bytes": None, "final": bool(first & 128), "masked": bool(second & 128)}
        if first & 112 or not second & 128:
            raise WebSocketError("unmasked or reserved frame")
        if opcode not in {0, 1, 8, 9, 10}:
            raise WebSocketError("unsupported opcode")
        if opcode >= 8 and (not first & 128 or length > 125):
            raise WebSocketError("fragmented or oversized control frame")
        if length == 126:
            length = struct.unpack("!H", self._read(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", self._read(8))[0]
        self.last_frame["bytes"] = length
        if length > MAX_FRAME or (opcode >= 8 and length > 125):
            raise WebSocketError("frame too large")
        if opcode == 0 and self.fragment is None:
            raise WebSocketError("continuation without a message")
        if opcode == 1 and self.fragment is not None:
            raise WebSocketError("new message before final continuation")
        # Bound the complete message before reading or allocating its next part.
        # Fragmentation must not bypass the existing 1 MiB bridge limit.
        if opcode == 0 and len(self.fragment) + length > MAX_FRAME:
            raise WebSocketError("message too large")
        mask = self._read(4)
        raw = self._read(length)
        self.frames_received += 1
        self.bytes_received += length
        return opcode, bytes(value ^ mask[index % 4] for index, value in enumerate(raw)), bool(first & 128)

    def receive(self):
        """Return a complete text message or an interleaved control frame.

        RFC 6455 section 5.4 permits arbitrary frame boundaries, including in
        the middle of a UTF-8 character. Control frames remain immediately
        visible to the handler while the data message is being assembled.
        """
        try:
            while True:
                opcode, payload, final = self._receive_frame()
                if opcode >= 8:
                    if opcode == 8:
                        self.fragment = None
                    return opcode, payload
                if opcode == 1:
                    if final:
                        payload.decode("utf-8")
                        return 1, payload
                    self.fragment = bytearray(payload)
                else:
                    self.fragment.extend(payload)
                    if final:
                        message = bytes(self.fragment)
                        self.fragment = None
                        message.decode("utf-8")
                        self.fragmented_messages += 1
                        return 1, message
        except (OSError, EOFError, ValueError, WebSocketError):
            self.fragment = None
            raise

    def close(self, code=1000, reason=""):
        if self.closed:
            return
        self.close_code, self.close_reason = code, reason
        try:
            self.send_frame(8, struct.pack("!H", code) + reason.encode("utf-8")[:100])
        except OSError:
            pass
        self.closed = True
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.connection.close()
        except OSError:
            pass


def strict_json(data):
    def reject(value):
        raise ValueError("nonfinite JSON number")
    value = json.loads(data, parse_constant=reject)
    if not isinstance(value, dict):
        raise ValueError("expected object")
    return value


class Handler(BaseHTTPRequestHandler):
    server_version = "CourseWatch/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass  # Tokens and request bodies never go into access logs.

    def handle_one_request(self):
        # A keep-alive client may close while we wait for the next request line.
        self.raw_requestline = None
        try:
            super().handle_one_request()
        except (ConnectionResetError, ConnectionAbortedError):
            if self.raw_requestline is not None:
                raise
            self.close_connection = True

    def _local_host(self):
        return self.headers.get("Host") in self.server.allowed_hosts

    def _same_origin(self, require=False):
        if not self._local_host():
            return False
        origin = self.headers.get("Origin")
        if origin is not None and origin not in self.server.allowed_origins:
            return False
        if require and origin not in self.server.allowed_origins:
            return False
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            return False
        referer = self.headers.get("Referer")
        if referer:
            parts = urlsplit(referer)
            if f"{parts.scheme}://{parts.netloc}" not in self.server.allowed_origins:
                return False
        return True

    def _reply(self, code, value, content_type="application/json; charset=utf-8"):
        data = json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8") if isinstance(value, dict) else value
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("Referrer-Policy", "same-origin")
        if self.close_connection:
            self.send_header("Connection", "close")
        try:
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # A newer dashboard refresh can abort this response in flight.
            # Never replay an already applied command on a closed connection.
            self.close_connection = True

    def do_GET(self):
        if self.path == "/bridge":
            self._websocket()
            return
        if not self._same_origin():
            self._reply(403, {"error": "same-origin requests only"})
            return
        if self.path == "/api/health":
            self._reply(200, {"product": "sjtu-course-watch", "version": VERSION, "protocol": BRIDGE_PROTOCOL})
            return
        if urlsplit(self.path).path == "/api/state":
            controller = self.server.controller
            version = parse_qs(urlsplit(self.path).query).get("catalogVersion", [None])[0]
            self._reply(200, controller.state(catalog_version=version) if hasattr(controller, "catalog") else controller.state())
            return
        if self.path == "/assets/alarm.wav":
            audio_path = ROOT / "audio" / "alarm.wav"
            if audio_path.is_file():
                self._reply(200, audio_path.read_bytes(), "audio/wav")
            else:
                self._reply(404, {"error": "alarm sound not found"})
            return
        path = urlsplit(self.path).path
        relative = "index.html" if path == "/" else path.removeprefix("/static/") if path.startswith("/static/") else path.lstrip("/")
        candidate = (self.server.static_root / relative).resolve()
        if not candidate.is_relative_to(self.server.static_root) or not candidate.is_file():
            self._reply(404, {"error": "not found"})
            return
        types = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml"}
        if candidate.suffix not in types:
            self._reply(404, {"error": "not found"})
            return
        self._reply(200, candidate.read_bytes(), types[candidate.suffix])

    def do_POST(self):
        if not self._same_origin(require=True) or not self.server.controller.authenticated(self.headers.get("X-Watch-Token")):
            # Closing a Windows socket with an unread request body can reset the
            # connection before the client receives our 403. Discard only a
            # bounded, explicitly sized body, without parsing or executing it.
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not self.headers.get("Transfer-Encoding") and 0 <= length <= MAX_BODY:
                    self.connection.settimeout(1)
                    self.rfile.read(length)
            except (ValueError, OSError):
                pass
            self.close_connection = True
            self._reply(403, {"error": "origin or pairing token rejected"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            limit = MAX_TARGET_BODY if self.path == "/api/targets" else MAX_BODY
            if self.headers.get("Transfer-Encoding") or length < 0 or length > limit:
                raise ValueError("invalid body size")
            if not self.headers.get("Content-Type", "").startswith("application/json"):
                raise ValueError("application/json required")
            self.connection.settimeout(5)
            payload = strict_json(self.rfile.read(length) or b"{}")
            self.connection.settimeout(10)
            controller = self.server.controller
            if self.path == "/api/translate" and hasattr(controller, "translate_text"):
                try:
                    self._reply(200, {"translations": controller.translate_text(payload)})
                except (RuntimeError, ImportError, OSError):
                    self._reply(503, {"error": "Offline translation unavailable"})
                return
            if self.path == "/api/quit":
                if payload:
                    raise ValueError("this command does not accept parameters")
                if hasattr(controller, "request_window_close"):
                    controller.request_window_close()
                    self._reply(200, {"deferred": True})
                    return
                controller.stop()
                if hasattr(controller, "activity"):
                    controller.acknowledge(controller.alarm.get("eventId") if controller.alarm.get("kind") == "availability" else None)
                else:
                    controller.acknowledge()
                self._reply(200, {"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            elif self.path == "/api/session/check" and hasattr(controller, "check_session"):
                if set(payload) - {"action"}:
                    raise ValueError("连接参数无效")
                controller.check_session(payload.get("action", "check"))
            elif self.path == "/api/config":
                controller.configure(payload.get("config", payload))
            elif self.path in {"/api/catalog/sync", "/api/catalog/cancel", "/api/targets"} and hasattr(controller, "sync_catalog"):
                if self.path == "/api/targets":
                    controller.set_targets(payload)
                elif self.path == "/api/catalog/sync":
                    if set(payload) - {"refreshDetails"} or not isinstance(payload.get("refreshDetails", False), bool):
                        raise ValueError("目录更新参数无效")
                    controller.sync_catalog(refresh_details=payload.get("refreshDetails", False))
                else:
                    if payload:
                        raise ValueError("this command does not accept parameters")
                    controller.cancel_catalog()
            elif self.path == "/api/ack-open" and hasattr(controller, "acknowledge_and_open"):
                if set(payload) != {"eventId"}:
                    raise ValueError("确认提醒只接受 eventId")
                controller.acknowledge_and_open(payload["eventId"])
            elif self.path == "/api/ack" and hasattr(controller, "activity"):
                if set(payload) == {"kind", "at"}:
                    controller.acknowledge_notice(payload["kind"], payload["at"])
                elif not payload or set(payload) == {"eventId"}:
                    controller.acknowledge(payload.get("eventId"))
                else:
                    raise ValueError("确认提醒参数无效")
            elif self.path == "/api/alarm-settings":
                controller.set_alarm_settings(payload)
            elif self.path == "/api/ack-refresh":
                if set(payload) != {"eventId"}:
                    raise ValueError("刷新确认只接受 eventId")
                controller.acknowledge_refresh(payload["eventId"])
            elif self.path == "/api/snooze":
                if set(payload) != {"seconds"}:
                    raise ValueError("稍后提醒只接受 seconds")
                controller.snooze(payload["seconds"])
            elif self.path in {"/api/start", "/api/stop", "/api/ack", "/api/test-alarm", "/api/ring-now"}:
                if payload:
                    raise ValueError("this command does not accept parameters")
                {"/api/start": controller.start, "/api/stop": controller.stop,
                 "/api/ack": controller.acknowledge, "/api/test-alarm": controller.test_alarm,
                 "/api/ring-now": controller.ring_now}[self.path]()
            else:
                self._reply(404, {"error": "unknown command"})
                return
            self._reply(200, {"ok": True, **controller.state()})
        except (ValueError, TypeError, UnicodeError, socket.timeout) as exc:
            self.close_connection = True
            self._reply(400, {"error": str(exc)[:300]})

    def _websocket(self):
        origin = self.headers.get("Origin", "")
        extension = re.fullmatch(r"chrome-extension://([a-p]{32})", origin)
        try:
            key = self.headers.get("Sec-WebSocket-Key", "")
            valid_key = len(base64.b64decode(key, validate=True)) == 16
        except (ValueError, TypeError):
            valid_key = False
        if (not self._local_host() or not extension or not valid_key
                or self.headers.get("Upgrade", "").lower() != "websocket"
                or "upgrade" not in {item.strip().lower() for item in self.headers.get("Connection", "").split(",")}
                or self.headers.get("Sec-WebSocket-Version") != "13"):
            self._reply(403, {"error": "invalid extension websocket handshake"})
            return
        accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()).decode("ascii")
        self.send_response(101)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        self.wfile.flush()
        self.close_connection = True
        peer = WebSocketPeer(self.connection, self.rfile)
        controller = self.server.controller
        registered = False
        diagnostic = {"phase": "hello", "outcome": "closed"}
        try:
            self.connection.settimeout(5)
            opcode, payload = peer.receive()
            if opcode != 1 or len(payload) > 4096:
                raise WebSocketError("hello required")
            hello = strict_json(payload)
            if hello.get("type") != "hello" or not controller.authenticated(hello.get("token")):
                peer.close(1008, "authentication failed")
                return
            self.connection.settimeout(None)
            controller.connect(peer, extension.group(1), hello.get("protocol"), hello.get("version"))
            registered = True
            diagnostic["phase"] = "receiving"
            peer.send_json({"type": "hello_ack", "connected": True, "compatible": controller.compatible,
                            "protocol": BRIDGE_PROTOCOL, "version": VERSION,
                            "message": "" if controller.compatible else "扩展版本不兼容，请重新加载课程观察扩展。"})
            while not peer.closed:
                opcode, payload = peer.receive()
                if opcode == 8:
                    diagnostic["outcome"] = "remote_close"
                    diagnostic["remoteCode"] = struct.unpack("!H", payload[:2])[0] if len(payload) >= 2 else None
                    break
                if opcode == 9:
                    peer.send_frame(10, payload)
                    continue
                if opcode == 10:
                    controller.heartbeat(peer)
                    continue
                message = strict_json(payload)
                kind = message.get("type")
                if kind == "sample_result":
                    controller.receive_result(peer, message)
                elif kind == "sample_progress":
                    controller.receive_progress(peer, message)
                elif kind == "pong":
                    controller.heartbeat(peer)
                elif kind == "ping":
                    controller.heartbeat(peer)
                    peer.send_json({"type": "pong", "at": controller.clock()})
                else:
                    raise WebSocketError("unsupported command")
        except (WebSocketError, ValueError, UnicodeError) as exc:
            diagnostic.update(outcome="protocol_error", errorType=type(exc).__name__)
            if isinstance(exc, WebSocketError):
                diagnostic["protocolError"] = str(exc)[:100]
            peer.close(1008, "invalid bridge message")
        except (OSError, EOFError) as exc:
            diagnostic.update(outcome="transport_error", errorType=type(exc).__name__,
                              errno=getattr(exc, "errno", None), winerror=getattr(exc, "winerror", None))
        finally:
            if registered:
                with controller.lock:
                    controller._event({"kind": "bridge_diagnostic", "title": "浏览器连接诊断",
                        "message": "浏览器连接结束；技术信息不包含课程正文或凭据。",
                        "transport": {**diagnostic, "localCode": peer.close_code,
                            "localReason": peer.close_reason, "frames": peer.frames_received,
                            "bytes": peer.bytes_received, "lastFrame": peer.last_frame,
                            "fragmentedMessages": peer.fragmented_messages,
                            "heartbeatAgeSeconds": max(0, round(controller.monotonic() - controller.last_pong, 1))}})
                controller.disconnect(peer)
            peer.close()


class WatchServer(ThreadingHTTPServer):
    daemon_threads = True
    # Windows SO_REUSEADDR can join an existing listener. Keep this endpoint
    # exclusive even when an unrelated program already owns the requested port.
    allow_reuse_address = sys.platform != "win32"
    request_queue_size = 16

    def server_bind(self):
        if sys.platform == "win32":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, controller, port=17321, static_root=None):
        self.controller = controller
        self.static_root = Path(static_root or ROOT / "web").resolve()
        self.slots = threading.BoundedSemaphore(32)
        super().__init__(("127.0.0.1", port), Handler)
        actual_port = self.server_address[1]
        self.allowed_hosts = {f"127.0.0.1:{actual_port}", f"localhost:{actual_port}"}
        self.allowed_origins = {f"http://{host}" for host in self.allowed_hosts}

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(10)
        return connection, address

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            request.close()
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


def main(argv=None):
    from .platform_paths import runtime_path
    parser = argparse.ArgumentParser(description="交大课程只读观察服务（仅本机）")
    parser.add_argument("--no-audio", action="store_true", help="禁用重复提示音，保留本地状态及系统通知")
    parser.add_argument("--runtime", type=Path, default=runtime_path(), help="本机私有数据目录")
    parser.add_argument("--port", type=int, default=17321, help="本机端口（默认 17321）")
    args = parser.parse_args(argv)
    from .instance import own_runtime
    with own_runtime(args.runtime) as primary:
        if not primary:
            raise RuntimeError("选课助手正在使用此数据目录。")
        return _serve(args)


def _serve(args):
    from .platform_paths import export_extension
    from .product import ProductController
    export_extension(args.runtime)
    def stop_signal(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop_signal)
    controller = ProductController(runtime=args.runtime, notifier=NativeAlarm(no_audio=args.no_audio))
    server = None
    try:
        server = WatchServer(controller, port=args.port)
        controller.run_scheduler()
        print(f"课程观察服务：http://127.0.0.1:{args.port}（连接扩展后，先读取目录并选择监测对象）", flush=True)
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        controller.close()
        if server:
            server.server_close()


if __name__ == "__main__":
    main()
