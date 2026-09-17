"""Detect selection-page changes using the user-confirmed global rule.

This module does not access the network. Each new teaching class first supplies
a baseline; a later fresh count decrease or a visible full-to-numeric transition
confirms a global refresh under the user's rule. Missing rows never mean zero. ``process([])`` keeps
history and updates freshness. Reset discards both baselines and event history.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import math
import re
import time
from typing import Any, Mapping
import uuid


def _count(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("selection 不是有效人数")
    if isinstance(value, str):
        if not re.fullmatch(r"\d+", value.strip(), flags=re.ASCII):
            raise ValueError("selection 缺失或不是非负整数")
        return int(value.strip())
    if isinstance(value, int) and value >= 0:
        return value
    if isinstance(value, float) and math.isfinite(value) and value >= 0 and value.is_integer():
        return int(value)
    raise ValueError("selection 缺失或不是非负整数")


def _timestamp(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} 缺少有效时间戳")
    try:
        value = float(value)
    except OverflowError as exc:
        raise ValueError(f"{label} 缺少有效时间戳") from exc
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{label} 缺少有效时间戳")
    return value


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _reading(item: Mapping[str, Any]) -> _Reading:
    display = item.get("displayState", "unknown")
    if display not in ("full", "numeric", "unknown"):
        raise ValueError("displayState 无效，未采纳")
    value = item.get("selection")
    if value is None and display == "full":
        count = None
    else:
        count = _count(value)
    return _Reading(count, _timestamp(item.get("selectionAt"), "selectionAt"), display)


@dataclass(frozen=True)
class _Reading:
    selection: int | None
    at: float
    display_state: str = "unknown"

    def fresh(self, now: float, maximum_age: float) -> bool:
        return now - self.at <= maximum_age


@dataclass
class _Track:
    id: str
    code: str = ""
    class_name: str = ""
    name: str = ""
    category: str = ""
    reading: _Reading | None = None
    previous_selection: int | None = None
    previous_display_state: str | None = None
    change: int | None = None
    comparable: bool = False
    rebase_pending: bool = False
    state: str = "baseline"
    reason: str = "等待首次有效采样"


class Detector:
    """A fresh count drop OR visible full-to-numeric change triggers an event.

    ``displayState`` must come from the reader's visible-state checks. Numeric
    counts alone never imply this display state. An unknown display cannot
    establish a full-to-numeric transition. A full display may have no count.

    A fixed ``window_seconds`` window starts when an event is emitted. Further
    decreases in that window update ``latestEvent`` without emitting another
    ``event``. Services should update the matching event ID without re-alerting.
    ``coverage.valid`` counts fresh valid baselines, including first readings;
    ``coverage.total`` counts IDs seen, including stale or invalid ones.

    Acknowledgement preserves displayed readings but requires each known class
    to establish its own first fresh baseline after the acknowledgement time.
    Ready classes can detect the next refresh while other classes are pending.
    """

    def __init__(self, window_seconds: float = 60, stale_seconds: float = 600) -> None:
        for label, value in (("window_seconds", window_seconds), ("stale_seconds", stale_seconds)):
            if _timestamp(value, label) <= 0:
                raise ValueError(f"{label} must be positive and finite")
        self.window_seconds = float(window_seconds)
        self.stale_seconds = float(stale_seconds)
        self.reset()

    def reset(self) -> None:
        self._tracks: dict[str, _Track] = {}
        self._latest_event: dict[str, Any] | None = None
        self._baseline_reset_at: float | None = None

    def acknowledge_refresh(self, now: float | None = None) -> dict[str, Any]:
        """Clear the acknowledged wave and begin per-class baseline renewal.

        Readings and their original timestamps remain available for display.
        Invalid and stale tracks remain invalid or stale. The first valid fresh
        sample newer than this cutoff renews a class; it cannot trigger an event.
        The caller handles acknowledgement identity/idempotency.
        """
        now = _timestamp(time.time() if now is None else now, "now")
        self._expire(now)
        self._latest_event = None
        self._baseline_reset_at = now
        for track in self._tracks.values():
            track.previous_selection = None
            track.previous_display_state = None
            track.change = None
            track.rebase_pending = True
            if track.comparable:
                track.state = "rebase_pending"
                track.reason = "已确认刷新；保留当前读数，等待确认后的首次新采样重建基线"
        return self.process([], now=now)

    def _reject(self, identifier: str | None, reason: str, warnings: list[str],
                state: str = "invalid") -> None:
        warnings.append(f"{identifier or '未知教学班'}：{reason}")
        if identifier:
            track = self._tracks.setdefault(identifier, _Track(identifier))
            track.comparable = False
            track.state = state
            track.reason = reason

    def _expire(self, now: float) -> None:
        for track in self._tracks.values():
            if track.reading and not track.reading.fresh(now, self.stale_seconds):
                track.comparable = False
                track.state = "stale"
                track.reason = f"上次有效采样超过 {self.stale_seconds:g} 秒；等待重新建立基线"

    def _deduplicate(self, observations: list[Any], warnings: list[str]) -> list[Mapping[str, Any]]:
        groups: dict[str, list[Mapping[str, Any]]] = {}
        for item in observations:
            if not isinstance(item, Mapping):
                warnings.append("观测条目不是对象，已忽略")
                continue
            if self._baseline_reset_at is not None:
                try:
                    observed_at = _timestamp(item.get("selectionAt"), "selectionAt")
                except ValueError:
                    pass  # Unknown timestamps still undergo normal rejection.
                else:
                    if observed_at <= self._baseline_reset_at:
                        warnings.append(f"{_text(item.get('id')) or '未知教学班'}：确认前的迟到采样已忽略")
                        continue
            identifier = _text(item.get("id"))
            if not identifier:
                self._reject(None, "缺少稳定教学班标识，已忽略", warnings)
                continue
            groups.setdefault(identifier, []).append(item)

        unique = []
        for identifier, group in groups.items():
            if len(group) == 1:
                unique.append(group[0])
                continue
            try:
                signatures = {
                    (_text(item.get("code")), _text(item.get("className")),
                     _reading(item).selection, _reading(item).display_state)
                    for item in group
                }
                newest = max(group, key=lambda item: _timestamp(item.get("selectionAt"), "selectionAt"))
            except ValueError:
                signatures = set()
            if len(signatures) != 1:
                self._reject(identifier, "同批重复教学班条目冲突或无效，整组忽略；需要新的基线", warnings)
            else:
                unique.append(newest)
                warnings.append(f"{identifier}：同批重复教学班人数一致，已合并")
        return unique

    def _observe(self, item: Mapping[str, Any], now: float,
                 warnings: list[str]) -> dict[str, Any] | None:
        identifier = _text(item.get("id"))
        code = _text(item.get("code"))
        class_name = _text(item.get("className"))
        if not code or not class_name:
            self._reject(identifier, "缺少课程代码或教学班名称，未采纳", warnings)
            return None
        try:
            reading = _reading(item)
            if reading.at > now + 5:
                raise ValueError("采样时间在未来，未采纳；需要新的基线")
        except ValueError as exc:
            self._reject(identifier, str(exc), warnings)
            return None

        track = self._tracks.setdefault(identifier, _Track(identifier))
        previous = track.reading
        identity_changed = bool(previous and (track.code != code or track.class_name != class_name))
        if previous and reading.at < previous.at:
            warnings.append(f"{identifier}：乱序样本已忽略，保留较新的有效采样")
            return None
        if previous and reading.at == previous.at:
            if reading == previous and not identity_changed:
                warnings.append(f"{identifier}：重复样本已忽略")
            else:
                self._reject(identifier, "同一时间戳对应不同人数或教学班，未采纳；需要新的基线", warnings)
            return None
        if not reading.fresh(now, self.stale_seconds):
            self._reject(identifier, "收到的采样已陈旧，未采纳", warnings, "stale")
            return None

        can_compare = bool(previous and track.comparable and not track.rebase_pending and not identity_changed)
        track.code = code
        track.class_name = class_name
        track.name = _text(item.get("name"))
        track.category = _text(item.get("category"))
        track.previous_selection = previous.selection if can_compare else None
        track.previous_display_state = previous.display_state if can_compare else None
        track.change = (reading.selection - previous.selection
                        if can_compare and reading.selection is not None and previous.selection is not None
                        else None)
        track.reading = reading
        track.comparable = True
        track.rebase_pending = False

        if not can_compare:
            track.state = "baseline"
            track.reason = ("已建立已满显示基线，下次新采样开始比较"
                            if reading.display_state == "full" else "已建立人数基线，下次新采样开始比较")
            if identity_changed:
                warnings.append(f"{identifier}：课程代码或含学期的教学班名称变化，已重新建立基线")
            return None

        count_drop = track.change is not None and track.change < 0
        full_to_numeric = previous.display_state == "full" and reading.display_state == "numeric"
        if count_drop or full_to_numeric:
            trigger = "both" if count_drop and full_to_numeric else "count_drop" if count_drop else "full_to_numeric"
            track.state = "available" if full_to_numeric else "decreased"
            track.reason = ("已满变为明确数字未满" if full_to_numeric else "选课人数下降")
            track.reason += "；依据用户确认规则，全局刷新已发生"
            return {
                "id": identifier, "code": code, "className": class_name,
                "name": track.name, "category": track.category,
                "previousSelection": previous.selection, "selection": reading.selection,
                "change": track.change, "previousSelectionAt": previous.at,
                "selectionAt": reading.at, "trigger": trigger,
                "previousDisplayState": previous.display_state, "displayState": reading.display_state,
            }
        track.state = "monitoring"
        if track.change is None:
            track.reason = "显示状态未触发变化，继续观察"
        else:
            track.reason = "人数增加，继续观察" if track.change > 0 else "人数未变，继续观察"
        return None

    def _event(self, drops: list[dict[str, Any]], now: float) -> dict[str, Any] | None:
        if not drops:
            return None
        merged = bool(self._latest_event and 0 <= now - self._latest_event["at"] <= self.window_seconds)
        if not merged:
            self._latest_event = {
                "id": uuid.uuid4().hex, "kind": "global_refresh",
                "title": "全局刷新已发生", "at": now,
                "windowSeconds": self.window_seconds,
                "ruleBasis": "用户确认：任一教学班选课人数下降，或可见显示从已满变为明确数字未满，即表示全局刷新。",
                "indicators": [],
            }
        event = self._latest_event
        event["indicators"].extend(drops)
        event["indicators"].sort(key=lambda item: (item["selectionAt"], item["id"]))
        event["firstObservedAt"] = min(item["selectionAt"] for item in event["indicators"])
        event["lastObservedAt"] = max(item["selectionAt"] for item in event["indicators"])
        event["updatedAt"] = now
        event["classCount"] = len({item["id"] for item in event["indicators"]})
        event["triggerCount"] = len(event["indicators"])
        event["dropCount"] = sum(item["trigger"] in ("count_drop", "both") for item in event["indicators"])
        first = event["indicators"][0]
        change_text = (f"显示 已满 → 数字 {first['selection']}（未满）"
                       if first["trigger"] in ("full_to_numeric", "both")
                       else f"人数 {first['previousSelection']} → {first['selection']}")
        event["message"] = (
            f"{first['className']} {change_text}；"
            f"本轮已记录 {event['classCount']} 个教学班、{event['triggerCount']} 次触发。依据用户确认规则。"
        )
        return None if merged else deepcopy(event)

    def process(self, observations: list[dict[str, Any]], now: float | None = None) -> dict[str, Any]:
        now = _timestamp(time.time() if now is None else now, "now")
        warnings: list[str] = []
        self._expire(now)
        if not isinstance(observations, (list, tuple)):
            observations = []
            warnings.append("观测结果不是列表，未采纳")
        drops = []
        for item in self._deduplicate(observations, warnings):
            drop = self._observe(item, now, warnings)
            if drop:
                drops.append(drop)
        event = self._event(drops, now)
        indicators = []
        for track in self._tracks.values():
            reading = track.reading
            valid = bool(track.comparable and reading and reading.fresh(now, self.stale_seconds))
            indicators.append({
                "id": track.id, "code": track.code, "className": track.class_name,
                "name": track.name, "category": track.category,
                "selection": reading.selection if reading else None,
                "selectionAt": reading.at if reading else None,
                "previousSelection": track.previous_selection, "change": track.change,
                "displayState": reading.display_state if reading else "unknown",
                "previousDisplayState": track.previous_display_state,
                "state": track.state, "reason": track.reason, "valid": valid,
                "rebasePending": track.rebase_pending,
                "lastObservedAt": reading.at if reading else None,
                "ageSeconds": max(0, now - reading.at) if reading else None,
            })
        reset_ready = sum(item["valid"] and not item["rebasePending"] for item in indicators)
        baseline_reset = {
            "at": self._baseline_reset_at,
            "pending": len(indicators) - reset_ready if self._baseline_reset_at is not None else 0,
            "total": len(indicators) if self._baseline_reset_at is not None else 0,
            "ready": reset_ready if self._baseline_reset_at is not None else 0,
        }
        return {
            "event": event, "latestEvent": deepcopy(self._latest_event),
            "baselineReset": baseline_reset,
            "indicators": indicators,
            "coverage": {"valid": sum(item["valid"] for item in indicators), "total": len(indicators)},
            "warnings": warnings,
        }
