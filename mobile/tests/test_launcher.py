"""Exercise the real Terminal launcher without opening the user's browser."""
import http.client
import os
import pty
import re
import select
import subprocess
import time
import unittest
from pathlib import Path


class LauncherTest(unittest.TestCase):
    def test_start_rotate_and_quit(self):
        path = Path(__file__).resolve().parents[2] / "打开轻阅4B.command"
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        with os.fdopen(slave, "wb", buffering=0) as terminal:
            proc = subprocess.Popen([str(path), "--no-browser"], stdin=terminal,
                                    stdout=terminal, stderr=terminal, start_new_session=True)

        def wait_for_prompt():
            deadline = time.monotonic() + 10
            received = bytearray()
            while time.monotonic() < deadline:
                if select.select([master], [], [], 0.25)[0]:
                    chunk = os.read(master, 4096)
                    if not chunk:
                        break
                    received.extend(chunk)
                    if "获取新码".encode() in received or "生成新码".encode() in received:
                        return received.decode()
            self.fail("terminal did not reach the interactive prompt")

        try:
            startup = wait_for_prompt()
            hosts = re.findall(r"http://(qy-(?:admin|reader)-[a-f0-9]{16}\.localhost:\d+)", startup)
            self.assertEqual(len(hosts), 2)
            code = re.search(r"\b[A-F0-9]{12}\b", startup)
            self.assertTrue(bool(code))
            for host in hosts:
                conn = http.client.HTTPConnection("127.0.0.1", int(host.split(":")[1]), timeout=3)
                try:
                    conn.request("GET", "/", headers={"Host":host})
                    page = conn.getresponse()
                    self.assertEqual(page.status, 200)
                    self.assertFalse(code.group(0).encode() in page.read())
                finally:
                    conn.close()
            os.write(master, b"r\n")
            rotated = wait_for_prompt()
            self.assertTrue(bool(re.search(r"\b[A-F0-9]{12}\b", rotated)))
            self.assertFalse(code.group(0) in rotated)
            os.write(master, b"q\n")
            self.assertEqual(proc.wait(timeout=6), 0)
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)
