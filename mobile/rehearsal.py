"""Trusted local controller for a disposable 4B library. No desktop reader imports."""
import base64
import copy
import hashlib
import os
import secrets
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from catalog import Catalog
from private_link import CHECK_INTERVAL, NotReady, PrivateLink, qr
from transport import BASE, WORK, LocalHTTP, Refusal, receive_packet, require, send_packet

PREVIEW_TTL = 180
ADMIN_TTL = 3600


def bundle(books, media, prefix):
    """Use fresh opaque media names per grant, including when republishing a withdrawn item."""
    rewritten = {}
    for book in books:
        for obj, field in [(book, "cover")] + [(m, "url") for m in book["media"]]:
            if not obj.get(field):
                continue
            original = obj[field]
            if original not in rewritten:
                if not original.startswith("/media/") or original[7:] not in media:
                    raise ValueError("invalid asset")
                rewritten[original] = prefix + secrets.token_urlsafe(24)
            obj[field] = rewritten[original]
    return {path: media[original[7:]] for original, path in rewritten.items()}


def stamp(secret):
    return hashlib.sha256(secret.encode()).digest()


class Rehearsal:
    """A single, temporary local manager and a separately sandboxed reader."""

    work = WORK
    store_fd = -1

    def __init__(self):
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.selection = []
        self.grants = {}
        self.preview = None
        self.attempts = []
        self.reader = self.channel = self.httpd = self.runner = self.guard = None
        self.admin_session = None
        self.phone = None
        self.enabled = True
        self.temporary = None

    def __enter__(self):
        try:
            self.start()
            return self
        except BaseException:
            self.close()
            raise

    def __exit__(self, *_):
        self.close()

    def start(self):
        if sys.platform != "darwin" or os.geteuid() == 0:
            raise RuntimeError("请用普通 macOS 用户启动隔离试读")
        if self.work.is_symlink() or self.work.parent.is_symlink():
            raise RuntimeError("临时目录不可使用符号链接")
        self.work.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.temporary = tempfile.TemporaryDirectory(prefix="trial-", dir=self.work)
        root = Path(self.temporary.name)
        source = root / "source"
        source.mkdir(mode=0o700)
        self.catalog = Catalog(source)
        # Two non-secret sentinels in different access domains, never real system files.
        probes = [source / "test-private.txt", root / "test-control.txt"]
        for file in probes:
            file.write_text("4B synthetic access check", encoding="utf-8")
        self.channel, peer = socket.socketpair()
        self.channel.settimeout(8)
        with peer:
            descriptors = (peer.fileno(),) + ((self.store_fd,) if self.store_fd >= 0 else ())
            self.reader = subprocess.Popen(
                [sys.executable, "-I", "-B", "-S", "-c",
                 "import sys; sys.path.insert(0,'.'); from reader_service import run; "
                 "run(int(sys.argv[1]),0,int(sys.argv[2]))", str(peer.fileno()), str(self.store_fd)],
                cwd=BASE, pass_fds=descriptors, env={"LANG": "en_US.UTF-8"},
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        send_packet(self.channel, {"probes": [str(p) for p in probes]})
        info = receive_packet(self.channel)
        self.reader_url, self.checks, self.revision = info["url"], info["checks"], info["revision"]
        if self.checks != {"readDenied": 2, "writeDenied": 2, "outboundDenied": True}:
            raise RuntimeError("隔离自检未通过")
        self.phone = PrivateLink(info["phonePort"])
        self.restore()
        self.httpd = LocalHTTP("admin", self)
        self.admin_url = self.httpd.url
        self.issue_code()
        self.runner = threading.Thread(target=self.httpd.serve_forever, args=(0.1,), daemon=True)
        self.runner.start()
        self.guard = threading.Thread(target=self.monitor, daemon=True)
        self.guard.start()

    def restore(self):
        """4B always starts empty."""

    def reconnect(self):
        """4B does not reopen a disconnected relay."""

    def close(self):
        self.stop.set()
        if self.httpd:
            if self.runner and self.runner.is_alive():
                self.httpd.shutdown()
                self.runner.join()
            self.httpd.server_close()
        if self.guard:
            self.guard.join()
        with self.lock:
            if self.phone:
                self.phone.close()
            if self.channel:
                self.channel.close()
            if self.reader:
                try:
                    self.reader.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.reader.kill()
                    self.reader.wait()
            if self.temporary:
                self.temporary.cleanup()

    def command(self, op, **fields):
        # A reader can only reply to a command. It can never ask the parent to open a file.
        try:
            send_packet(self.channel, dict(op=op, **fields))
            reply = receive_packet(self.channel)
        except (OSError, ValueError, EOFError):
            self.channel.close()
            if self.reader.poll() is None:
                self.reader.kill()
            raise Refusal(503, "unavailable") from None
        if "error" in reply:
            raise Refusal(reply["status"], reply["error"])
        return reply

    def maintenance(self):
        """Persistent editions may schedule background work under the controller lock."""

    def monitor(self):
        try:
            while not self.stop.wait(1):
                with self.lock:
                    if self.reader.poll() is not None:
                        self.phone.close("lost")
                        return
                    if self.preview and time.time() >= self.preview["expires"]:
                        self.preview = None
                    for chosen in list(self.selection):
                        try:
                            self.catalog.verify([chosen])
                        except (ValueError, OSError):
                            self.withdraw(chosen["id"])
                    self.maintenance()
                    active = self.phone.active
                # Network checks must never delay withdrawal or revocation.
                if not active:
                    self.reconnect()
                elif time.monotonic() >= self.phone.next_check:
                    generation = active.get("generation")
                    valid = self.verify_active(active)
                    with self.lock:
                        if active is not self.phone.active or generation != active.get("generation"):
                            continue
                        if valid:
                            try:
                                if active.get("ready"):
                                    self.renew_phone(active, valid)
                                self.phone.next_check = time.monotonic() + CHECK_INTERVAL
                                continue
                            except Refusal:
                                pass
                        self.close_phone("lost")
        except Exception:
            # Never leave a stale shelf available if monitoring cannot continue.
            self.channel.close()
            self.phone.close("lost")

    def close_phone(self, reason=""):
        try:
            self.command("phone_close")
        finally:
            self.phone.close(reason)

    def open_phone(self, args):
        require(self.enabled, 409, "paused")
        require(args["consent"] is True and isinstance(args["device"], str)
                and isinstance(args["domain"], str), 400, "invalid")
        try:
            self.phone.open(args["device"], args["domain"])
        except NotReady as exc:
            raise Refusal(409, str(exc)) from None
        except OSError:
            raise Refusal(503, "unavailable") from None
        return self.prepare_phone()

    def prepare_phone(self):
        active = self.phone.active
        try:
            self.command("phone_probe", address=active["link"]["destinations"][0])
            threading.Thread(target=self.verify_phone, args=(active,), daemon=True).start()
        except (RuntimeError, Refusal):
            self.close_phone("lost")
            raise Refusal(503, "unavailable") from None
        return self.phone.state()

    def verify_phone(self, current):
        # Keep management, withdrawal and cancellation available while Tailscale
        # obtains its certificate. Never activate a cancelled or replaced grant.
        failure = "tls"
        try:
            if self.phone.tls_ready(current):
                failure = "lost"
                image = qr(current["url"])
                verified = self.verify_active(current)
                if verified:
                    failure = None
        except ssl.SSLCertVerificationError:
            failure = "certificate"
        except (socket.timeout, TimeoutError):
            failure = "tls_timeout"
        except ConnectionRefusedError:
            failure = "listening"
        except Exception:
            pass
        with self.lock:
            if self.stop.is_set() or current is not self.phone.active:
                return
            if not failure:
                try:
                    self.activate_phone(current, verified)
                    current.update(ready=True,qr=image)
                    self.phone.next_check = time.monotonic() + CHECK_INTERVAL
                    return
                except Refusal:
                    failure = "lost"
            self.close_phone(failure)

    def verify_active(self, current):
        return self.phone.valid(current)

    def renew_phone(self, current, verified):
        self.command("phone_refresh", grant=current["link"]["grant"])

    def activate_phone(self, current, verified):
        self.command("phone_open", link=current["link"])

    def issue_code(self):
        with self.lock:
            self.code = secrets.token_hex(6).upper()
            self.deadline = time.time() + 600
            self.admin_session = self.preview = None
            self.attempts.clear()
            return self.code

    def login(self, code):
        now = time.time()
        self.attempts = [ts for ts in self.attempts if now - ts < 60]
        require(len(self.attempts) < 6, 429, "limit")
        self.attempts.append(now)
        require(self.code and now < self.deadline and isinstance(code, str) and code.isascii()
                and secrets.compare_digest(code.strip().upper(), self.code), 401, "unauthorized")
        self.code = None
        token = secrets.token_urlsafe(32)
        self.admin_session = stamp(token)
        self.deadline = now + ADMIN_TTL
        self.attempts.clear()
        return {"ok": True}, token

    def authorized(self, token):
        return (self.admin_session is not None and time.time() < self.deadline and
                secrets.compare_digest(stamp(token), self.admin_session))

    def media(self, path, token):
        with self.lock:
            require(self.authorized(token), 401, "unauthorized")
            preview = self.preview
            require(preview and time.time() < preview["expires"] and path in preview["files"],
                    404, "missing")
            entry = preview["files"][path]
        def valid():
            with self.lock:
                return self.authorized(token) and self.preview is preview and time.time() < preview["expires"]
        return *entry, valid

    def stage(self, selection):
        self.preview = None
        try:
            books, media = self.catalog.preview(selection)
            files = bundle(books, media, "/api/admin/media/")
        except (ValueError, TypeError, OSError, KeyError):
            raise Refusal(400, "invalid") from None
        ticket = secrets.token_urlsafe(24)
        self.preview = dict(ticket=stamp(ticket), selection=selection, revision=self.revision,
                            expires=time.time() + PREVIEW_TTL, books=books, files=files)
        return {"ticket": ticket, "books": books}

    def publish(self, ticket):
        stage = self.preview
        require(stage and isinstance(ticket, str) and stamp(ticket) == stage["ticket"] and
                stage["revision"] == self.revision and time.time() < stage["expires"], 409, "stale")
        self.preview = None
        try:
            self.catalog.verify(stage["selection"])
        except (ValueError, OSError):
            raise Refusal(409, "stale") from None
        # Publish only the precise bytes already shown in the approved preview.
        grants = {}
        for raw in stage["books"]:
            uid = raw["id"]
            previous = self.grants.get(uid)
            if previous and previous["source"] == raw["version"]:
                grants[uid] = previous
                continue
            book = copy.deepcopy(raw)
            book["version"] = secrets.token_hex(16)
            media = {}
            paths = {}
            for obj, field in [(book, "cover")] + [(m, "url") for m in book["media"]]:
                if not obj.get(field):
                    continue
                link = obj[field]
                asset_id = paths.setdefault(link, secrets.token_urlsafe(24))
                mime, data = stage["files"][link]
                media[asset_id] = (mime, base64.b64encode(data).decode("ascii"))
                obj[field] = "/media/" + asset_id
            grants[uid] = dict(book=book, media=media, source=raw["version"])
        self.replace(stage["selection"], grants)

    def replace(self, selection, grants):
        revision = secrets.token_hex(12)
        self.command("replace", revision=revision, books=[g["book"] for g in grants.values()],
                     media={k: v for g in grants.values() for k, v in g["media"].items()})
        self.revision, self.selection, self.grants = revision, selection, grants
        self.preview = None

    def withdraw(self, uid):
        require(isinstance(uid, str) and uid in self.grants, 404, "missing")
        self.replace([c for c in self.selection if c["id"] != uid],
                     {k: g for k, g in self.grants.items() if k != uid})

    def post(self, path, args, token):
        with self.lock:
            require(not self.stop.is_set(), 503, "unavailable")
            if path == "/api/admin/login" and args.keys() == {"code"}:
                return self.login(args["code"])
            require(self.authorized(token), 401, "unauthorized")
            require(path.startswith("/api/admin/"), 404, "missing")
            action = path[len("/api/admin/"):]
            fields = {"state": set(), "preview": {"selection", "revision"}, "publish": {"ticket"},
                      "approve": {"id", "code"}, "deny": {"id"}, "revoke": {"id"},
                      "phone-list": set(), "phone-open": {"device", "domain", "consent"},
                      "phone-close": set(),
                      "withdraw": {"id", "revision"}, "access": {"enabled"}}
            if action=="approve" and getattr(self,"permanent",False) and "ink" in args:
                require(type(args["ink"]) is bool)
                fields[action] = {"id","code","ink","fence"}
            require(action in fields and args.keys() == fields[action], 400, "invalid")
            if "revision" in args:
                require(args["revision"] == self.revision, 409, "stale")
            if action == "state":
                return dict(**self.command("state"), readerUrl=self.reader_url,
                            phone=self.phone.state(), items=self.catalog.items(self.selection)), None
            if action == "phone-list":
                require(self.enabled, 409, "paused")
                return self.phone.inspect(), None
            if action == "phone-open":
                return self.open_phone(args), None
            if action == "phone-close":
                self.close_phone()
                return {"ok": True}, None
            if action == "preview":
                return self.stage(args["selection"]), None
            if action == "publish":
                self.publish(args["ticket"])
            elif action == "withdraw":
                self.withdraw(args["id"])
            else:
                if action == "access":
                    require(type(args["enabled"]) is bool)
                    self.preview = None
                    response = self.command(action, **args)
                    self.enabled = args["enabled"]
                    if not self.enabled:
                        self.phone.close()
                    return response, None
                return self.command(action, **args), None
            return {"ok": True}, None


def main():
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise SystemExit("请双击「打开轻阅4B.command」在本机终端中查看一次性管理码。")
    os.umask(0o077)
    try:
        with Rehearsal() as app:
            print("\n轻阅 4B  ·  虚拟书架\n")
            print("管理页  ", app.admin_url)
            print("仅限这台 Mac  ", app.reader_url)
            print("iPhone / iPad  请在管理页点「用手机阅读」，用手机扫描专用二维码。")
            print("\n一次性管理码  ", app.code, "  （10 分钟内有效）\n")
            print("请保留这个窗口。输入 q 回车结束试读并清空本次数据。")
            if "--no-browser" not in sys.argv[1:]:
                subprocess.run(["/usr/bin/open", app.admin_url], check=False)
            while app.reader.poll() is None:
                command = input("需要重新登录时输入 r 回车生成新码。\n").strip().lower()
                if command == "q":
                    break
                if command == "r":
                    print("新管理码  ", app.issue_code())
    except (KeyboardInterrupt, EOFError):
        pass
    except (OSError, RuntimeError, Refusal, ValueError):
        raise SystemExit("未能启动或维持隔离，试读已关闭。请检查 macOS 的运行环境。")


if __name__ == "__main__":
    main()
