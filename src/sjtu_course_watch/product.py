"""Product workflow layered over the proven local transport and alarm service."""
from __future__ import annotations

import copy
import hashlib
import json
import re
import secrets

from .catalog import Catalog, context as normalize_context, cache_signature, text
from .server import (Controller, MAX_OBSERVATIONS, SELECTION_URL, atomic_json, normalize_count,
                    normalize_scan_status, normalize_scope, number, VERSION)


class ProductController(Controller):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.school_retry_at = self.monotonic()
        self.state_epoch = secrets.token_hex(8)
        self.activity = "idle"
        self.session = {"status": "unknown", "contextKey": None, "checkedAt": None,
                        "message": "请先点击“连接学校”，确认登录后使用课程库。"}
        self.catalog = Catalog()
        self.catalog_run_id = None
        self.monitor_run_id = None
        self.monitor_started_mono = None
        self.monitor_elapsed = 0.0
        self.session_run_id = None
        self.session_action = "check"
        self.work_page = None
        self.targets = {"categoryIds": [], "classIds": [], "resolvedCount": 0}
        self.selected_ids = set()
        self.sweep_ids = set()
        self.sweep_epoch = 0
        self.unconfirmed_ids = set()
        self.observations = {}
        self.acknowledged_events = set()
        self.storage_error = None
        self.catalog_cache = {}
        self.catalog_cache_context = None
        self.catalog_context_confirmed = False
        self.catalog_progress = {"reused": 0, "fetched": 0}
        self.catalog_progress_ids = set()
        if self.runtime:
            self._load_local("school-wait", self._restore_school_wait)
            self._load_local("catalog", self.catalog.load)
            if "catalog" in self.recovered_files:
                self.catalog = Catalog()
                self.catalog.error = "上次目录未能完整恢复，请重新读取。"
            if self.catalog.context and self.catalog.status in {"complete", "partial"}:
                self._load_local("targets", self._restore_targets)

    def _restore_targets(self, saved):
        if saved.get("contextKey") != self.catalog.context["key"]:
            return
        # The new catalog may have reached disk just before targets.json failed.
        # Only reconcile same-context data against a completed sweep.
        self.targets, recovered = self.catalog.resolve_draft(saved["targets"], allow_removed=True)
        if self.catalog.status == "complete":
            self.selected_ids = recovered
            if any(saved["targets"][key] != self.targets[key] for key in ("categoryIds", "classIds")):
                self._persist_targets()

    def _persist_targets(self):
        if self.runtime:
            try:
                atomic_json(self.runtime / "targets.json", {
                    "contextKey": (self.catalog.context or {}).get("key"),
                    "targets": {key: self.targets[key] for key in ("categoryIds", "classIds")}})
            except OSError:
                self.storage_error = "监测队列无法保存，请检查本机数据目录。"

    def _reconcile_targets(self):
        if self.catalog.status != "complete":
            return
        value = {"categoryIds": [key for key in self.targets["categoryIds"] if key in self.catalog.categories],
                 "classIds": [key for key in self.targets["classIds"] if key in self.catalog.courses]}
        self.targets, self.selected_ids = self.catalog.resolve(value)
        self._persist_targets()

    def _persist_catalog(self):
        if self.runtime:
            atomic_json(self.runtime / "catalog.json", self.catalog.snapshot(detached=False), compact=True)

    def _save_interrupted_catalog(self):
        # Disk failures must not block cancellation, logout or alarm handling.
        try:
            self._persist_catalog()
        except OSError:
            self.storage_error = "本机目录无法保存，请检查用户数据目录的权限与可用空间。"

    def _write_event(self, event):
        try:
            super()._write_event(event)
        except OSError:
            self.storage_error = "本机日志无法写入，请检查用户数据目录的权限与可用空间。"

    def _failure(self, kind, message):
        if kind == "internal":
            self.activity = "idle"
            if self.catalog.status == "syncing":
                self.catalog.status = "partial"
                self.catalog_run_id = None
        return super()._failure(kind, message)

    def _invalidate_catalog_run(self, message):
        """A lost batch acknowledgement invalidates the browser's cursor."""
        self.catalog.status = "error"
        self.catalog.error = str(message)[:500]
        self.catalog_run_id = None
        self._cancel_pending("catalog_interrupted", "failed")
        self.activity = "idle"
        self._finish_monitor_timer()
        self.running = False
        self._save_interrupted_catalog()

    def _check_school_wait(self):
        if self.monotonic() < self.school_retry_at:
            raise ValueError("学校要求稍后再试，请等待倒计时结束。")

    def _ready(self):
        if self.peer is None or not self.compatible:
            raise ValueError("请先连接本版浏览器组件，完成配对后再继续")
        if self.alarm["active"]:
            raise ValueError("请先确认并关闭当前提醒")

    def check_session(self, action="check"):
        with self.lock:
            if action not in {"check", "open"}:
                raise ValueError("连接操作无效")
            if self.activity != "idle" or self.pending:
                raise ValueError("请先结束当前任务")
            self._check_school_wait()
            if self.alarm["active"] and self.alarm.get("kind") not in {"availability", "test"}:
                self._silence_alarm()
            self._ready()
            self.session_run_id = secrets.token_hex(16)
            self.session_action = action
            self.work_page = None
            self.activity = "session"
            self.observations.clear()
            self.session.pop("accountLabel", None)
            self.session.pop("term", None)
            self.session.update(status="checking", contextKey=None, checkedAt=None, message="正在核验学校登录，不读取课程库。")
            self.auth_paused = False
            self.last_error = None
            self.next_sample = self.monotonic()

    def _change_catalog_scope(self, ctx, proof=None):
        previous = self.catalog.context or {}
        # Older catalogs stored only a digest of account + term + round.
        # Compare that exact digest, never the visible masked student label.
        if previous.get("accountKey"):
            matched = ctx.get("accountKey") == previous["accountKey"]
        else:
            matched = bool(ctx.get("accountKey") and previous.get("round") and proof == previous.get("key"))
        same_term = bool(matched and ctx["term"] and ctx["term"] == previous.get("term"))
        self._reset_context()
        if same_term:
            # Keep the directory for browsing, but eligibility and seats must be rechecked.
            self.catalog.begin_refresh()
            self.catalog.status = "partial"
        else:
            self.catalog = Catalog()
        self.catalog.context = ctx
        return same_term

    def _session_result(self, message):
        errors = self._errors(message)
        # Authentication and connectivity failures take precedence over a
        # generic page notice, regardless of the order reported by the reader.
        priority = ("auth", "rate_limit", "network")
        errors = sorted(errors, key=lambda e: priority.index(e.get("kind"))
                        if e.get("kind") in priority else len(priority))
        page = message.get("workPage")
        if isinstance(page, dict) and page.get("state") in {"selection", "login", "other"}:
            self.work_page = {"state": page["state"]}
        try:
            if errors:
                raise ValueError(str(errors[0].get("message", "学校连接检查失败"))[:300])
            if message.get("catalog") is not None or message.get("observations") or message.get("completionReason") != "complete":
                raise ValueError("连接检查返回了不匹配的数据，未采用")
            ctx = normalize_context(message.get("context"))
            changed = bool(self.catalog.context and ctx["key"] != self.catalog.context["key"])
            retained = changed and self._change_catalog_scope(ctx, message["context"].get("previousRoundKey"))
            self.catalog.context = ctx
            self._persist_catalog()
            self.work_page = {"state": "selection"}
            self.session = {"status": "valid", "contextKey": ctx["key"], "checkedAt": self.clock(),
                            "retainedRound": bool(retained),
                            "message": "同学期新轮次已开放，已保留课程库。请更新列表后重新选择监测目标。" if retained else
                            "连接已确认，账号或选课阶段已变化，请更新课程库。" if changed else
                            "学校连接已确认，可复用本机课程库。" if self.catalog.status == "complete" else "学校连接已确认，请读取课程库。"}
            self.auth_paused = False
            self.last_error = None
            self.failures = 0
            self._finish_cycle("complete", "session", False)
        except (ValueError, TypeError, OSError) as error:
            if isinstance(error, OSError):
                error = ValueError("无法保存课程列表，请检查磁盘空间和数据目录权限后重试。")
                kind = "storage"
            else:
                kind = errors[0].get("kind") if errors else "identity"
            status = {"auth": "expired", "identity": "identity_error", "context": "identity_error",
                      "version": "upgrade_required", "network": "connection_error"}.get(kind, "connection_error")
            self.session.update(status=status, checkedAt=self.clock(), message=str(error)[:300])
            self.auth_paused = status == "expired"
            self.last_error = {"kind": kind or "identity", "message": str(error)[:300], "at": self.clock()}
            self._finish_cycle("failed", "session")
        self.pending = None
        self.activity = "idle"
        self._finish_monitor_timer()
        self.running = False
        return True

    def _outside_period(self, identity=None):
        """A masked account may be known, but never authorize monitoring from a closure notice."""
        if self.activity == "catalog":
            self.catalog.status = "partial"
            self.catalog_run_id = None
            self._save_interrupted_catalog()
        self._finish_cycle("cancelled" if self.activity == "monitor" else "complete",
                           "outside_period", self.activity != "session")
        self.pending = None
        self._finish_monitor_timer()
        self.activity = "idle"
        self.running = self.auth_paused = False
        self.failures = 0
        self.last_error = None
        self.observations.clear()
        self.work_page = {"state": "selection"}
        self.session = {"status": "outside_period", "checkedAt": self.clock(), "contextKey": None,
                        "message": "学校页面显示当前不在选课阶段。开放后请重新检查，课程库和队列已保留。"}
        self._link_closed_account(identity)
        self._event({"kind": "school", "title": "当前不在选课阶段",
                     "message": "已暂停学校查询，开放后请重新检查。"})
        return True

    def _link_closed_account(self, identity):
        if isinstance(identity, dict):
            account, label = identity.get("accountKey"), identity.get("accountLabel")
            term = identity.get("term")
            term = term if isinstance(term, str) and re.fullmatch(r"\d{4}-\d{4}-[123]", term) else ""
            if (isinstance(account, str) and re.fullmatch("[0-9a-f]{64}", account)
                    and isinstance(label, str) and re.fullmatch(r"[A-Za-z0-9_-]{3}\*{5}[A-Za-z0-9_-]{3}", label)):
                old = self.catalog.context or {}
                if ((old.get("accountKey") and old["accountKey"] != account)
                        or (term and old.get("term") and old["term"] != term)):
                    self._reset_context()
                    self.catalog = Catalog()
                    self._save_interrupted_catalog()
                self.session.update(accountLabel=label, term=term,
                                    message="学校账号已关联，当前不在选课阶段。开放后请重新检查。")

    def sync_catalog(self, refresh_details=False):
        with self.lock:
            self._check_school_wait()
            self._ready()
            if self.session["status"] == "outside_period":
                raise ValueError("当前不在选课阶段，开放后请重新检查。")
            if self.activity in {"catalog", "monitor", "session"}:
                raise ValueError("请先停止当前读取或监测")
            self._cancel_pending()
            self.catalog_cache = {cid: cache_signature(c) for cid, c in self.catalog.courses.items() if c["detailsComplete"]}
            if refresh_details:
                self.catalog_cache = {}
            self.catalog_cache_context = self.catalog.context["key"] if self.catalog.context else None
            self.catalog_context_confirmed = False
            self.catalog_progress = {"reused": 0, "fetched": 0}
            self.catalog_progress_ids = set()
            # Only begin scheduling after the initial snapshot is durable.
            previous = self.catalog
            self.catalog = copy.copy(previous)
            self.catalog.categories = copy.deepcopy(previous.categories)
            self.catalog.begin_refresh()
            try:
                self._persist_catalog()
            except OSError as exc:
                self.catalog = previous
                raise ValueError("无法保存课程列表，请检查磁盘空间和数据目录权限后重试。") from exc
            self.observations.clear()
            self.catalog_run_id = secrets.token_hex(16)
            self.activity = "catalog"
            self._finish_monitor_timer()
            self.running = False
            self.auth_paused = False
            self.failures = 0
            self.last_error = None
            self.seen_alerts.clear()
            self.session.update(status="unknown", checkedAt=None, message="正在通过选课页确认登录并读取个人目录。")
            self.next_sample = self.monotonic()

    def cancel_catalog(self):
        with self.lock:
            if self.activity == "catalog":
                self.stop()

    def _reset_context(self):
        """Drop in-memory course data only after a verified context change."""
        self.events.clear()
        self.seen_alerts.clear()
        self.acknowledged_events.clear()
        if not self.alarm["active"]:
            self.alarm = self._empty_alarm()
        self.last_success = self.last_error = self.last_cycle = None
        self.recovery = {"errorAt": None, "readingResumedAt": None, "completedAt": None}
        self.monitor_elapsed = 0.0
        self.scope = {"categories": [], "rowsSeen": 0, "partial": True}
        self.catalog_cache = {}
        self.catalog_cache_context = None
        self.catalog_progress = {"reused": 0, "fetched": 0}
        self.catalog_progress_ids.clear()
        self.state_epoch = secrets.token_hex(8)

        self.targets = {"categoryIds": [], "classIds": [], "resolvedCount": 0}
        self.selected_ids = set()
        self.observations = {}
        self._persist_targets()

    def set_targets(self, value):
        with self.lock:
            if self.activity != "idle" or self.pending or self.alarm["active"]:
                raise ValueError("请先停止当前任务并关闭提醒，再选择监测对象")
            self.targets, self.selected_ids = self.catalog.resolve(value)
            self._persist_targets()

    def _finish_monitor_timer(self):
        if self.monitor_started_mono is not None:
            self.monitor_elapsed = max(0, self.monotonic() - self.monitor_started_mono)
            self.monitor_started_mono = None

    def start(self):
        with self.lock:
            self._check_school_wait()
            self._ready()
            if self.activity != "idle":
                raise ValueError("请先结束当前任务")
            if self.catalog.status != "complete" or self.session["status"] != "valid":
                raise ValueError("请先在当前登录下完整读取课程目录")
            if not self.selected_ids:
                raise ValueError("请至少选择一个有教学班的类别或一个教学班")
            self.activity, self.running = "monitor", True
            self.monitor_run_id = secrets.token_hex(16)
            self.sweep_ids.clear()
            self.unconfirmed_ids.clear()
            self.monitor_started_mono = self.monotonic()
            self.monitor_elapsed = 0.0
            self.auth_paused = False
            self.failures = 0
            self.last_error = None
            self.seen_alerts.clear()
            self.observations = {}
            self.next_sample = self.monotonic()

    def stop(self):
        with self.lock:
            if self.activity == "session":
                self._cancel_pending("cancelled", "cancelled")
                self.activity = "idle"
                self.session.update(status="unknown", message="已取消连接检查，课程库与目标草稿保留。")
                return
            if self.activity == "catalog" and self.catalog.status == "syncing":
                self.catalog.status = "partial"
                self._save_interrupted_catalog()
            self.activity = "alert" if self.alarm["active"] else "idle"
            self._finish_monitor_timer()
            self.running = False
            self._cancel_pending()
            self._persist_targets()

    def configure(self, patch):
        with self.lock:
            if self.activity in {"catalog", "monitor", "alert", "session"}:
                raise ValueError("请先停止当前任务并关闭提醒，再修改设置")
            # Keep the old persisted configuration schema for safe migration.
            super().configure(patch)

    def connect(self, peer, extension_id, protocol=None, version=None):
        with self.lock:
            if self.peer and self.peer is not peer and self.activity == "catalog":
                self._invalidate_catalog_run("浏览器连接被替换，部分批次无法确认，请重新读取目录。")
            super().connect(peer, extension_id, protocol, version)
            if version is not None and version != VERSION:
                self.compatible = False
            if not self.compatible:
                self._finish_monitor_timer()
                self.running = False
                self._cancel_pending("incompatible", "failed")
                self.activity = "idle"
                if self.catalog.status == "syncing":
                    self.catalog.status = "partial"
                self.session.update(status="unknown", message="浏览器组件与本机软件版本不匹配，请重新加载连接器。")

    def disconnect(self, peer):
        with self.lock:
            if self.peer is not peer:
                return
            was_catalog = self.activity == "catalog"
            if was_catalog:
                self._invalidate_catalog_run("浏览器连接中断，无法确认全部目录批次；请重新读取目录。")
            super().disconnect(peer)
            self.session.update(status="unknown", message="浏览器已断开；重新连接后必须收到新的页面数据才能确认登录。")
            if self.activity == "session":
                self.activity = "idle"
            if was_catalog:
                self._failure("disconnected", "浏览器连接中断，目录任务已停止；连接恢复后请重新读取目录。")

    def _accept_context(self, value):
        ctx = normalize_context(value)
        expected = self.catalog.context
        if expected and ctx["key"] != expected["key"] and self.activity == "catalog" and not self.catalog_context_confirmed:
            self._change_catalog_scope(ctx, value.get("previousRoundKey"))
            self.catalog.begin_refresh()
            expected = None
        if expected and ctx["key"] != expected["key"]:
            self._finish_monitor_timer()
            self.running = False
            self._cancel_pending("context_changed", "failed")
            self._change_catalog_scope(ctx)
            self._save_interrupted_catalog()
            self.activity = "idle"
            self.session = {"status": "context_changed", "contextKey": ctx["key"], "checkedAt": self.clock(),
                            "message": "学校账号、学期或选课轮次发生变化，请重新读取个人课程目录。"}
            self._failure("auth", self.session["message"])
            return False
        if self.activity == "catalog":
            self.catalog_context_confirmed = True
        self.catalog.context = ctx
        self.work_page = {"state": "selection"}
        self.session = {"status": "valid", "contextKey": ctx["key"], "checkedAt": self.clock(),
                        "message": "当前登录已通过学校页面读取确认。"}
        return True

    def _auth_error(self, errors):
        auth = next((error for error in errors if error.get("kind") in {"auth", "context", "identity", "version"}), None)
        if not auth:
            return False
        self._finish_monitor_timer()
        self.running = False
        self.auth_paused = True
        self._cancel_pending("auth", "failed")
        if self.catalog.status == "syncing":
            self.catalog.status = "partial"
            self._save_interrupted_catalog()
        self.observations = {}  # Keep the target draft, never reuse its old readings.
        self.activity = "idle"
        kind = auth.get("kind")
        self.auth_paused = kind == "auth"
        self.work_page = None
        status = "expired" if kind == "auth" else "upgrade_required" if kind == "version" else "identity_error"
        self.session.update(status=status, checkedAt=self.clock(), message=str(auth.get("message", "学校连接需重新检查"))[:300])
        self._failure(kind, self.session["message"])
        return True

    def _accept_catalog(self, message):
        batch = message.get("catalog")
        if batch is None:
            return 0
        if self.activity != "catalog":
            raise ValueError("监测轮次不能写入课程目录")
        if "context" not in message:
            raise ValueError("目录批次缺少账号上下文")
        # merge builds new indexes without changing retained records. Restore
        # the last committed indexes before the interruption handler persists
        # an error snapshot, including when the final batch pruned classes.
        previous = copy.copy(self.catalog)
        if self.catalog.merge(batch, self.clock()):
            try:
                self._persist_catalog()
            except OSError:
                self.catalog = previous
                raise
        for item in batch.get("courses", []):
            if item.get("detailsComplete") is False:
                continue
            if item["id"] not in self.catalog_progress_ids:
                self.catalog_progress_ids.add(item["id"])
                self.catalog_progress["reused" if item.get("reuse") else "fetched"] += 1
        count = sum(item.get("detailsComplete") is not False for item in batch.get("courses", []))
        self.pending["catalogBatches"] += 1
        self.pending["accepted_rows"] += count
        self.pending["lastProgressAt"] = self.clock()
        if count or batch.get("completedCategoryIds"):
            self.last_success = self.clock()
        return count

    def _accept_observations(self, rows):
        if not isinstance(rows, list) or len(rows) > MAX_OBSERVATIONS:
            raise ValueError("监测读数批次无效")
        if self.activity != "monitor":
            if rows:
                raise ValueError("目录读取不能触发监测提醒")
            return []
        available = []
        newest = {}
        conflicts = set()
        now = self.clock()
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("教学班读数无效")
            class_id = row.get("id")
            if not isinstance(class_id, str) or class_id not in self.selected_ids:
                continue  # Never expand the user's selected scope from a response.
            stamp = row.get("selectionAt")
            if not number(stamp) or not max(self.pending["startedAt"] - 5, now - 30) <= stamp <= now + 5:
                raise ValueError("收到过期教学班读数，本轮不会采用")
            selection, capacity = normalize_count(row.get("selection")), normalize_count(row.get("capacity"))
            state = row.get("displayState", "unknown")
            if state not in {"full", "numeric", "unknown"}:
                raise ValueError("教学班显示状态无效")
            known = self.catalog.courses[class_id]
            category_id = row.get("categoryId")
            if category_id not in known["categoryIds"]:
                raise ValueError("教学班读数的分类上下文与目录不一致")
            previous = self.observations.get(class_id)
            if previous and stamp <= previous["selectionAt"]:
                continue
            if any(field in row and text(row[field], limit, True) != known[field]
                   for field, limit in (("code", 40), ("className", 200))):
                raise ValueError("课程号或教学班名称与目录不一致，请更新课程列表后重试。")
            # Carry only human-readable fields from the same detail response.
            fresh = {field: text(row[field], limit) for field, limit in
                     (("teachers", 1000), ("schedule", 3000), ("location", 2000)) if field in row}
            candidate = (stamp, state, selection, capacity, fresh)
            current = newest.get(class_id)
            if not current or stamp > current[0]:
                newest[class_id] = candidate
                conflicts.discard(class_id)
            elif stamp == current[0] and current != candidate:
                conflicts.add(class_id)

        # A rejected batch must not leave a new count, success time or alert.
        if conflicts:
            raise ValueError("同一教学班的同时读数不一致，本批数据未采用。")
        for _, state, selection, capacity, _ in newest.values():
            if state == "numeric" and (selection is None or capacity is None or not 0 <= selection < capacity):
                raise ValueError("未满读数缺少有效人数与容量，不会触发提醒")
        for class_id, (stamp, state, selection, capacity, fresh) in newest.items():
            item = copy.deepcopy(self.catalog.courses[class_id])
            item.update(selection=selection, capacity=capacity, displayState=state, selectionAt=stamp)
            details = item["detailFields"]
            for field, label in (("teachers", "上课教师"), ("schedule", "上课时间"), ("location", "教学地点")):
                if field in fresh:
                    item[field] = details[label] = fresh[field]
            details.pop("已选/容量", None)
            for field, value in (("已选人数", selection), ("容量", capacity)):
                details[field] = str(value) if value is not None else "未能确认"
            self.observations[class_id] = item
            count_confirmed = (state == "unknown" and selection is not None
                               and capacity is not None and capacity > 0)
            if state == "unknown" and not count_confirmed:
                self.sweep_ids.discard(class_id)
                self.unconfirmed_ids.add(class_id)
                self.pending["accepted_ids"].discard(class_id)
                continue
            self.unconfirmed_ids.discard(class_id)
            self.sweep_ids.add(class_id)
            self.pending["accepted_ids"].add(class_id)
            self.pending["accepted_rows"] += 1
            self.pending["lastProgressAt"] = now
            self.last_success = now
            if state == "numeric":
                available.append(item)
        return available

    def _availability_alert(self, courses):
        # Freeze the event and stop all page work immediately. Acknowledgement
        # retains the queue; only an explicit new start can re-arm it.
        self._finish_monitor_timer()
        self.running = False
        self._cancel_pending("availability", "complete")
        self.activity = "alert"
        first = courses[0]
        teachers = first["teachers"].strip()
        if teachers.startswith("【"):
            roster = re.findall(r"【([^】]+)】", teachers)
            if roster:
                teachers = "、".join(roster)
        if re.fullmatch(r"[-—–－\s]+", teachers):
            teachers = ""
        message = f"{first['name']}  {teachers or '教师待定'}  {first['schedule'] or '时间待定'}，当前 {first['selection']}/{first['capacity']}。"
        if len(courses) > 1:
            message += f" 同批共 {len(courses)} 个目标教学班未满。"
        event = {"id": secrets.token_hex(16), "courses": courses}
        self._alert("availability", "目标教学班出现未满名额", message, details=event)
        self.alarm["courses"] = copy.deepcopy(courses)

    def _retry_delay(self, *, timeout=False):
        interval = 1 if self.activity == "catalog" else self.config["intervalSeconds"]
        if not self.failures:
            return interval if self.activity == "catalog" else self._jittered_delay(interval)
        backoff = (15 * 2 ** min(self.failures, 4) if timeout else
                   max(15, interval) * 2 ** min(self.failures - 1, 4))
        return max(interval, min(300, backoff))

    def _restore_school_wait(self, saved):
        received, seconds = saved["receivedAt"], saved["seconds"]
        if not number(received) or type(seconds) is not int or not 0 < seconds <= 2**53 - 1:
            raise ValueError("无效的查询等待时间")
        # Only wall time survives a restart. A clock correction cannot extend the original delay.
        elapsed = max(0, self.clock() - received)
        self.school_retry_at = self.monotonic() + max(0, seconds - elapsed)

    def _remember_school_wait(self, errors):
        now = self.monotonic()
        longest = 0
        for error in errors:
            seconds = error.get("retryAfterSeconds")
            if error.get("kind") in ("network", "rate_limit") and type(seconds) is int and 0 < seconds <= 2**53 - 1:
                longest = max(longest, seconds)
        if not longest or now + longest <= self.school_retry_at:
            return
        self.school_retry_at = now + longest
        if self.runtime:
            try:
                atomic_json(self.runtime / "school-wait.json", {"receivedAt": self.clock(), "seconds": longest})
            except OSError:
                self.storage_error = "学校要求的等待时间无法保存，退出前请等待倒计时结束。"

    def _receive(self, peer, message, final=False):
        with self.lock:
            if not self._matching_cycle(peer, message) or self.activity not in {"catalog", "monitor", "session"}:
                return False
            limit = 60 if self.activity == "session" else self.config["sampleTimeoutSeconds"]
            if (self.monotonic() - self.pending["monotonic"] >= limit or
                    self.clock() - self.pending["startedAt"] >= limit):
                if self.activity == "session":
                    self._session_result({"errors": [{"kind": "network", "message": "连接检查已超时，请重新检查。"}]})
                    return False
                if self.activity == "catalog":
                    self._invalidate_catalog_run("目录读取超过本轮时限，无法确认全部批次，请重新读取目录。")
                else:
                    self._cancel_pending("timeout", "failed")
                self._failure("network", "收到超过本轮时限的旧数据，已丢弃；将重新读取。")
                self.next_sample = self.monotonic() + self._retry_delay(timeout=True)
                return False
            errors = self._errors(message)
            self._remember_school_wait(errors)
            if (final and any(e.get("kind") == "outside_period" for e in errors)
                    and not any(e.get("kind") == "auth" for e in errors)
                    and not (self.activity == "session" and any(
                        e.get("kind") in ("network", "rate_limit") for e in errors))):
                return self._outside_period(message.get("identity") if self.activity == "session" else None)
            if self.activity == "session":
                return self._session_result(message) if final else True
            self._accept_progress_metadata(message)
            if self._auth_error(errors):
                return True
            try:
                has_data = message.get("catalog") is not None or bool(message.get("observations"))
                if has_data and "context" not in message:
                    raise ValueError("页面数据缺少账号上下文，本批数据未采用")
                if "context" in message and not self._accept_context(message["context"]):
                    return True
                batch = message.get("catalog")
                if isinstance(batch, dict) and batch.get("complete") is True:
                    scope = message.get("scope", {})
                    if (not final or errors or self.pending["errors"] or message.get("observations")
                            or message.get("completionReason", "complete") != "complete"
                            or not isinstance(scope, dict) or scope.get("partial")):
                        raise ValueError("未确认所有课程批次，已保留队列，请重新更新课程列表。")
                count = self._accept_catalog(message)
                courses = [] if errors else self._accept_observations(message.get("observations", []))
                if count or message.get("observations"):
                    self.pending["progressCount"] += 1
                if courses:
                    self._availability_alert(courses)
                    return True
            except (ValueError, TypeError, KeyError, OSError) as exc:
                if self.activity == "catalog":
                    # The browser may already have advanced its local cursor.
                    # Never continue that run after the authoritative store has
                    # rejected a batch, or a later empty completion can hide loss.
                    if isinstance(exc, OSError):
                        self._invalidate_catalog_run("无法保存课程列表，请检查磁盘空间和数据目录权限后重试。")
                    else:
                        self._invalidate_catalog_run("课程目录批次未完整保存，请重新读取目录。" + str(exc)[:200])
                    self._failure("dom", self.catalog.error)
                    return True
                errors.append({"kind": "dom", "message": str(exc)[:300]})
            self.pending["errors"].extend(errors[:max(0, 100 - len(self.pending["errors"]))])
            if not final:
                return True
            pending = self.pending
            reason = message.get("completionReason", "complete")
            all_errors = pending["errors"]
            if reason not in {"complete", "budget"}:
                all_errors.append({"kind": "dom", "message": "读取结束状态无效"})
            catalog_done = self.activity == "catalog" and self.catalog.status == "complete"
            finished_sweep = (self.activity == "monitor" and reason == "complete" and not all_errors
                              and not message.get("scope", {}).get("partial"))
            if finished_sweep:
                self.unconfirmed_ids = self.selected_ids - self.sweep_ids
                pending["sweepCount"] = len(self.sweep_ids)
                self.sweep_ids.clear()
            if self.activity == "catalog" and any(e.get("kind") == "catalog_exhausted" for e in errors):
                message_text = "部分课程详情连续三次读取失败，已停止更新并保留队列。请稍后重新更新课程列表。"
                reason = next((e.get("reason") for e in errors if e.get("kind") == "catalog_exhausted"), None)
                if reason in ("missing_fields", "different_count", "missing_id", "invalid_shape", "invalid_id"):
                    message_text += " " + {"different_count": "详情数量与课程列表不同。", "missing_id": "详情教学班编号与列表不匹配。",
                                          "invalid_shape": "详情响应结构无法识别。", "invalid_id": "教学班编号格式异常。",
                                          "missing_fields": "详情未包含可识别的容量或教学信息。"}[reason]
                self._invalidate_catalog_run(message_text)
                self._failure("dom", message_text)
                return True
            if all_errors:
                first = all_errors[0]
                self._finish_cycle("failed", "error")
                kind = first.get("kind", "dom")
                kind = kind if kind in {"network", "dom", "rate_limit", "busy"} else "dom"
                self._failure(kind, first.get("message", "课程读取未完成"))
                if self.activity == "catalog":
                    self.catalog.status = "partial"
                    self.catalog.error = str(first.get("message", "课程读取未完成"))[:500]
                    self._save_interrupted_catalog()
            elif finished_sweep and self.unconfirmed_ids and pending["sweepCount"]:
                self._finish_cycle("partial", "unconfirmed")
            elif not pending["accepted_rows"] and not pending["catalogBatches"] and not pending.get("sweepCount"):
                self._finish_cycle("partial", reason)
                if reason != "budget":
                    self._failure("dom", "本轮没有取得目标教学班的有效新数据；旧读数不会作为当前状态。")
            else:
                partial = reason == "budget" or (not catalog_done and self.activity == "catalog") or bool(message.get("scope", {}).get("partial"))
                self._finish_cycle("partial" if partial else "complete", reason, partial)
                pending["recoveryErrorId"] = (self.last_error or {}).get("id")
                self._complete_recovery(pending)
            self.pending = None
            if catalog_done and not all_errors:
                self._reconcile_targets()
                self.activity = "idle"
                self._event({"kind": "catalog_complete", "title": "个人课程目录已就绪",
                             "message": f"已读取 {len(self.catalog.categories)} 个类别、{len(self.catalog.courses)} 个教学班。"})
            self.next_sample = max(self.school_retry_at, self.monotonic() + self._retry_delay())
            return True

    def receive_progress(self, peer, message):
        return self._receive(peer, message)

    def receive_result(self, peer, result):
        return self._receive(peer, result, True)

    def acknowledge_notice(self, kind, at):
        """A delayed test confirmation must never silence its replacement."""
        with self.lock:
            if not isinstance(kind, str) or not kind or not number(at):
                raise ValueError("确认提醒参数无效")
            if not self.alarm["active"]:
                return
            if (self.alarm.get("eventId") or kind != self.alarm["kind"] or at != self.alarm["at"]):
                raise ValueError("提醒已变化，请确认当前弹窗；旧确认不会关闭新的提醒")
            self.acknowledge()

    def acknowledge(self, event_id=None):
        with self.lock:
            if event_id in self.acknowledged_events:
                return
            if not self.alarm["active"]:
                if event_id is not None:
                    raise ValueError("当前没有对应的课程提醒")
                return
            if self.alarm["active"] and self.alarm["kind"] == "availability":
                if not isinstance(event_id, str) or event_id != self.alarm.get("eventId"):
                    raise ValueError("提醒已变化，请确认当前弹窗；旧确认不会关闭新的提醒")
                self.acknowledged_events.add(event_id)
                if len(self.acknowledged_events) > 1000:
                    self.acknowledged_events = {event_id}
                self._event({"kind": "availability_acknowledged", "eventId": event_id,
                             "title": "本轮监测已结束", "message": "监测队列已保留，可直接开始下一轮监测。"})
            elif event_id is not None:
                raise ValueError("当前没有对应的课程提醒")
            test_only = self.alarm["active"] and self.alarm["kind"] == "test"
            if test_only:
                self._event({"kind": "test_ended", "title": "本轮测试已结束", "message": ""})
            self._silence_alarm()
            if test_only or (not self.running and self.alarm.get("kind") in {"auth", "identity", "context", "version"}):
                return
            self.stop()

    def acknowledge_refresh(self, event_id):
        return self.acknowledge(event_id)

    def _sample_config(self):
        previous = self.catalog.context or {}
        migration = {}
        if previous.get("round") and not previous.get("accountKey"):
            migration["previousRound"] = previous["round"]
        if self.activity == "session":
            return {**migration, "mode": "session", "sessionRunId": self.session_run_id, "sessionAction": self.session_action,
                    "selectionUrl": SELECTION_URL, "sampleTimeoutSeconds": 60}
        config = {"mode": "catalog" if self.activity == "catalog" else "availability",
                  "selectionUrl": SELECTION_URL, "intervalSeconds": self.config["intervalSeconds"],
                  "sampleTimeoutSeconds": self.config["sampleTimeoutSeconds"], "catalogRunId": self.catalog_run_id}
        if self.activity != "catalog" or self.catalog_context_confirmed:
            if self.catalog.context:
                config["expectedContextKey"] = self.catalog.context["key"]
        if self.activity == "catalog":
            config.update(migration)
            config["previewCatalog"] = True
            config["cachedClasses"] = self.catalog_cache
            config["cachedContextKey"] = self.catalog_cache_context
        if self.activity == "monitor":
            config["monitorRunId"] = self.monitor_run_id
            config["sweepEpoch"] = self.sweep_epoch
            config["targets"] = {key: self.targets[key] for key in ("categoryIds", "classIds")}
            selected_categories = set(self.targets["categoryIds"])
            config["targetCourses"] = [{key: self.catalog.courses[cid][key] for key in ("id", "code", "categoryIds")}
                                       for cid in self.targets["classIds"]
                                       if selected_categories.isdisjoint(self.catalog.courses[cid]["categoryIds"])]
        return copy.deepcopy(config)

    def _peer_unavailable(self, peer, now):
        if now - self.last_pong < 60:
            return False
        peer.close(1001, "heartbeat timeout")
        self.disconnect(peer)
        return True

    def tick(self):
        with self.lock:
            self._alarm_tick()
            now, peer = self.monotonic(), self.peer
            if peer and self._peer_unavailable(peer, now):
                return
            if peer and now >= self.next_ping:
                self.next_ping = now + 20
                try:
                    peer.send_json({"type": "ping", "at": self.clock()})
                except OSError:
                    self.disconnect(peer)
                    peer.close()
                    return
            if self.activity not in {"catalog", "monitor", "session"} or not peer or not self.compatible:
                return
            if self.pending:
                if now - self.pending["monotonic"] >= (60 if self.activity == "session" else self.config["sampleTimeoutSeconds"]):
                    if self.activity == "session":
                        self._cancel_pending("timeout", "failed")
                        self.session.update(status="connection_error", message="连接检查超时，请检查网络后重试。")
                        self.activity = "idle"
                        return
                    was_catalog = self.activity == "catalog"
                    if was_catalog:
                        self._invalidate_catalog_run("目录读取超时，无法确认全部批次，请重新读取目录。")
                    else:
                        self._cancel_pending("timeout", "failed")
                    self._failure("network", self.catalog.error if was_catalog else "本轮页面读取超时，将降低频率重试；未读取的数据不会视为未满。")
                    self.next_sample = now + self._retry_delay(timeout=True)
                return
            if now < max(self.next_sample, self.school_retry_at):
                return
            self.pending = {"id": secrets.token_hex(12), "startedAt": self.clock(), "monotonic": now,
                            "accepted_rows": 0, "progressCount": 0, "accepted_ids": set(), "invalid_rows": 0,
                            "ignored_rows": 0, "errors": [], "scope": None, "scanStatus": None,
                            "lastProgressAt": None, "recoveryErrorId": None, "catalogBatches": 0}
            try:
                peer.send_json({"type": "sample", "id": self.pending["id"], "config": self._sample_config()})
            except OSError:
                self.disconnect(peer)
                peer.close()

    def _finish_cycle(self, outcome, reason, partial=True):
        super()._finish_cycle(outcome, reason, partial)
        if self.pending and self.last_cycle:
            self.last_cycle["uniqueTargets"] = len(self.pending.get("accepted_ids", set()))
            if "sweepCount" in self.pending:
                self.last_cycle["uniqueTargets"] = self.pending["sweepCount"]
            if self.activity == "monitor" and not self.pending.get("cycleEventRecorded"):
                # Only an acknowledged budget boundary can resume the same reader cursor.
                if outcome != "partial" or reason != "budget":
                    self.sweep_ids.clear()
                    self.sweep_epoch += 1
                self.pending["cycleEventRecorded"] = True
                labels = {"complete": "查询完成", "partial": "分批查询完成", "failed": "查询失败", "cancelled": "查询已取消"}
                self._event({"kind": "monitor_cycle", "cycleId": self.last_cycle["id"],
                             "title": "部分教学班未确认" if reason == "unconfirmed" else labels.get(outcome, "查询结束"),
                             "message": f'{self.last_cycle["uniqueTargets"]} 个教学班  {round(self.last_cycle["durationSeconds"])} 秒',
                             "outcome": outcome})

    def _reading_summary(self, row):
        summary = {k: row[k] for k in ("id", "selection", "capacity", "displayState", "selectionAt")}
        cached = self.catalog.courses.get(row["id"], {})
        changes = {key: row[key] for key in ("teachers", "schedule", "location")
                   if key in row and row[key] != cached.get(key)}
        if changes:
            summary["teachingChanges"] = changes
        return summary

    def state(self, catalog_version=None):
        with self.lock:
            value = super().state()
            revision = json.dumps([self.state_epoch, self.catalog.revision, self.catalog.status,
                                   self.catalog.context, self.catalog.error], sort_keys=True)
            version = hashlib.sha256(revision.encode()).hexdigest()[:24]
            value.update(product="sjtu-course-watch", activity=self.activity,
                         unconfirmedIds=sorted(self.unconfirmed_ids) if self.running else [],
                         schoolWaitSeconds=max(0, self.school_retry_at - self.monotonic()),
                         session=copy.deepcopy(self.session), catalog=self.catalog.snapshot(include_courses=catalog_version != version),
                         catalogVersion=version,
                         monitorTimer={"elapsedSeconds": max(0, self.monotonic() - self.monitor_started_mono) if self.monitor_started_mono is not None else self.monitor_elapsed,
                                       "active": self.monitor_started_mono is not None and self.running},
                         targets=copy.deepcopy(self.targets), observations=[
                             self._reading_summary(row) for row in self.observations.values()],
                         workPage=copy.deepcopy(self.work_page), storageError=self.storage_error, catalogProgress=copy.deepcopy(self.catalog_progress))
            if value["pending"]:
                value["pending"]["uniqueTargets"] = len(self.pending.get("accepted_ids", set()))
            value["config"]["mode"] = "availability"
            value["detector"]["warnings"] = []
            if self.activity == "catalog" and not self.pending:
                value["retryInSeconds"] = max(0, self.next_sample - self.monotonic())
            if self.runtime:
                from .platform_paths import extension_path
                value["extensionPath"] = str(extension_path(self.runtime))
            return value
