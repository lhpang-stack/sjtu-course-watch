"""In-process reader transport; browser pages never receive the local API token."""
from __future__ import annotations

import copy
import json
from urllib.parse import urlsplit

from .version import VERSION, PROTOCOL

SELECTION_PATH = "/xsxk/zzxkyzb_cxZzxkYzbIndex.html"


def is_selection_url(url):
    try:
        parsed = urlsplit(url)
        return (parsed.scheme == "https" and parsed.hostname == "i.sjtu.edu.cn"
                and parsed.port in {None, 443} and parsed.path == SELECTION_PATH
                and not parsed.username and not parsed.password)
    except (ValueError, TypeError):
        return False


class NativePeer:
    """Controller-compatible endpoint with a GUI-thread command dispatcher."""

    def __init__(self, controller, dispatch):
        self.controller = controller
        self.dispatch = dispatch
        self.closed = False

    def connect(self):
        self.controller.connect(self, "native-desktop", PROTOCOL, VERSION)

    def send_json(self, message):
        if self.closed:
            raise OSError("native reader closed")
        self.dispatch(copy.deepcopy(message))

    def close(self, *args):
        self.closed = True

    def accept(self, raw, url):
        """Accept only current-cycle messages from the isolated school reader."""
        if self.closed or not is_selection_url(url):
            raise ValueError("School reader origin rejected")
        if not isinstance(raw, str) or len(raw.encode("utf-8")) > 1_048_576:
            raise ValueError("School reader message exceeds limit")
        def invalid_constant(value):
            raise ValueError("Non-finite school reader value")
        message = json.loads(raw, parse_constant=invalid_constant)
        if not isinstance(message, dict):
            raise ValueError("School reader message must be an object")
        kind = message.get("type")
        if kind == "sample_progress":
            accepted = self.controller.receive_progress(self, message)
        elif kind == "sample_result":
            accepted = self.controller.receive_result(self, message)
        else:
            raise ValueError("Unsupported school reader message")
        return {"ok": bool(accepted), **({} if accepted else {
            "kind": "busy", "message": "本轮查询已结束。"})}
