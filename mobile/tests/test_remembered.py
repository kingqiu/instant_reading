"""Prove the desktop approval outlives a reading session but never a revocation."""
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
from mobile_store import Broker, Cabinet, DAY
from private_link import inspect_status
from reader_service import IDLE, LIFETIME
from test_private import HOST, network
from transport import Refusal
from trusted_reader import TrustedReader


class RememberedBrowserTest(unittest.TestCase):
    def setUp(self):
        self.now = 1800000000
        storage = tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.state = Cabinet(Path(storage.name).resolve(), lambda: self.now)
        self.addCleanup(self.state.close)
        self.broker = Broker(self.state)
        parent, child = socket.socketpair()
        self.worker = threading.Thread(target=self.broker.serve, args=(parent,), daemon=True)
        self.worker.start()
        self.addCleanup(self.worker.join, 3)
        self.addCleanup(child.close)
        self.reader = TrustedReader(child)
        self.reader.clock = lambda: self.now
        net = inspect_status(network())
        self.link = {"host": HOST, "grant": "temporary", "sources": net.devices[0].ips, "destinations": net.local}
        self.broker.attach(dict(network=net, device=net.devices[0], link=self.link))
        self.reader.control(dict(op="phone_open", link=self.link))
        pending, cookies = self.reader.post("/api/pair", {"name":"随身书架"}, "", link=self.link)
        item, = self.reader.control(dict(op="state"))["pending"]
        self.uid = item["id"]
        self.broker.reserve(item)
        self.reader.control(dict(op="approve", id=self.uid, code=pending["code"]))
        status, issued = self.reader.post("/api/status", {}, cookies.session, link=self.link)
        self.assertTrue(status["first"])
        self.proof, self.session = issued.browser, issued.session

    def advance(self, seconds, active=False):
        for delta in range(0, seconds, 10):
            self.now += min(10, seconds-delta)
            self.reader.control(dict(op="phone_refresh", grant=self.link["grant"]))
            if active and delta % 600 == 0:
                self.reader.post("/api/library", {"q":""}, self.session, link=self.link, proof=self.proof)

    def status(self, token):
        return self.reader.post("/api/status", {}, token, link=self.link, proof=self.proof)

    def check_renewal(self):
        old = self.session
        with self.assertRaises(Refusal):
            self.reader.post("/api/library", {"q":""}, old, link=self.link, proof=self.proof)
        data, cookie = self.status(old)
        self.assertEqual(data["state"], "ready")
        self.assertFalse(data["first"])
        self.assertTrue(old != cookie.session)
        self.assertFalse(self.reader.control(dict(op="state"))["pending"])
        self.session = cookie.session

    def test_15_minute_idle_and_12_hour_limits_auto_renew_without_another_approval(self):
        self.advance(IDLE)
        self.check_renewal()
        self.advance(LIFETIME, active=True)
        self.check_renewal()
        self.assertEqual(len(self.broker.profiles()), 1)

    def test_same_phone_browser_and_home_screen_copy_follow_one_revocation(self):
        # Model a home screen that copied only the persistent cookie.
        _, home = self.status("")
        self.assertTrue(home.session != self.session)
        self.assertEqual(self.status(self.session)[0]["state"], "ready")
        self.assertTrue(self.broker.revoke(self.uid))
        self.reader.control(dict(op="invalidate", id=self.uid))
        for token in (home.session, self.session, ""):
            self.assertNotEqual(self.status(token)[0]["state"], "ready")
        self.assertFalse(self.state.data["records"])

    def test_key_verification_interval_locks_instead_of_requesting_repairing(self):
        record = self.state.data["records"][self.uid]
        self.broker.update(self.uid, dict(record, key="a"*32))
        self.broker.keys.supported = True
        self.now += 30 * DAY
        self.reader.phone_checked = self.now
        result, cookie = self.status(self.session)
        self.assertEqual(result, {"state":"locked", "recover":True})
        self.assertIsNone(cookie)
        self.assertFalse(self.reader.control(dict(op="state"))["pending"])

    def test_no_success_if_revocation_cannot_be_written(self):
        with patch("mobile_store.atomic_write", side_effect=OSError("test only")):
            with self.assertRaises(Refusal):
                self.broker.revoke(self.uid)
        self.assertTrue(self.state.failed.is_set())
        with self.assertRaises(Refusal):
            self.status("")
