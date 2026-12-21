"""Isolated reader. Its only input after bootstrap is a trusted shelf over an inherited socket."""
import base64
import codecs
import ctypes
import errno
import hashlib
import os
import secrets
import socket
import sys
import threading
import time
import unicodedata
from collections import deque

from transport import LocalHTTP, Refusal, receive_packet, require, send_packet

IDLE = 900
LIFETIME = 43200
PAIR_TTL = 120
PHONE_LEASE = 18


def digest(token):
    return hashlib.sha256(token.encode()).digest()


def fold(s):
    return " ".join(unicodedata.normalize("NFKC", s).casefold().split())


def index_text(book):
    parts = [book["title"], book["label"], book["summary"]]
    parts.extend(b["text"] for b in book["blocks"])
    parts.extend(m["caption"] for m in book["media"])
    parts.extend(m.get("note", "") for m in book["marks"])
    return fold(" ".join(parts))


def summary(book):
    return {field: book[field] for field in
            ("id", "version", "title", "kind", "label", "summary", "count", "cover")
            if field in book}


class Reader:
    def __init__(self, clock=time.time):
        self.lock = threading.RLock()
        self.clock = clock
        self.enabled = True
        self.revision = secrets.token_hex(12)
        self.devices = {}
        self.requests = deque()
        self.progress = None
        self.counter = 0
        self.books, self.media_files, self.index = {}, {}, {}
        self.phone = None
        self.links = {}
        self.phone_checked = 0
        self.probe = None

    def disconnect_phone(self):
        self.phone = None
        self.links = {}
        self.probe = None
        self.devices = {key: d for key, d in self.devices.items() if not d["phone"]}

    def take_probe(self, address):
        # Exactly one connection from our own private address can wait for
        # the certificate. This is independent of all HTTP permissions.
        with self.lock:
            if (self.enabled and not self.phone and self.probe and
                    address == self.probe[0] and 0 <= self.clock() - self.probe[1] < 10):
                self.probe = None
                return True
            return False

    def match_phone(self, source, destination):
        with self.lock:
            self.expire()
            matches = [link for link in self.links.values() if source in link["sources"] and
                       destination in link["destinations"]]
            if self.enabled and len(matches)==1:
                return matches[0]
            return None

    def authorized_link(self, link):
        return self.links.get(link["grant"]) is link

    def set_links(self, links):
        # Keep unaffected link objects alive for active requests. A changed
        # source set invalidates stale sockets, not the remembered browser.
        updated = {}
        for link in links:
            grant = link["grant"]
            require(grant not in updated,409,"stale")
            old = self.links.get(grant)
            updated[grant] = old if old==link else link
        self.links = updated
        self.phone = next(iter(updated.values()),None)
        self.devices = {key:d for key,d in self.devices.items()
                        if not d["phone"] or key[0] in updated}

    def session_key(self, token, link):
        # A browser session cannot be moved between the Mac and a phone or
        # carried across a change of the approved Tailscale device.
        if link is not None:
            require(self.enabled and self.authorized_link(link), 403, "paused")
            if token:
                return link["grant"], digest(token)
        return digest(token)

    def expire(self):
        now = self.clock()
        if self.phone and not 0 <= now - self.phone_checked < PHONE_LEASE:
            self.disconnect_phone()
        for key, d in list(self.devices.items()):
            if d["state"] in ("pending", "approved"):
                expired = now >= d["until"]
            else:
                expired = now - d["active"] >= IDLE or now - d["created"] >= LIFETIME
            if expired or now < d["created"]:
                del self.devices[key]

    def state(self, key, link=None):
        if not self.enabled:
            return {"state": "paused"}, None
        d = self.devices.get(key)
        if not d:
            # A delayed poll from a second tab must not clear a newly rotated cookie.
            return {"state": "expired" if key != digest("") else "unpaired"}, None
        if d["state"] == "pending":
            return {"state": "pending", "code": d["code"],
                    "expiresIn": max(1, int(d["until"] - self.clock()))}, None
        if d["state"] in ("revoked", "denied"):
            return {"state": d["state"]}, None
        token = None
        if d["state"] == "approved":
            # Consume the short-lived request, rotate its cookie, never reuse the code.
            del self.devices[key]
            token = secrets.token_urlsafe(32)
            now = self.clock()
            d = dict(id=d["id"], name=d["name"], state="ready", created=now, active=now,
                     phone=d["phone"],grant=d.get("grant"))
            self.devices[self.session_key(token, link)] = d
        return {"state": "ready", "revision": self.revision, "device": d["name"],
                "progress": self.progress}, token

    def pair(self, key, name, link=None):
        require(self.enabled, 403, "paused")
        require(isinstance(name, str) and 0 < len(name.strip()) <= 32 and
                name.isprintable())
        if self.devices.get(key, {}).get("state") in ("revoked", "denied"):
            self.devices.pop(key)
        require(key not in self.devices, 409, "existing")
        require(not any(d["state"] in ("pending", "approved", "ready")
                        and d.get("grant")== (link["grant"] if link else None) and fold(name) == fold(d["name"])
                        for d in self.devices.values()),
                409, "duplicate")
        now = self.clock()
        while self.requests and now - self.requests[0] >= 60:
            self.requests.popleft()
        require(len(self.requests) < 12 and len(self.devices) < 40, 429, "limit")
        self.requests.append(now)
        token = secrets.token_urlsafe(32)
        key = self.session_key(token, link)
        used = {d.get("code") for d in self.devices.values()}
        code = None
        while code in used or code is None:
            code = f"{secrets.randbelow(1000000):06d}"
        self.devices[key] = dict(id=secrets.token_hex(12), name=name.strip(), state="pending", phone=bool(link),
                                 code=code, until=now + PAIR_TTL, created=now, active=now,
                                 grant=link["grant"] if link else None)
        return self.state(key)[0], token

    def require_access(self, key):
        require(self.enabled, 403, "paused")
        require(self.devices.get(key, {}).get("state") == "ready", 401, "unauthorized")

    def resolve(self, args):
        book = self.books.get(args["id"]) if isinstance(args["id"], str) else None
        require(book and args["version"] == book["version"], 404, "missing")
        return book

    def library(self,q):
        terms = fold(q).split()
        return [summary(book) for uid,book in self.books.items()
                if all(term in self.index[uid] for term in terms)]

    def detail(self,book):
        return book

    def post(self, path, args, token, *, link=None):
        with self.lock:
            self.expire()
            key = self.session_key(token, link)
            if path == "/api/status" and not args:
                return self.state(key, link)
            if path == "/api/pair" and args.keys() == {"name"}:
                return self.pair(key, args["name"], link)
            if path == "/api/logout" and not args:
                self.devices.pop(key, None)
                return {"ok": True}, ""
            self.require_access(key)
            result = {"revision": self.revision}
            if path == "/api/library" and args.keys() == {"q"}:
                q = args["q"]
                require(type(q) is str and len(q) <= 100)
                result["books"] = self.library(q)
            elif path == "/api/book" and args.keys() == {"id", "version"}:
                result["book"] = self.detail(self.resolve(args))
            elif path == "/api/progress" and args.keys() == {"id", "version", "position", "rev"}:
                book = self.resolve(args)
                pos, revision = args["position"], args["rev"]
                require(type(pos) is int and 0 <= pos < book["count"] and
                        type(revision) is int and revision >= 0)
                if revision != (self.progress["rev"] if self.progress else 0):
                    raise Refusal(409, "conflict", progress=self.progress)
                self.save_progress(book, pos)
            else:
                raise Refusal(404, "missing")
            self.devices[key]["active"] = self.clock()
            result["progress"] = self.progress
            return result, None

    def save_progress(self, book, pos):
        self.counter += 1
        self.progress = dict(id=book["id"], version=book["version"], position=pos, rev=self.counter)

    def media(self, path, token, *, link=None):
        with self.lock:
            self.expire()
            key = self.session_key(token, link)
            self.require_access(key)
            entry = self.media_files.get(path)
            require(entry is not None, 404, "missing")
        def valid():
            with self.lock:
                self.expire()
                return (self.enabled and self.devices.get(key, {}).get("state") == "ready"
                        and self.media_files.get(path) is entry)
        return *entry, valid

    def replace(self, packet):
        # Decode the full bundle before switching; the reader has no source fallback.
        books = {b["id"]: b for b in packet["books"]}
        files = {}
        for key, (mime, body) in packet["media"].items():
            path = "/media/" + key
            entry = (mime, base64.b64decode(body, validate=True))
            old = self.media_files.get(path)
            files[path] = old if old == entry else entry
        index = {k: index_text(v) for k, v in books.items()}
        self.books, self.media_files, self.index = books, files, index
        self.revision = packet["revision"]
        if self.progress:
            current = books.get(self.progress["id"])
            if not current or current["version"] != self.progress["version"]:
                self.progress = None

    def control(self, data):
        # Not an HTTP method. Only the trusted local parent holds the peer descriptor.
        with self.lock:
            self.expire()
            op = data["op"]
            if op == "state":
                pending, approved = [], []
                for d in self.devices.values():
                    info = dict(id=d["id"], name=d["name"], phone=d["phone"])
                    if getattr(self,"permanent",False) and d.get("grant"):
                        info["grant"] = d["grant"]
                    if d["state"] == "pending":
                        pending.append(dict(info, code=d["code"],
                                            expiresIn=max(1, int(d["until"] - self.clock()))))
                    elif d["state"] in ("approved", "ready"):
                        approved.append(info)
                return dict(enabled=self.enabled, pending=pending, devices=approved,
                            revision=self.revision)
            if op == "phone_probe":
                require(self.enabled and not self.phone, 409, "stale")
                self.probe = (data["address"], self.clock())
            elif op == "phone_open":
                require(self.enabled and not self.phone, 409, "stale")
                self.probe = None
                self.set_links(data.get("links") or [data["link"]])
                self.phone_checked = self.clock()
            elif op in ("phone_refresh", "phone_set"):
                require(self.phone and self.phone["grant"] == data["grant"], 409, "stale")
                if "links" in data:
                    self.set_links(data["links"])
                if op=="phone_refresh":
                    self.phone_checked = self.clock()
            elif op == "phone_close":
                self.disconnect_phone()
            elif op == "access":
                self.enabled = data["enabled"]
                if not self.enabled:
                    self.disconnect_phone()
                    self.devices.clear()
            elif op == "replace":
                self.replace(data)
            elif op in ("approve", "deny", "revoke"):
                device = next((d for d in self.devices.values() if d["id"] == data["id"]), None)
                require(device is not None, 404, "missing")
                if op == "revoke":
                    require(device["state"] in ("approved", "ready"), 409, "stale")
                    device["state"] = "revoked"
                else:
                    require(device["state"] == "pending", 409, "stale")
                    if op == "approve":
                        require(data["code"] == device["code"], 409, "stale")
                        device["state"] = "approved"
                    else:
                        device["state"] = "denied"
            else:
                raise Refusal(400, "invalid")
            return {"ok": True}


def isolate(probes, address):
    """Seal the running macOS process before serving the first request."""
    if sys.platform != "darwin":
        raise RuntimeError("requires macOS sandbox")
    # Prime lazy codec imports before relinquishing all file access.
    for key in ("ascii", "latin1", "utf-8", "idna"):
        codecs.lookup(key)
    for path in probes:
        with open(path, "rb") as fp:
            if not fp.read(1):
                raise RuntimeError("invalid synthetic probe")
    dial = socket.socket()
    error = ctypes.c_char_p()
    profile = b"(version 1)(deny default)(allow network-inbound)(allow sysctl-read)"
    if ctypes.CDLL(None).sandbox_init(profile, 0, ctypes.byref(error)) != 0:
        raise RuntimeError("isolation unavailable")
    def denied(fn):
        try:
            fn()
        except PermissionError as exc:
            if exc.errno in (errno.EPERM, errno.EACCES):
                return
        raise RuntimeError("isolation failed")
    for path in probes:
        for flags in (os.O_RDONLY, os.O_WRONLY):
            denied(lambda: os.close(os.open(path, flags)))
    denied(lambda: dial.connect(address))
    dial.close()
    return {"readDenied": len(probes), "writeDenied": len(probes), "outboundDenied": True}


def run(fd, port, store_fd=-1):
    control = socket.socket(fileno=fd)
    if store_fd >= 0:
        from trusted_reader import TrustedReader
        app = TrustedReader(socket.socket(fileno=store_fd))
    else:
        app = Reader()
    with LocalHTTP("reader", app, port) as httpd, LocalHTTP("reader", app, private=True) as phone:
        init = receive_packet(control)
        checks = isolate(init["probes"], httpd.server_address)
        send_packet(control, {"url": httpd.url, "checks": checks, "revision": app.revision,
                              "phonePort": phone.server_port})
        def commands():
            try:
                while True:
                    data = receive_packet(control)
                    try:
                        answer = app.control(data)
                    except Refusal as exc:
                        answer = {"status": exc.status, **exc.payload}
                    send_packet(control, answer)
            finally:
                # Never leave access open if the approving process disconnects.
                os._exit(0)
        threading.Thread(target=commands, daemon=True).start()
        threading.Thread(target=phone.serve_forever, daemon=True).start()
        httpd.serve_forever(poll_interval=0.2)


if __name__ == "__main__":
    run(int(sys.argv[1]), int(sys.argv[2]))
