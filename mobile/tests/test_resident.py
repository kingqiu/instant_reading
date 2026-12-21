"""Exercise 4C over real loopback HTTP and the sandbox. All device identities are synthetic."""
import http.client
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mobile_store import Cabinet, DAY, Broker
from private_link import NotReady, PrivateLink, inspect_status
from resident import Resident
from test_private import DOMAIN, HOST, MOBILE, LOCAL, IsolatedCLI, network, others
from test_rehearsal import Client, choose, identity
from transport import SESSION, REMEMBER, REMEMBER_DAYS, Refusal


def wait(condition, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return
        time.sleep(.05)
    raise AssertionError("timed out")


class Mobile:
    def __init__(self, app):
        self.app = app
        self.jar = {}

    def request(self, path, args=None, status=200, source=MOBILE[0], headers=None):
        port = self.app.phone.target
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.connect()
            conn.send(f"PROXY TCP4 {source} {LOCAL[0]} 30001 {port}\r\n".encode())
            conn.request("POST" if args is not None else "GET", path,
                         json.dumps(args).encode() if args is not None else None,
                         {"Host":HOST, "Origin":"https://" + HOST, "Content-Type":"application/json",
                          "Cookie":"; ".join(k+"="+v for k,v in self.jar.items()), **(headers or {})})
            res = conn.getresponse()
            assert res.status == status, (path, status, res.status)
            assert "no-store" in res.getheader("Cache-Control")
            for raw in res.headers.get_all("Set-Cookie", []):
                assert all(x in raw for x in ("Path=/", "Secure", "HttpOnly", "SameSite=Strict"))
                assert "Domain=" not in raw
                key, value = raw.split(";")[0].split("=", 1)
                assert key in (REMEMBER, SESSION)
                if value:
                    if key == REMEMBER:
                        assert "Max-Age=" + str(REMEMBER_DAYS * DAY) in raw
                    else:
                        assert "Max-Age" not in raw
                    self.jar[key] = value
                else:
                    assert "Max-Age=0" in raw
                    self.jar.pop(key, None)
            body = res.read()
            return json.loads(body) if args is not None else body
        except (http.client.RemoteDisconnected, ConnectionResetError, BrokenPipeError):
            if status is not None:
                raise
        finally:
            conn.close()

    def post(self, action, status=200, **args):
        return self.request("/api/" + action, args, status)


class ResidentFixture:
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.addCleanup(self.tmp.cleanup)
        self.cli = IsolatedCLI(0)
        for p in (patch("private_link.read_json", self.cli.read),
                  patch("rehearsal.qr", return_value=""), patch("private_link.qr", return_value=""),
                  patch("private_link.check_https", return_value=True),
                  patch.object(PrivateLink, "spawn", lambda current:self.spawn(current))):
            p.start()
            self.addCleanup(p.stop)
        self.app = None
        self.addCleanup(self.stop)
        self.start()

    def spawn(self, current):
        self.cli.port = current.target
        return self.cli.start()

    def start(self):
        self.app = Resident(self.root)
        self.app.retry_seconds = .1
        self.app.__enter__()
        self.admin = Client(self.app.admin_url)
        self.admin.admin("login", code=self.app.code)
        self.mobile = Mobile(self.app)
        self.assertTrue(self.app.healthy())

    def stop(self):
        if self.app:
            self.app.close()
            self.app = None

    def restart(self, *, activate=True):
        jar = dict(self.mobile.jar)
        self.stop()
        self.start()
        self.mobile.jar = jar
        if activate:
            self.app.reconnect()
            self.ready()

    def ready(self):
        wait(lambda:self.admin.admin("state")["phone"]["phase"] == "on")
        self.assertEqual(self.admin.admin("state")["phone"]["url"], "https://" + HOST)

    def activate(self):
        dev = inspect_status(self.cli.status).devices[0]
        self.admin.admin("phone-open", device=dev.uid, domain=DOMAIN, consent=True)
        self.ready()

    def publish(self):
        r = self.admin.admin("preview", revision=self.app.revision,
                             selection=[choose("coast"), choose("gallery","dawn","dusk")])
        self.admin.admin("publish", ticket=r["ticket"])

    def enroll(self, name="手机"):
        pending = self.mobile.post("pair", name=name)
        self.assertTrue(REMEMBER not in self.mobile.jar)
        entry = next(d for d in self.admin.admin("state")["pending"] if d["name"] == name)
        self.admin.admin("approve", id=entry["id"], code=pending["code"])
        old = self.mobile.jar[SESSION]
        resp = self.mobile.post("status")
        self.assertEqual(resp["state"], "ready")
        self.assertTrue(resp["remembered"])
        self.assertTrue(resp["first"])
        self.assertTrue(old != self.mobile.jar[SESSION])
        self.assertTrue(REMEMBER in self.mobile.jar)
        self.assertTrue(self.mobile.jar[REMEMBER] not in str(resp))
        return entry["id"]


class ResidentTest(ResidentFixture, unittest.TestCase):
    def test_empty_default_publish_restart_progress_and_revoke(self):
        self.assertEqual(self.app.grants, {})
        self.assertEqual(self.cli.opened, 0)
        self.activate()
        self.publish()
        uid = self.enroll()
        book = next(b for b in self.mobile.post("library", q="")["books"] if b["kind"]=="gallery")
        info = self.mobile.post("book", **identity(book))["book"]
        self.assertTrue(self.mobile.request(info["media"][1]["url"]))
        progress = self.mobile.post("progress", **identity(book), position=1, rev=0)["progress"]
        data = self.app.store.path.read_text()
        for secret in [*self.mobile.jar.values(), book["title"], HOST, MOBILE[0], str(self.root), "base64"]:
            self.assertTrue(secret not in data)
        self.assertEqual(self.app.store.path.stat().st_mode & 0o777, 0o600)
        old_session = self.mobile.jar[SESSION]
        self.mobile.jar.pop(SESSION)
        self.restart()
        self.mobile.post("library", 401, q="")
        state = self.mobile.post("status")
        self.assertEqual(state["progress"], progress)
        self.assertEqual(state["state"], "ready")
        self.assertTrue(self.mobile.jar[SESSION] != old_session)
        self.assertFalse(self.admin.admin("state")["pending"])
        self.mobile.post("progress", 409, **identity(book), position=0, rev=0)
        self.mobile.request(info["media"][1]["url"], status=404)
        self.assertEqual(len(self.mobile.post("library", q="")["books"]), 2)
        self.admin.admin("revoke", id=uid)
        self.mobile.post("library", 401, q="")
        self.restart()
        self.assertNotEqual(self.mobile.post("status")["state"], "ready")
        self.mobile.post("book", 401, **identity(book))
        self.assertFalse(self.admin.admin("state")["devices"])

    def test_admin_session_local_preview_and_pending_are_temporary(self):
        self.activate()
        cookie = self.admin.cookie
        local = Client(self.app.reader_url)
        code = local.post("pair", name="本机")["code"]
        entry = self.admin.admin("state")["pending"][0]
        self.admin.admin("approve", id=entry["id"], code=code)
        self.assertEqual(local.post("status")["state"], "ready")
        self.mobile.post("pair", name="未批准")
        self.restart()
        local.url = self.app.reader_url
        self.assertNotEqual(local.post("status")["state"], "ready")
        old = Client(self.app.admin_url)
        old.cookie = cookie
        old.admin("state", 401)
        self.assertFalse(self.admin.admin("state")["devices"])
        self.assertFalse(self.admin.admin("state")["pending"])
        self.assertNotEqual(self.mobile.post("status")["state"], "ready")

    def test_loss_recovery_offline_revoke_and_other_browser(self):
        self.activate()
        first = self.enroll()
        first_browser = self.mobile
        self.mobile = Mobile(self.app)
        self.assertEqual(self.mobile.post("status")["state"], "unpaired")
        self.mobile.post("library", 401, q="")
        self.enroll("另一个浏览器")
        self.cli.status["BackendState"] = "Stopped"
        self.app.phone.next_check = 0
        wait(lambda: self.app.phone.active is None)
        self.assertEqual(self.admin.admin("state")["phone"]["phase"], "resuming")
        self.assertEqual(len(self.admin.admin("state")["devices"]), 2)
        self.admin.admin("revoke", id=first)
        self.cli.status = network()
        self.ready()
        self.assertNotEqual(first_browser.post("status")["state"], "ready")
        self.assertEqual(self.mobile.post("status")["state"], "ready")
        self.assertEqual(len(self.admin.admin("state")["devices"]), 1)

    def test_restart_while_original_phone_asleep_requires_same_identity(self):
        self.activate()
        self.enroll()
        self.cli.status["Peer"]["b"]["Online"] = False
        self.assertFalse(inspect_status(self.cli.status).devices)
        self.restart()
        self.assertEqual(self.mobile.post("status")["state"], "ready")
        self.stop()
        self.cli.who["Node"]["StableID"] = "replacement"
        self.start()
        self.app.reconnect()
        self.assertIsNone(self.app.phone.active)

    def test_restart_with_unrelated_routes_keeps_url_browser_and_neighbors(self):
        self.cli.current = others()
        self.activate()
        self.enroll()
        self.restart()
        self.assertEqual(self.mobile.post("status")["state"], "ready")
        self.admin.admin("phone-close")
        self.assertEqual(self.cli.current, others())

    def test_localhost_phone_renamed_between_pairing_and_resume(self):
        self.cli.current = others()
        peer = self.cli.status["Peer"]["b"]
        peer.update(HostName="Localhost", DNSName="one-iphone.virtual.ts.net.")
        view = self.admin.admin("phone-list")
        self.assertEqual(view["devices"][0]["name"], "one-iphone")
        self.activate()
        self.enroll()
        pin = self.app.store.data["bindings"]
        peer["DNSName"] = "renamed-iphone.virtual.ts.net."
        self.app.phone.next_check = 0
        wait(lambda:self.admin.admin("state")["phone"].get("name")=="renamed-iphone")
        self.assertEqual(self.mobile.post("status")["state"], "ready")
        self.restart()
        self.assertEqual(self.admin.admin("state")["phone"]["name"],"renamed-iphone")
        self.assertEqual(self.app.store.data["bindings"],pin)
        self.assertEqual(self.mobile.post("status")["state"], "ready")
        saved = (self.root / "state.json").read_bytes().lower()
        for private in (b"localhost",b"one-iphone",b"renamed-iphone",b"virtual.ts.net"):
            self.assertNotIn(private,saved)
        self.admin.admin("phone-close")
        self.assertEqual(self.cli.current,others())

    def test_identity_changes_or_existing_route_do_not_reopen(self):
        self.activate()
        self.enroll()
        self.stop()
        self.cli.status["Peer"]["b"]["ID"] = "new"
        self.start()
        self.app.reconnect()
        self.assertIsNone(self.app.phone.active)
        self.cli.status = network()
        self.cli.status["Self"]["ID"] = "other"
        self.app.resume_at = 0
        self.app.reconnect()
        self.assertIsNone(self.app.phone.active)
        self.cli.status = network()
        self.cli.current = {"Web":{"other":{}}}
        self.app.resume_at = 0
        self.app.reconnect()
        self.assertEqual(self.cli.current, {"Web":{"other":{}}})
        self.assertEqual(self.cli.opened, 1)
        self.admin.admin("phone-close")
        self.assertEqual(self.app.store.data["records"], {})
        self.assertEqual(self.app.store.data["bindings"], [])

    def test_both_cookies_scope_and_precise_origin(self):
        self.activate()
        self.enroll()
        first = self.mobile
        self.mobile = Mobile(self.app)
        self.mobile.jar[SESSION] = first.jar[SESSION]
        self.assertNotEqual(self.mobile.post("status")["state"], "ready")
        self.assertEqual(first.post("status")["state"], "ready")
        first.request("/", source="100.67.3.4", status=None)
        first.request("/api/status", {}, 403, headers={"Origin":"https://other.example"})
        first.request("/api/admin/state", {}, 404)
        first.request("/?key=123", status=404)
        local = Client(self.app.reader_url)
        local.cookie = "; ".join(f"{k}={v}" for k,v in first.jar.items())
        self.assertEqual(local.post("status")["state"], "unpaired")

    def test_logout_and_shutdown_are_durable(self):
        self.activate()
        self.enroll()
        old = self.mobile.jar.copy()
        self.mobile.post("logout")
        self.assertFalse(self.mobile.jar)
        self.mobile.jar = old
        self.restart()
        self.assertNotEqual(self.mobile.post("status")["state"], "ready")
        self.enroll()
        self.admin.admin("access", enabled=False)
        self.restart(activate=False)
        self.assertFalse(self.app.enabled)
        self.assertFalse(self.admin.admin("state")["devices"])
        self.assertEqual(self.app.store.data["bindings"], [])
        self.admin.admin("access", enabled=True)
        self.activate()
        self.assertNotEqual(self.mobile.post("status")["state"], "ready")

    def test_withdrawn_item_and_its_progress_do_not_return(self):
        self.activate()
        self.publish()
        self.enroll()
        book = self.mobile.post("library", q="")["books"][0]
        self.mobile.post("progress", **identity(book), position=0, rev=0)
        self.admin.admin("withdraw", id=book["id"], revision=self.app.revision)
        self.restart()
        self.assertIsNone(self.mobile.post("status")["progress"])
        self.mobile.post("book", 404, **identity(book))
        self.assertEqual(len(self.mobile.post("library", q="")["books"]), 1)

    def test_remembered_browser_renews_then_expires(self):
        self.activate()
        self.enroll()
        now = self.app.store.clock()
        self.app.store.clock = lambda:now + 40 * DAY
        self.mobile.jar.pop(SESSION)
        self.assertEqual(self.mobile.post("status")["state"], "ready")
        self.app.store.clock = lambda:now + (40+REMEMBER_DAYS+1) * DAY
        self.mobile.jar.pop(SESSION)
        self.assertNotEqual(self.mobile.post("status")["state"], "ready")

    def test_cannot_persist_without_matching_admin_approval(self):
        self.activate()
        with self.assertRaises(Refusal):
            self.app.broker.request(dict(action="claim", id="0"*24, grant=self.app.broker.grant))
        self.mobile.post("pair", name="未批准")
        item = self.admin.admin("state")["pending"][0]
        self.admin.admin("approve",409,id=item["id"],code="invalid")
        self.assertFalse(self.app.broker.approvals)
        self.assertFalse(self.app.store.data["records"])
        self.admin.admin("approve",id=item["id"],code=item["code"])
        self.admin.admin("revoke",id=item["id"])
        self.assertNotEqual(self.mobile.post("status")["state"], "ready")
        self.assertFalse(self.app.store.data["records"])


class FileTests(unittest.TestCase):
    def test_exclusive_permission_and_corruption_fail_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder).resolve()
            state = Cabinet(path)
            with self.assertRaises(OSError):
                Cabinet(path)
            state.close()
            state.path.write_text("invalid")
            with self.assertRaises(ValueError):
                Cabinet(path)
            state.path.unlink()
            state.path.symlink_to(path/"instance")
            with self.assertRaises(OSError):
                Cabinet(path)
            path.chmod(0o755)
            with self.assertRaises(ValueError):
                Cabinet(path)

    def test_no_arbitrary_fields_or_out_of_scope_progress(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Cabinet(Path(folder).resolve())
            self.addCleanup(store.close)
            writer = Broker(store)
            for packet in ({"point":{"file":"/example"}}, {"action":"arbitrary"},
                           {"point":{"id":"unpublished","version":"0"*32,"position":0,"rev":1}}):
                with self.assertRaises(Refusal):
                    writer.request(packet)

    def test_restart_phone_identity_uses_stable_identity_and_domain(self):
        a = inspect_status(network())
        ident = a.binding(a.devices[0])
        obj = network()
        obj["Peer"]["b"]["TailscaleIPs"] = ["100.101.10.1"]
        b = inspect_status(obj)
        self.assertEqual(ident,b.binding(b.devices[0]))
        obj["Self"]["DNSName"] = obj["CertDomains"][0] = "new.virtual.ts.net"
        c = inspect_status(obj)
        self.assertNotEqual(ident,c.binding(c.devices[0]))
