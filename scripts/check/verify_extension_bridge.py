"""Synthetic loopback bridge exercise for an isolated test service only."""
import base64
import json
import os
import socket
import struct
from urllib.parse import urlsplit

from sjtu_course_watch.launcher import VERSION, PROTOCOL


def verify_fragmented_bridge(base, token):
    port = urlsplit(base).port
    # Never replace the user's real browser connection on the default port.
    if port == 17321:
        raise ValueError('Synthetic bridge checks require an isolated service port')
    with socket.create_connection(('127.0.0.1', port), timeout=5) as connection:
        with connection.makefile('rb') as stream:
            key = base64.b64encode(os.urandom(16)).decode('ascii')
            connection.sendall((f'GET /bridge HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n'
                f'Origin: chrome-extension://{"a" * 32}\r\nUpgrade: websocket\r\n'
                f'Connection: Upgrade\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: {key}\r\n\r\n').encode('ascii'))
            if b' 101 ' not in stream.readline():
                raise AssertionError('Bridge handshake rejected')
            while stream.readline().strip():
                pass

            def send(payload, opcode=1, final=True):
                size = len(payload)
                first = (128 if final else 0) | opcode
                if size < 126:
                    header = bytes((first, 128 | size))
                elif size <= 65535:
                    header = bytes((first, 254)) + struct.pack('!H', size)
                else:
                    header = bytes((first, 255)) + struct.pack('!Q', size)
                mask = os.urandom(4)
                connection.sendall(header + mask + bytes(value ^ mask[i % 4] for i, value in enumerate(payload)))

            def receive():
                head = stream.read(2)
                if len(head) != 2:
                    raise AssertionError('Bridge closed before replying')
                first, second = head
                size = second & 127
                if size == 126:
                    size = struct.unpack('!H', stream.read(2))[0]
                elif size == 127:
                    size = struct.unpack('!Q', stream.read(8))[0]
                if size > 1048576:
                    raise AssertionError('Unexpectedly large test response')
                return first & 15, stream.read(size)

            send(json.dumps({'type': 'hello', 'token': token, 'protocol': PROTOCOL, 'version': VERSION}).encode())
            opcode, value = receive()
            assert opcode == 1 and json.loads(value)['type'] == 'hello_ack'
            payload = json.dumps({'type': 'ping', 'syntheticPadding': '合成数据' * 37500}, ensure_ascii=False).encode('utf-8')
            # Exercise repeated 450 KB UTF-8 messages fragmented at 64 KiB.
            for cycle in range(3):
                chunks = [payload[i:i + 65536] for i in range(0, len(payload), 65536)]
                for index, chunk in enumerate(chunks):
                    send(chunk, 1 if index == 0 else 0, index == len(chunks) - 1)
                    if index == 0:
                        send(b'heartbeat', 9)
                        assert receive() == (10, b'heartbeat'), 'Interleaved heartbeat lost'
                opcode, value = receive()
                assert opcode == 1 and json.loads(value)['type'] == 'pong', 'Reassembled message not processed'
            send(struct.pack('!H', 1000), 8)
            assert receive()[0] == 8
    return True
