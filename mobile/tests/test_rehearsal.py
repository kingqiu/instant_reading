"""Exercise the real two-process rehearsal, plus deterministic clock and stream checks."""
import hashlib
import base64
import http.client
import json
import re
import sys
import time
import unittest
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reader_service import Reader
from rehearsal import Rehearsal
from transport import Refusal


def choose(uid, *options):
    return {"id": uid, "options": list(options)}


def identity(book):
    return {k: book[k] for k in ("id", "version")}


def fingerprint(root):
    return {p.relative_to(root): (p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).digest())
            for p in root.rglob("*") if p.is_file()}


class Client:
    def __init__(self, url):
        self.url = url
        self.cookie = ""

    def request(self, path, data=None, status=200, headers=None, verb=None):
        parsed = urlsplit(self.url)
        assert re.fullmatch(r"qy-(admin|reader)-[a-f0-9]{16}\.localhost", parsed.hostname)
        assert parsed.port != 17839
        conn = http.client.HTTPConnection("127.0.0.1", parsed.port, timeout=4)
        h = {"Host": parsed.netloc, "Origin": self.url, "Cookie": self.cookie,
             "Content-Type": "application/json", **(headers or {})}
        method = verb or ("GET" if data is None else "POST")
        try:
            conn.request(method, path, json.dumps(data).encode() if data is not None else None, h)
            result = conn.getresponse()
            body = result.read()
            if result.status != status:
                raise AssertionError(f"{method} unexpected status {result.status}, expected {status}")
            assert "no-store" in result.getheader("Cache-Control", "")
            new_cookie = result.getheader("Set-Cookie")
            if new_cookie:
                assert all(flag in new_cookie for flag in ("Secure", "HttpOnly", "SameSite=Strict"))
                self.cookie = new_cookie.split(";")[0]
            if method == "HEAD" or not result.getheader("Content-Type").startswith("application/json"):
                return body
            return json.loads(body)
        finally:
            conn.close()

    def admin(self, action, status=200, **args):
        return self.request("/api/admin/" + action, args, status)

    def post(self, action, status=200, **args):
        return self.request("/api/" + action, args, status)


class RehearsalTests(unittest.TestCase):
    def setUp(self):
        self.app = Rehearsal().__enter__()
        self.addCleanup(self.app.close)
        self.before = fingerprint(self.app.catalog.root)
        self.admin = Client(self.app.admin_url)
        self.phone = Client(self.app.reader_url)
        self.code = self.app.code
        self.admin.admin("login", code=self.code)

    def tearDown(self):
        self.assertEqual(fingerprint(self.app.catalog.root), self.before)

    def state(self):
        return self.admin.admin("state")

    def pair(self, client=None, name="试读手机"):
        client = client or self.phone
        data = client.post("pair", name=name)
        self.assertTrue(data["state"] == "pending" and len(data["code"]) == 6)
        pending = next(i for i in self.state()["pending"] if i["code"] == data["code"])
        confirm = dict(id=pending["id"], code=data["code"])
        old = client.cookie
        self.admin.admin("approve", **confirm)
        self.admin.admin("approve", 409, **confirm)
        self.assertEqual(client.post("status")["state"], "ready")
        self.assertTrue(old != client.cookie)
        stale = Client(self.app.reader_url)
        stale.cookie = old
        stale.post("library", 401, q="")
        return pending["id"]

    def stage(self, *selected):
        return self.admin.admin("preview", revision=self.state()["revision"], selection=list(selected))

    def publish(self, *selected):
        stage = self.stage(*selected)
        self.admin.admin("publish", ticket=stage["ticket"])
        self.admin.admin("publish", 409, ticket=stage["ticket"])
        return {b["id"]: b for b in self.phone.post("library", q="")["books"]}

    def withdraw(self, uid):
        self.admin.admin("withdraw", id=uid, revision=self.state()["revision"])

    def test_separate_sandboxed_process_and_host_boundary(self):
        self.assertTrue(self.app.reader.pid and self.app.reader.poll() is None)
        self.assertEqual(self.app.checks, dict(readDenied=2, writeDenied=2, outboundDenied=True))
        self.assertEqual(self.app.httpd.socket.getsockname()[0], "127.0.0.1")
        self.assertNotEqual(self.app.admin_url, self.app.reader_url)
        self.assertNotEqual(urlsplit(self.app.admin_url).hostname, urlsplit(self.app.reader_url).hostname)
        self.phone.request("/", headers={"Host": "elsewhere.invalid"}, status=403)
        self.phone.request("/", headers={"Forwarded": "for=test"}, status=403)
        self.admin.request("/api/admin/state", {}, 403, headers={"Origin":self.app.reader_url})
        self.phone.request("/api/status", {}, 403, headers={"Origin":self.app.admin_url})
        self.phone.request("/api/status", {}, 415, headers={"Content-Type":"text/plain"})
        self.phone.request("/api/status?test", {}, 404)
        self.phone.request("/api/status", {"body": "a" * 9000}, 413)
        self.phone.request("/admin.js", status=401)
        self.admin.request("/reader.js", status=404)

    def test_reader_exits_if_trusted_channel_is_lost(self):
        self.pair()
        self.publish(choose("sky"))
        with self.app.lock:
            self.app.channel.close()
            self.assertEqual(self.app.reader.wait(timeout=3), 0)

    def test_admin_credential_one_time_and_reader_access_closed(self):
        other = Client(self.app.admin_url)
        other.admin("login", 401, code=self.code)
        other.admin("state", 401)
        self.phone.post("library", 401, q="")
        self.phone.post("pair", name="未确认")
        self.phone.post("library", 401, q="")
        item = self.state()["pending"][0]
        self.admin.admin("approve", 409, id=item["id"], code="invalid")
        self.admin.admin("deny", id=item["id"])
        self.assertEqual(self.phone.post("status")["state"], "denied")
        self.pair()
        self.assertEqual(self.phone.post("library", q="")["books"], [])
        for action in ("admin/state", "edit", "annotate", "save", "visibility", "shutdown",
                       "minutes", "admin/approve", "admin/access", "admin/publish", "admin/login"):
            self.phone.post(action, 404)
        self.phone.request("/api/book", {"path": "日常/铜铃日记.md"}, 404)
        self.phone.post("logout")
        self.phone.post("library", 401, q="")

    def test_new_management_code_revokes_previous_login_and_preview(self):
        stage = self.stage(choose("coast"))
        code = self.app.issue_code()
        self.admin.admin("state", 401)
        self.admin.admin("login", code=code)
        self.admin.admin("publish", 409, ticket=stage["ticket"])
        stage = self.stage(choose("sky"))
        with self.app.lock:
            self.app.preview["expires"] = 0
        self.admin.admin("publish", 409, ticket=stage["ticket"])
        self.assertFalse(any(item["selected"] for item in self.state()["items"]))

    def test_unknown_cookie_cannot_clear_parallel_tab_or_duplicate_name(self):
        pending = self.phone.post("pair", name="手机")
        other = Client(self.app.reader_url)
        other.post("pair", 409, name=" 手机 ")
        other.cookie = self.phone.cookie
        previous = other.cookie
        self.admin.admin("approve", id=self.state()["pending"][0]["id"], code=pending["code"])
        self.assertEqual(self.phone.post("status")["state"], "ready")
        self.assertEqual(other.post("status")["state"], "expired")
        self.assertTrue(other.cookie == previous)
        self.assertEqual(self.phone.post("status")["state"], "ready")

    def test_only_granted_content_can_be_found(self):
        self.pair()
        docs = self.publish(choose("coast", "highlight"), choose("sky"), choose("gallery", "dusk"))
        self.assertEqual(list(docs), ["coast", "sky", "gallery"])
        books = [self.phone.post("book", **identity(item))["book"] for item in docs.values()]
        self.assertEqual(books[2]["count"], 1)
        self.assertEqual(books[2]["media"][0]["caption"], "暮色")
        self.assertEqual(books[2]["media"][0]["url"], books[2]["cover"])
        self.assertEqual(len(books[0]["marks"]), 1)
        self.assertNotIn("note", books[0]["marks"][0])
        payload = json.dumps(books, ensure_ascii=False)
        for q in ("铜铃日记", "山鸢的秘密", "灰兔草稿", "红陶底片", "烛台暗号",
                  "蓝色书签", "intertidal", "晨雾", "正午", "橡木清单", "obsidian:", "https://", "<script"):
            self.assertNotIn(q, payload)
            self.assertEqual(self.phone.post("library", q=q)["books"], [])
        for q in ("退潮线", "夜空 北极星", "暮色"):
            self.assertEqual(len(self.phone.post("library", q=q)["books"]), 1)
        missing = [self.phone.post("book", 404, id=uid, version="none")
                   for uid in ("coast", "coast-en", "other")]
        self.assertEqual(missing[0], missing[1])
        self.assertEqual(missing[1], missing[2])
        self.publish(choose("coast", "thought"), choose("coast-en"))
        for q in ("蓝色书签", "InterTidal"):
            self.assertEqual(len(self.phone.post("library", q=q)["books"]), 1)
        self.phone.post("book", 404, **identity(docs["coast"]))

    def test_preview_and_revoked_media_never_reused(self):
        self.pair()
        spec = choose("gallery", "dawn", "dusk")
        stage = self.stage(spec)
        preview_path = stage["books"][0]["cover"]
        Client(self.app.admin_url).request(preview_path, status=401)
        self.admin.request(preview_path)
        self.phone.request(preview_path, status=404)
        self.assertFalse(self.phone.post("library", q="")["books"])
        self.admin.admin("publish", ticket=stage["ticket"])
        self.admin.request(preview_path, status=404)
        first = self.phone.post("library", q="")["books"][0]
        img = first["cover"]
        self.assertTrue(self.phone.request(img).startswith(b"\x89PNG"))
        Client(self.app.reader_url).request(img, status=401)
        self.phone.request(img, status=403, headers={"Sec-Fetch-Site":"cross-site"})
        prior = self.state()["revision"]
        stale = self.stage(spec, choose("guide"))
        self.withdraw("gallery")
        self.admin.admin("publish", 409, ticket=stale["ticket"])
        self.admin.admin("preview", 409, revision=prior, selection=[spec])
        self.phone.request(img, status=404)
        second = self.publish(spec)["gallery"]
        self.assertNotEqual(first["version"], second["version"])
        self.assertNotEqual(img, second["cover"])
        self.phone.request(img, status=404)
        self.phone.post("book", 404, **identity(first))

    def test_pdf_ranges_and_revoke_one_then_pause_everyone(self):
        uid = self.pair()
        tab = Client(self.app.reader_url)
        self.pair(tab, "平板")
        book = self.publish(choose("guide"))["guide"]
        path = tab.post("book", **identity(book))["book"]["media"][0]["url"]
        data = tab.request(path)
        self.assertTrue(data.startswith(b"%PDF"))
        tab.request(path, verb="HEAD")
        for span, expected in [("0-10",data[:11]), ("-20",data[-20:]), ("20-",data[20:])]:
            self.assertEqual(self.phone.request(path, status=206, headers={"Range":"bytes="+span}), expected)
        self.phone.request(path, status=416, headers={"Range":"bytes=20000-"})
        self.admin.admin("revoke", id=uid)
        self.phone.request(path, status=401, headers={"Range":"bytes=0-100"})
        self.assertEqual(tab.request(path), data)
        pending = Client(self.app.reader_url)
        pending.post("pair", name="待审")
        self.admin.admin("access", enabled=False)
        tab.request(path, status=403)
        self.assertFalse(self.state()["pending"])
        self.admin.admin("access", enabled=True)
        tab.post("library", 401, q="")
        self.assertFalse(self.state()["devices"])
        self.assertNotEqual(pending.post("status")["state"], "ready")

    def test_progress_bounded_conflict_and_revoked_version(self):
        self.pair()
        tab = Client(self.app.reader_url)
        self.pair(tab, "平板")
        docs = self.publish(choose("coast"), choose("sky"))
        a = identity(docs["coast"])
        for pos in (True, -1, 1.5, docs["coast"]["count"], "1"):
            self.phone.post("progress", 400, **a, position=pos, rev=0)
        self.phone.post("progress", 404, **a, position=0, rev=0, note="test")
        saved = self.phone.post("progress", **a, position=3, rev=0)["progress"]
        self.assertEqual(tab.post("book", **identity(docs["sky"]))["progress"], saved)
        self.assertEqual(tab.post("progress", 409, **a, position=5, rev=0)["progress"], saved)
        new = tab.post("progress", **a, position=5, rev=saved["rev"])["progress"]
        self.assertEqual(self.phone.post("status")["progress"], new)
        self.withdraw("sky")
        self.assertEqual(self.phone.post("library", q="")["progress"], new)
        self.publish(choose("coast", "highlight"))
        self.assertIsNone(tab.post("library", q="")["progress"])
        self.phone.post("progress", 404, **a, position=0, rev=new["rev"])

    def test_incomplete_preview_does_not_replace_shelf_and_missing_cover_is_withdrawn(self):
        self.pair()
        self.publish(choose("coast"))
        gallery = choose("gallery", "dawn")
        selected = self.stage(choose("coast"), gallery)
        source = self.app.catalog.root / "精选" / "dawn.png"
        saved = source.with_suffix(".held")
        data = source.read_bytes()
        # Simulate an incomplete sync on the generated fixture only.
        try:
            source.rename(saved)
            source.write_bytes(data[:24])
            self.admin.admin("publish", 409, ticket=selected["ticket"])
            self.assertEqual(len(self.phone.post("library", q="")["books"]), 1)
            source.write_bytes(data)
            docs = self.publish(choose("coast"), gallery)
            source.write_bytes(b"")
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline and len(self.phone.post("library", q="")["books"]) > 1:
                time.sleep(0.1)
            self.phone.request(docs["gallery"]["cover"], status=404)
            self.phone.post("book", **identity(docs["coast"]))
        finally:
            saved.replace(source)
        time.sleep(1.1)
        self.assertEqual(len(self.phone.post("library", q="")["books"]), 1)


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000
        self.reader = Reader(lambda: self.now)

    def connect(self):
        data, request = self.reader.post("/api/pair", dict(name="试读"), "")
        uid = self.reader.control({"op":"state"})["pending"][0]["id"]
        self.reader.control(dict(op="approve", id=uid, code=data["code"]))
        return self.reader.post("/api/status", {}, request)[1]

    def test_expiry_and_heartbeat_does_not_extend_lifetime(self):
        _, waiting = self.reader.post("/api/pair", dict(name="待审"), "")
        self.now += 120
        self.assertEqual(self.reader.post("/api/status", {}, waiting)[0]["state"], "expired")
        token = self.connect()
        for _ in range(15):
            self.now += 60
            status, _ = self.reader.post("/api/status", {}, token)
        self.assertEqual(status["state"], "expired")
        token = self.connect()
        for _ in range(71):
            self.now += 600
            self.reader.post("/api/library", dict(q=""), token)
        self.now += 600
        self.assertEqual(self.reader.post("/api/status", {}, token)[0]["state"], "expired")

    def test_download_guard_rechecks_between_chunks(self):
        token = self.connect()
        self.reader.media_files["/media/sample"] = ("image/png", bytes(100000))
        _, _, valid = self.reader.media("/media/sample", token)
        self.assertTrue(valid())
        files = {"sample": ["image/png", base64.b64encode(bytes(100000)).decode()]}
        self.reader.control({"op":"replace", "books":[], "media":files, "revision":"unchanged"})
        self.assertTrue(valid())
        self.reader.control({"op":"replace", "books":[], "media":{}, "revision":"new"})
        self.assertFalse(valid())
        with self.assertRaises(Refusal):
            self.reader.media("/media/sample", token)
