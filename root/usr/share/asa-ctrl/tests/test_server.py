"""Tests for server.py and the RCON client against a real local socket."""

import os
import socket
import struct
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from asa_ctrl import rcon, server


class FakeRcon:
    """Minimal RCON server. mode: ok, frozen (accepts, never answers) or badpass."""

    def __init__(self, answer='No Players Connected', mode='ok', chunk=None):
        self.answer, self.mode, self.chunk, self.commands = answer, mode, chunk, []
        self.sock = socket.create_server(('127.0.0.1', 0))
        self.port = self.sock.getsockname()[1]
        self.done = threading.Event()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                while True:
                    try:
                        head = rcon._receive_exactly(conn, 12)
                    except OSError:
                        break
                    size, _, kind = struct.unpack('<iii', head)
                    body = rcon._receive_exactly(conn, size - 8)[:-2].decode()
                    if self.mode == 'frozen':
                        self.done.wait(10)
                        break
                    if kind == rcon.PacketType.AUTH:
                        self._send(conn, -1 if self.mode == 'badpass' else 0, 2, '')
                    else:
                        self.commands.append(body)
                        self._send(conn, 0, 0, self.answer if body == 'ListPlayers' else 'ok')

    def _send(self, conn, ident, kind, text):
        data = text.encode() + b'\0\0'
        data = struct.pack('<iii', 8 + len(data), ident, kind) + data
        step = self.chunk or len(data)
        for i in range(0, len(data), step):
            conn.sendall(data[i:i + step])

    def close(self):
        self.done.set()
        self.sock.close()


class ServerTest(unittest.TestCase):
    def start(self, *args, **kwargs):
        fake = FakeRcon(*args, **kwargs)
        self.addCleanup(fake.close)
        env = patch.dict(os.environ, {'RCON_PORT': str(fake.port), 'ADMIN_PASSWORD': 'pw', 'RCON_ENABLED': 'true'})
        env.start()
        self.addCleanup(env.stop)
        return fake

    def test_players(self):
        for answer, want in (
            ('No Players Connected', '0'),
            ('0. Bob, 0002abc\n1. Smith, Jane, 0002def\n ', '2'),
            ('0. no players connected, 0002abc', '1'),
            ('Server received, But no response!!', 'unknown'),
        ):
            with self.subTest(answer=answer):
                self.start(answer)
                self.assertEqual(server.players(), want)

    def test_answer_in_small_pieces(self):
        self.start('0. Bob, 0002abc', chunk=3)
        self.assertEqual(server.players(), '1')

    def test_frozen_server_is_not_waited_for(self):
        self.start(mode='frozen')
        self.assertEqual(server.players(timeout=0.3), 'unresponsive')
        self.assertFalse(server.answers(timeout=0.3))

    def test_nothing_listening(self):
        with socket.create_server(('127.0.0.1', 0)) as free:
            port = free.getsockname()[1]
        env = {'RCON_PORT': str(port), 'ADMIN_PASSWORD': 'pw', 'RCON_ENABLED': 'true'}
        self.enterContext(patch.dict(os.environ, env))
        self.assertEqual(server.players(timeout=0.3), 'unresponsive')
        self.assertFalse(server.stop())

    def test_wrong_password_is_alive_but_unknown(self):
        self.start(mode='badpass')
        self.assertTrue(server.answers())
        self.assertEqual(server.players(), 'unknown')
        self.assertFalse(server.stop())

    def test_stop_empty_server_does_not_warn(self):
        fake, slept = self.start(), []
        self.assertTrue(server.stop(60, sleep=slept.append))
        self.assertEqual(fake.commands, ['ListPlayers', 'SaveWorld', 'DoExit'])
        self.assertEqual(slept, [])

    def test_stop_warns_players_first(self):
        fake, slept = self.start('0. Bob, 0002abc'), []
        self.assertTrue(server.stop(60, sleep=slept.append))
        self.assertEqual(
            fake.commands,
            ['ListPlayers', 'ServerChat Server restarting in 60 seconds', 'SaveWorld', 'DoExit'],
        )
        self.assertEqual(slept, [60])

    def test_is_running(self):
        with TemporaryDirectory() as tmp:
            proc = Path(tmp)
            (proc / '1').mkdir()
            (proc / '1' / 'cmdline').write_bytes(b'/bin/bash\0/usr/bin/start_server\0')
            self.assertFalse(server.is_running(proc))
            (proc / '2').mkdir()
            (proc / '2' / 'cmdline').write_bytes(b'Z:\\ArkAscendedServer.exe\0X?listen\0')
            self.assertTrue(server.is_running(proc))

    def test_command_line(self):
        self.start('0. Bob, 0002abc')
        run = subprocess.run(
            [sys.executable, '-m', 'asa_ctrl', 'players'], capture_output=True, text=True, check=False
        )
        self.assertEqual((run.returncode, run.stdout), (0, '1\n'))
        run = subprocess.run(
            [sys.executable, '-m', 'asa_ctrl', 'alive'], capture_output=True, text=True, check=False
        )
        self.assertEqual(run.returncode, 7, run.stderr)


if __name__ == '__main__':
    unittest.main()
