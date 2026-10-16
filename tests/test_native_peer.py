"""Native school transport isolation and current-cycle acceptance."""
import json
import unittest
from unittest.mock import Mock

from sjtu_course_watch.native_peer import NativePeer, is_selection_url
from sjtu_course_watch.version import VERSION, PROTOCOL

URL = "https://i.sjtu.edu.cn/xsxk/zzxkyzb_cxZzxkYzbIndex.html?gnmkdm=N253512"


class NativePeerTests(unittest.TestCase):
    def setUp(self):
        self.controller = Mock()
        self.messages = []
        self.peer = NativePeer(self.controller, self.messages.append)

    def test_exact_school_origin_only(self):
        self.assertTrue(is_selection_url(URL))
        for url in [URL.replace("https:", "http:"), URL.replace("i.sjtu.edu.cn", "i.sjtu.edu.cn.evil.test"),
                    URL.replace("i.sjtu.edu.cn", "i.sjtu.edu.cn:444"),
                    URL.replace("i.sjtu.edu.cn", "user@i.sjtu.edu.cn"), "https://i.sjtu.edu.cn/"]:
            self.assertFalse(is_selection_url(url))
            with self.assertRaises(ValueError):
                self.peer.accept('{"type":"sample_result"}', url)
        self.controller.receive_result.assert_not_called()

    def test_dispatch_has_independent_copy(self):
        command = {"type": "sample", "config": {"targets": ["one"]}}
        self.peer.send_json(command)
        command["config"]["targets"].append("two")
        self.assertEqual(self.messages[0]["config"]["targets"], ["one"])

    def test_connection_and_current_cycle_acknowledgements(self):
        self.peer.connect()
        self.controller.connect.assert_called_once_with(self.peer, "native-desktop", PROTOCOL, VERSION)
        self.controller.receive_progress.return_value = True
        self.assertEqual(self.peer.accept(json.dumps({"type": "sample_progress", "id": "current"}), URL), {"ok": True})
        self.controller.receive_result.return_value = False
        result = self.peer.accept(json.dumps({"type": "sample_result", "id": "late"}), URL)
        self.assertFalse(result["ok"])
        self.assertEqual(result["kind"], "busy")

    def test_unrecognized_commands_and_large_messages_are_rejected(self):
        for raw in ['[]', '{"type":"read_cookie"}', 'a' * 1_048_577]:
            with self.assertRaises(ValueError):
                self.peer.accept(raw, URL)
        self.controller.receive_progress.assert_not_called()
        self.controller.receive_result.assert_not_called()

    def test_closed_peer_cannot_dispatch_or_accept(self):
        self.peer.close()
        with self.assertRaises(OSError):
            self.peer.send_json({"type": "sample"})
        with self.assertRaises(ValueError):
            self.peer.accept('{"type":"sample_result"}', URL)


if __name__ == "__main__":
    unittest.main()
