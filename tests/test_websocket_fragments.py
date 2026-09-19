"""RFC 6455 fragmentation regression; synthetic bytes only, no school session."""
import io
import json
import struct
import unittest
from unittest.mock import Mock

from sjtu_course_watch.server import MAX_FRAME, WebSocketError, WebSocketPeer


def frame(payload=b'', opcode=1, final=True, masked=True, reserved=0):
    first = (0x80 if final else 0) | reserved | opcode
    flag = 0x80 if masked else 0
    size = len(payload)
    if size < 126:
        header = bytes((first, flag | size))
    elif size <= 65535:
        header = bytes((first, flag | 126)) + struct.pack('!H', size)
    else:
        header = bytes((first, flag | 127)) + struct.pack('!Q', size)
    mask = b'\x13\x37\x91\xff'
    return header + (mask + bytes(c ^ mask[i % 4] for i, c in enumerate(payload)) if masked else payload)


def peer(*frames):
    return WebSocketPeer(Mock(), io.BytesIO(b''.join(frames)))


class FragmentTests(unittest.TestCase):
    def test_large_utf8_message_is_reassembled_before_json_parsing(self):
        payload = json.dumps({'type': 'sample_progress', 'synthetic': '合成课程' * 30000}, ensure_ascii=False).encode('utf-8')
        chunks = [payload[start:start + 65536] for start in range(0, len(payload), 65536)]
        connection = peer(*(frame(chunk, 1 if i == 0 else 0, i == len(chunks) - 1) for i, chunk in enumerate(chunks)))
        self.assertEqual(connection.receive(), (1, payload))
        self.assertEqual(connection.frames_received, len(chunks))
        self.assertEqual(connection.bytes_received, len(payload))

    def test_control_frames_interrupt_message_without_losing_partial_data(self):
        connection = peer(frame(b'{"value":"', final=False), frame(b'alive', opcode=9),
                          frame('中文'.encode(), opcode=0, final=False), frame(b'pong', opcode=10),
                          frame(b'"}', opcode=0))
        self.assertEqual(connection.receive(), (9, b'alive'))
        self.assertEqual(connection.receive(), (10, b'pong'))
        self.assertEqual(json.loads(connection.receive()[1]), {'value': '中文'})

    def test_utf8_character_may_cross_frame_boundary(self):
        data = '中'.encode()
        connection = peer(frame(data[:1], final=False), frame(data[1:], opcode=0))
        self.assertEqual(connection.receive(), (1, data))

    def test_empty_fragments_and_consecutive_messages(self):
        connection = peer(frame(b'', final=False), frame(b'ok', opcode=0, final=False),
                          frame(b'', opcode=0), frame(b'next'))
        self.assertEqual(connection.receive(), (1, b'ok'))
        self.assertEqual(connection.receive(), (1, b'next'))

    def test_close_during_fragment_returns_close_not_partial_message(self):
        close = struct.pack('!H', 1000)
        connection = peer(frame(b'partial', final=False), frame(close, opcode=8))
        self.assertEqual(connection.receive(), (8, close))

    def test_orphan_continuation_rejected(self):
        with self.assertRaises(WebSocketError):
            peer(frame(b'bad', opcode=0)).receive()

    def test_new_data_message_cannot_interrupt_unfinished_message(self):
        with self.assertRaises(WebSocketError):
            peer(frame(b'a', final=False), frame(b'b')).receive()

    def test_aggregate_message_limit_cannot_be_bypassed_with_small_frames(self):
        chunk = b'a' * (MAX_FRAME // 2)
        with self.assertRaises(WebSocketError):
            peer(frame(chunk, final=False), frame(chunk, opcode=0, final=False), frame(b'x', opcode=0)).receive()

    def test_message_exactly_at_limit_is_accepted(self):
        chunk = b'a' * (MAX_FRAME // 2)
        self.assertEqual(peer(frame(chunk, final=False), frame(chunk, opcode=0)).receive(), (1, chunk + chunk))

    def test_fragmented_control_and_oversized_control_rejected(self):
        for opcode in (8, 9, 10):
            for data in (frame(b'', opcode=opcode, final=False), frame(b'x' * 126, opcode=opcode)):
                with self.subTest(opcode=opcode), self.assertRaises(WebSocketError):
                    peer(data).receive()

    def test_unmasked_reserved_and_binary_still_rejected(self):
        for data in (frame(b'bad', masked=False), frame(b'bad', reserved=0x40), frame(b'bad', opcode=2)):
            with self.assertRaises(WebSocketError):
                peer(data).receive()

    def test_incomplete_message_never_returns_partial_json(self):
        with self.assertRaises(EOFError):
            peer(frame(b'{"unfinished":', final=False)).receive()

    def test_invalid_utf8_is_rejected_only_after_reassembly(self):
        with self.assertRaises(UnicodeError):
            peer(frame(b'\xe4', final=False), frame(b'bad', opcode=0)).receive()


if __name__ == '__main__':
    unittest.main()
