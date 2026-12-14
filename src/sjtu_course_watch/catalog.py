"""Local, account-scoped course directory; deliberately stores no action tokens."""
from __future__ import annotations

import copy
import hashlib
from datetime import datetime
import json
import math
import re

MAX_COURSES = 10000
MAX_CATEGORIES = 100


def class_id(value):
    """Preserve opaque school identifiers; older UUID-like IDs stay canonical."""
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", value):
        raise ValueError("缺少有效教学班标识")
    return value.lower() if re.fullmatch(r"[A-Fa-f0-9]{32}", value) else value


def text(value, limit=500, required=False):
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ValueError("课程目录字段不完整或过长，请重新读取目录")
    return value.strip()


def ids(value, limit=MAX_COURSES):
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError("课程选择列表格式不正确")
    return list(dict.fromkeys(text(item, 500, True) for item in value))


def number(value, integer=False):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 1000000:
        raise ValueError("课程人数或时间格式不正确")
    if integer and int(value) != value:
        raise ValueError("课程人数须为整数")
    return value


def context(value):
    if not isinstance(value, dict) or not re.fullmatch(r"[a-fA-F0-9]{64}", value.get("key", "")):
        raise ValueError("无法确认当前账号、学期和轮次，请重新登录并读取目录")
    account = value.get("accountKey")
    identity = {"accountKey": account} if isinstance(account, str) and re.fullmatch("[0-9a-f]{64}", account) else {}
    # Preserve the school's local time and precision. Discard an invalid pair.
    try:
        start, end = (value.get(field) for field in ("startsAt", "endsAt"))
        if all(isinstance(v, str) and re.fullmatch(r"[0-9]{4}-[0-9]{1,2}-[0-9]{1,2} [0-9]{1,2}:[0-9]{2}(:[0-9]{2})?", v)
               for v in (start, end)):
            def parse(v):
                return datetime.strptime(v, "%Y-%m-%d %H:%M:%S" if v.count(":") == 2 else "%Y-%m-%d %H:%M")
            if parse(start) < parse(end):
                identity.update(startsAt=start, endsAt=end)
    except ValueError:
        pass
    return {**identity, "key": value["key"].lower(), "term": text(value.get("term", ""), 100),
            "round": text(value.get("round", ""), 160), "accountLabel": text(value.get("accountLabel", ""), 120)}


def cache_signature(value):
    raw = json.dumps([value["code"], value["className"]], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def course(value):
    if not isinstance(value, dict):
        raise ValueError("缺少有效教学班标识")
    result = {"id": class_id(value.get("id"))}
    limits = {"code": 40, "className": 200, "name": 300, "teachers": 1000, "schedule": 3000,
              "location": 2000, "campus": 200, "department": 500, "credits": 100,
              "teachingLanguage": 200, "courseType": 300, "notes": 6000}
    for key, limit in limits.items():
        raw = value.get(key, "")
        if key == "credits" and raw is None:
            raw = ""
        if key == "credits" and isinstance(raw, (int, float)) and not isinstance(raw, bool):
            raw = str(raw)
        result[key] = text(raw, limit, key in {"code", "className", "name"})
    result["categoryIds"] = ids(value.get("categoryIds"), MAX_CATEGORIES)
    if not result["categoryIds"]:
        raise ValueError("教学班缺少分类归属")
    result["categoryLabels"] = []  # Derived from the authoritative category map.
    result["selection"] = number(value.get("selection"), True)
    result["capacity"] = number(value.get("capacity"), True)
    state = value.get("displayState", "unknown")
    if state not in {"full", "numeric", "unknown"}:
        raise ValueError("教学班显示状态无效")
    result["displayState"] = state
    result["detailsComplete"] = value.get("detailsComplete") is True
    detail_fields = value.get("detailFields", {})
    if not isinstance(detail_fields, dict) or len(detail_fields) > 60:
        raise ValueError("课程详情格式无效")
    # Keys are human-facing labels from an explicit DOM whitelist, never arbitrary
    # hidden input names or enrolment operation parameters.
    forbidden = re.compile(r"token|cookie|password|do_jxb|csrf|session|xh_id|学号", re.I)
    result["detailFields"] = {text(k, 100, True): text(v, 6000) for k, v in detail_fields.items()
                              if not forbidden.search(str(k))}
    # A list count and its class details can come from different requests.
    # Older cached rows do not prove when the teacher or timetable was read.
    result["detailsReused"] = value.get("detailsReused") is True or "详情来源" in result["detailFields"]
    for field in ("observedAt", "detailsAt"):
        stamp = value.get(field)
        if stamp is not None and (isinstance(stamp, bool) or not isinstance(stamp, (int, float))
                                  or not math.isfinite(stamp) or stamp < 0):
            raise ValueError("课程详情时间无效")
        result[field] = stamp
    refs = value.get("queryRefs", {})
    if not isinstance(refs, dict) or len(refs) > MAX_CATEGORIES:
        raise ValueError("课程查询索引无效")
    result["queryRefs"] = {}
    for category_id, ref in refs.items():
        if category_id not in result["categoryIds"] or not isinstance(ref, dict):
            raise ValueError("课程查询索引分类无效")
        result["queryRefs"][category_id] = {"courseId": text(ref.get("courseId"), 128, True),
            "cxbj": text(ref.get("cxbj"), 20), "fxbj": text(ref.get("fxbj"), 20)}
    return result


class Catalog:
    def __init__(self):
        self.context = None
        self.categories = {}
        self.courses = {}
        self.status = "empty"
        self.updated_at = None
        self.error = None
        self.refresh_seen = None
        self.revision = 0

    def begin_refresh(self):
        self.status = "syncing"
        self.error = None
        self.refresh_seen = {}
        for category in self.categories.values():
            category["complete"] = False

    def snapshot(self, *, detached=True, include_courses=True):
        value = {"status": self.status, "context": self.context, "updatedAt": self.updated_at,
                              "categories": list(self.categories.values()),
                              "error": self.error}
        if include_courses:
            value["courses"] = list(self.courses.values())
        # The persistence caller holds the controller lock for serialization.
        # Public snapshots remain detached so UI/test callers cannot mutate storage.
        return copy.deepcopy(value) if detached else value

    def load(self, value):
        if not isinstance(value, dict):
            raise ValueError("本机目录格式无效")
        if value.get("context") is None:
            return
        self.context = context(value["context"])
        self.merge({"categories": value.get("categories", []), "courses": value.get("courses", []),
                    "completedCategoryIds": [c["id"] for c in value.get("categories", []) if c.get("complete") is True],
                    "complete": value.get("status") == "complete"}, value.get("updatedAt"))
        # A confirmed new term/account can be persisted before its first read.
        # Only restore that state for a genuinely blank directory. Interrupted
        # reads and retained rounds still require a complete refresh.
        if value.get("status") == "empty" and not self.courses and not self.categories:
            self.status = "empty"
        elif self.status != "complete":
            self.status = "partial"

    def merge(self, batch, now):
        if not isinstance(batch, dict):
            raise ValueError("目录批次无效")
        incoming = batch.get("categories", [])
        incoming_courses = batch.get("courses", [])
        if not isinstance(incoming, list) or len(incoming) > MAX_CATEGORIES or not isinstance(incoming_courses, list) or len(incoming_courses) > MAX_COURSES:
            raise ValueError("目录批次过大或格式无效")
        # Validate everything before committing a batch, including completion.
        categories = copy.deepcopy(self.categories)
        # Copy the index, not every nested course. Incoming records are normalized
        # into new objects; retained records are never mutated before commit.
        courses = self.courses.copy()
        declared = {}
        for item in incoming:
            if not isinstance(item, dict):
                raise ValueError("课程分类格式无效")
            key, label = text(item.get("id"), 500, True), text(item.get("label"), 150, True)
            if key in declared:
                raise ValueError("课程类别重复，请重新更新课程列表。")
            declared[key] = label
            categories[key] = {"id": key, "label": label, "complete": categories.get(key, {}).get("complete", False)}
        # Values are sets of immutable class IDs. Clone only categories
        # touched in this batch, leaving the previous checkpoint intact.
        refresh_seen = None if self.refresh_seen is None else self.refresh_seen.copy()
        copied_categories = set()
        if refresh_seen is not None:
            # Every reader batch advertises the entire sweep, including empty
            # categories. A fresh sweep may remove a category, a late batch cannot.
            if refresh_seen:
                expected = {key: self.categories[key]["label"] for key in refresh_seen}
                if declared != expected:
                    raise ValueError("更新期间课程类别发生变化，已保留队列。请重新更新课程列表。")
            else:
                refresh_seen = {key: set() for key in declared}
        for value in incoming_courses:
            if not isinstance(value, dict):
                raise ValueError("教学班格式无效")
            if value.get("reuse") is True:
                previous = courses.get(class_id(value.get("id")))
                if not previous or not previous["detailsComplete"] or any(previous[k] != value.get(k) for k in ("code", "className")):
                    raise ValueError("复用教学班身份不匹配，需要补读详情")
                value = {**previous, **value, "displayState": "unknown", "detailsComplete": True,
                         "detailsAt": previous.get("detailsAt"), "detailsReused": True}
                value["detailFields"] = dict(previous["detailFields"])
                value["detailFields"]["已选人数"] = str(value["selection"]) if value.get("selection") is not None else "未能确认"
                value["detailFields"]["详情来源"] = "复用本机目录；实时余量由监测重新查询"
            item = course(value)
            previous = courses.get(item["id"])
            if refresh_seen is not None:
                if (previous and any(previous[k] != item[k] for k in ("code", "className"))
                        and any(item["id"] in seen for seen in refresh_seen.values())):
                    raise ValueError("同一教学班在本轮返回了不同的课程号或班名，请重新更新课程列表。")
                for category_id in item["categoryIds"]:
                    if category_id not in refresh_seen:
                        raise ValueError("教学班不属于本轮课程类别，请重新更新课程列表。")
                    if category_id not in copied_categories:
                        refresh_seen[category_id] = refresh_seen[category_id].copy()
                        copied_categories.add(category_id)
                    refresh_seen[category_id].add(item["id"])
            if not set(item["categoryIds"]) <= categories.keys():
                raise ValueError("教学班引用了未发现的分类")
            if previous:
                item["categoryIds"] = list(dict.fromkeys(previous["categoryIds"] + item["categoryIds"]))
                item["queryRefs"] = {**previous.get("queryRefs", {}), **item.get("queryRefs", {})}
                # A later collapsed row must not erase already fetched details.
                if previous["detailsComplete"] and not item["detailsComplete"]:
                    merged = copy.deepcopy(previous)
                    merged["categoryIds"] = item["categoryIds"]
                    item = merged
            item["categoryLabels"] = [categories[k]["label"] for k in item["categoryIds"]]
            courses[item["id"]] = item
        for key in ids(batch.get("completedCategoryIds", []), MAX_CATEGORIES):
            if key not in categories or (refresh_seen is not None and key not in refresh_seen):
                raise ValueError("完成标记引用了未知分类")
            categories[key]["complete"] = True
        if len(categories) > MAX_CATEGORIES or len(courses) > MAX_COURSES:
            raise ValueError("目录超过本轮软件支持的安全上限")
        complete = batch.get("complete") is True
        if complete and refresh_seen is not None:
            current_ids = set(declared)
            categories = {k: v for k, v in categories.items() if k in current_ids}
            retained = {}
            for cid, old in courses.items():
                # A class can disappear from A and reappear in B later in
                # the same refresh. Prune memberships only after the full sweep.
                members = [k for k in old["categoryIds"]
                           if k in current_ids and cid in refresh_seen.get(k, ())]
                if members:
                    updated = copy.deepcopy(old)
                    updated.update(categoryIds=members, categoryLabels=[categories[k]["label"] for k in members])
                    updated["queryRefs"] = {k: v for k, v in updated.get("queryRefs", {}).items() if k in members}
                    retained[cid] = updated
            courses = retained
        if complete and (not categories or not all(c["complete"] for c in categories.values()) or
                         not all(c["detailsComplete"] for c in courses.values())):
            raise ValueError("分类、分页或教学班详情尚未全部读取，不能标记为完整目录")
        status = "complete" if complete else "syncing"
        changed = (categories != self.categories or status != self.status or self.error is not None or
                   len(courses) != len(self.courses) or
                   any(courses.get(key) != self.courses.get(key) for key in {class_id(v.get("id")) for v in incoming_courses}))
        if changed:
            self.revision += 1
        self.categories, self.courses = categories, courses
        self.refresh_seen = refresh_seen
        self.updated_at = now
        self.status = status
        self.error = None
        return changed

    def resolve(self, value):
        if self.status != "complete":
            raise ValueError("请先完整读取个人课程目录，再选择监测对象")
        return self.resolve_draft(value)

    def resolve_draft(self, value, *, allow_removed=False):
        """Only a complete catalog may reconcile a stale on-disk queue."""
        if not isinstance(value, dict) or set(value) != {"categoryIds", "classIds"}:
            raise ValueError("监测对象只接受类别和教学班勾选列表")
        categories, classes = ids(value["categoryIds"], MAX_CATEGORIES), ids(value["classIds"])
        if allow_removed and self.status == "complete":
            categories = [key for key in categories if key in self.categories]
            classes = [key for key in classes if key in self.courses]
        if not set(categories) <= self.categories.keys() or not set(classes) <= self.courses.keys():
            raise ValueError("所选对象不属于当前个人目录，请重新选择")
        selected = set(classes)
        selected.update(key for key, item in self.courses.items() if set(item["categoryIds"]) & set(categories))
        return {"categoryIds": categories, "classIds": classes, "resolvedCount": len(selected)}, selected
