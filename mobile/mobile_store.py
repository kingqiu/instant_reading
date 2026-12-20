"""4C controller-only state. Only a digest points to the local shelf manifest."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
import threading
import time

from catalog import _selection
from transport import REMEMBER_DAYS, Refusal, encode, receive_packet, require, send_packet

DAY = 86400
MAX_BROWSERS = 12
MAX_STATE = 192 * 1024


def private_dir(directory):
    path = Path(directory).absolute()
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o700 or path.resolve() != path):
        raise ValueError("unsafe application directory")
    return path


def private_file(path, flags):
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
            or info.st_mode & 0o077):
        os.close(fd)
        raise ValueError("unsafe state file")
    return fd


def atomic_write(path, data, mode=0o600):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".qy-", delete=False) as f:
        name = f.name
        try:
            os.fchmod(f.fileno(), mode)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            os.replace(name, path)
        finally:
            if os.path.exists(name):
                os.unlink(name)
    parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)


def hashed(value):
    return hashlib.sha256(value.encode()).hexdigest()


def hex_id(s, n):
    return type(s) is str and len(s) == n and re.fullmatch("[0-9a-f]+", s) is not None


def check_state(data):
    def ensure(condition):
        if not condition:
            raise ValueError("invalid 4C state")
    ensure(type(data) is dict and data.keys() - {"publication","starTable","starPoints","writer"} == {
        "format", "enabled", "binding", "records", "shelf", "counter", "progress"})
    ensure(data["format"] == 1 and type(data["enabled"]) is bool)
    ensure(data["binding"] is None or (data["enabled"] and hex_id(data["binding"], 64)))
    records = data["records"]
    ensure(type(records) is dict and len(records) <= MAX_BROWSERS)
    ensure(not records or data["binding"])
    writer=data.get("writer")
    if writer is not None:
        ensure(type(writer) is dict and writer.keys()=={"id","vault","epoch"} and
               writer["id"] in records and hex_id(writer["vault"],32) and hex_id(writer["epoch"],32))
    for uid, row in records.items():
        ensure(hex_id(uid, 24) and type(row) is dict and row.keys() == {
            "name", "digest", "seen", "created", "key", "verified", "locked"})
        ensure(hex_id(row["digest"], 64) and type(row["name"]) is str
               and 0 < len(row["name"]) <= 32 and row["name"].isprintable())
        ensure(all(type(row[k]) is int and row[k] > 0 for k in ("seen", "verified", "created")))
        ensure(type(row["locked"]) is bool and (row["key"] or not row["locked"]))
        ensure(row["key"] is None or (type(row["key"]) is str and
               re.fullmatch(r"[A-Za-z0-9_-]{20,4096}", row["key"])))
    ensure(len({v["digest"] for v in records.values()}) == len(records))
    shelf = data["shelf"]
    ensure(type(shelf) is dict)
    publication = data.get("publication")
    ensure(publication is None or (hex_id(publication,64) and not shelf))
    stars = data.get("starTable")
    ensure(stars is None or (hex_id(stars,64) and not shelf))
    points=data.get("starPoints",{})
    ensure(type(points) is dict and len(points)<=256 and (not points or stars))
    for uid,point in points.items():
        ensure(hex_id(uid,24) and type(point) is dict and point.keys()=={"version","rev","position"}
               and hex_id(point["version"],32) and type(point["position"]) is int and point["position"]>=0
               and type(point["rev"]) is int and 0<point["rev"]<=data["counter"])
    _selection([dict(id=k, options=v["options"]) for k, v in shelf.items()])
    for entry in shelf.values():
        ensure(entry.keys() == {"options", "source", "version", "count"}
               and hex_id(entry["source"], 24) and hex_id(entry["version"], 32)
               and type(entry["count"]) is int and entry["count"] > 0)
    ensure(type(data["counter"]) is int and data["counter"] >= 0)
    p = data["progress"]
    if p is not None:
        ensure(type(p) is dict and p.keys() == {"id", "version", "rev", "position"}
               and type(p["position"]) is int and p["position"] >= 0
               and (((publication or stars) and hex_id(p["id"],24) and hex_id(p["version"],32))
                    or (p["id"] in shelf and p["version"] == shelf[p["id"]]["version"]
                        and p["position"] < shelf[p["id"]]["count"]))
               and type(p["rev"]) is int and 0 < p["rev"] == data["counter"])


class Cabinet:
    """Single owner. Each successful modification has reached disk before acknowledgment."""

    def __init__(self, root, clock=time.time):
        self.root = private_dir(root)
        self.path = self.root / "state.json"
        self.clock = clock
        self.lock = threading.RLock()
        self.failed = threading.Event()
        self.published = None
        self.handle = private_file(self.root / "instance", os.O_CREAT | os.O_RDWR)
        try:
            fcntl.flock(self.handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                fd = private_file(self.path, os.O_RDONLY)
            except FileNotFoundError:
                self.data = dict(format=1, enabled=True, binding=None, shelf={}, records={},
                                 counter=0, progress=None)
                self.commit()
            else:
                with os.fdopen(fd, "rb") as f:
                    raw = f.read(MAX_STATE + 1)
                if len(raw) > MAX_STATE:
                    raise ValueError("state too large")
                self.data = json.loads(raw)
                check_state(self.data)
                if encode(self.data) != raw:
                    raise ValueError("noncanonical state")
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.handle is not None:
            os.close(self.handle)
            self.handle = None

    def commit(self, **updates):
        with self.lock:
            require(not self.failed.is_set(), 503, "storage")
            data = dict(self.data, **updates)
            try:
                check_state(data)
                raw = encode(data)
                if len(raw) > MAX_STATE:
                    raise ValueError("state too large")
                atomic_write(self.path, raw)
            except Exception:
                self.failed.set()
                raise Refusal(503, "storage") from None
            self.data = data

    def shelf(self, selection, grants):
        with self.lock:
            options = {i["id"]: i["options"] for i in selection}
            shelf = {uid: dict(source=g["source"], version=g["book"]["version"],
                               count=g["book"]["count"], options=options[uid])
                     for uid, g in grants.items()}
            p = self.data["progress"]
            if p and shelf.get(p["id"], {}).get("version") != p["version"]:
                p = None
            if shelf != self.data["shelf"]:
                self.commit(shelf=shelf, progress=p)

    def save_point(self, point):
        # Bound the only mutable data from the reader to the live approved edition.
        require(type(point) is dict and point.keys() == {"id", "version", "rev", "position"})
        shelf = self.published.lookup if self.published else self.data["shelf"]
        item = shelf.get(point["id"]) if type(point["id"]) is str else None
        require(item and item["version"] == point["version"] and
                type(point["position"]) is int and 0 <= point["position"] < item["count"]
                and type(point["rev"]) is int and point["rev"] == self.data["counter"] + 1,
                409, "stale")
        changes={}
        if item.get("starred"):
            points=dict(self.data.get("starPoints",{}))
            points.pop(point["id"],None)
            points[point["id"]]={k:v for k,v in point.items() if k!="id"}
            changes["starPoints"]=dict(list(points.items())[-256:])
        self.commit(progress=point, counter=point["rev"],**changes)
        return {"ok": True}


class Broker:
    """The sandbox's second socket accepts only small, fixed-schema operations.

    The local administrator alone can reserve enrollment. The reader cannot
    select a device, publish, change a path or grant itself a new enrollment.
    """
    def __init__(self, cabinet):
        self.store = cabinet
        self.lock = cabinet.lock
        self.approvals = {}
        self.grant = None
        self.keys = None

    def serve(self, sock):
        with sock:
            try:
                while True:
                    packet = receive_packet(sock, 16 * 1024)
                    try:
                        with self.lock:
                            reply = self.request(packet)
                    except Refusal as exc:
                        reply = dict(status=exc.status, **exc.payload)
                    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
                        reply = dict(status=400, error="invalid")
                    send_packet(sock, reply)
            except (ValueError, OSError, EOFError, RecursionError):
                return

    def attach(self, active):
        from passkeys import Passkeys
        with self.lock:
            pin = active["network"].binding(active["device"])
            require(self.store.data["binding"] in (None, pin) and self.store.data["enabled"], 409, "changed")
            if not self.store.data["binding"]:
                self.store.commit(binding=pin)
            self.keys = Passkeys(active["link"]["host"])
            self.grant = active["link"]["grant"]

    def detach(self, forget=False, enabled=None):
        with self.lock:
            self.grant = self.keys = None
            self.approvals.clear()
            if forget:
                updates = dict(binding=None, records={},writer=None)
                if enabled is not None:
                    updates["enabled"] = enabled
                self.store.commit(**updates)

    def reserve(self, item):
        with self.lock:
            now = self.store.clock()
            self.approvals = {k:v for k,v in self.approvals.items() if v[1] >= now}
            records = self.store.data["records"]
            require(self.grant and len(records) + len(self.approvals) < MAX_BROWSERS, 409, "limit")
            require(item["id"] not in records, 409, "stale")
            self.approvals[item["id"]] = (item["name"], now + min(120, item["expiresIn"]))

    def revoke(self, uid):
        with self.lock:
            was_pending = self.approvals.pop(uid, None)
            records = self.store.data["records"]
            if uid in records:
                writer=self.store.data.get("writer")
                self.store.commit(records={k:r for k,r in records.items() if k != uid},
                                  writer=None if writer and writer["id"]==uid else writer)
                if self.keys:
                    self.keys.clear()
                return True
            return was_pending is not None

    def profiles(self):
        with self.lock:
            return [dict(id=uid, name=r["name"], phone=True, saved=True, passkey=bool(r["key"]))
                    for uid,r in self.store.data["records"].items()]

    def update(self, uid, record):
        records = {**self.store.data["records"], uid:record}
        self.store.commit(records=records)

    def request(self, packet):
        data = self.store.data
        require(not self.store.failed.is_set(), 503, "storage")
        if packet.keys() == {"fetch","key","revision"}:
            snapshot = self.store.published
            require(snapshot and data["enabled"] and snapshot.revision == packet["revision"],404,"missing")
            return snapshot.fetch(packet["fetch"],packet["key"])
        if packet.keys() == {"point"}:
            return self.store.save_point(packet["point"])
        require(self.grant and packet.get("grant") == self.grant and data["enabled"], 403, "paused")
        op = packet["action"]
        now = int(self.store.clock())
        records = data["records"]
        if op == "claim" and packet.keys() == {"action", "grant", "id"}:
            uid = packet["id"]
            entry = self.approvals.pop(uid, None)
            require(entry and now < entry[1] and uid not in records and len(records) < MAX_BROWSERS,
                    409, "stale")
            token = secrets.token_urlsafe(32)
            self.update(uid, dict(name=entry[0], digest=hashed(token), seen=now, created=now,
                                  verified=now, key=None, locked=False))
            return dict(browser=token)
        require(packet.keys() == {"grant", "action", "proof", "args"})
        proof, args = packet["proof"], packet["args"]
        require(type(args) is dict and type(proof) is str and len(proof) <= 128)
        code = hashed(proof)
        uid = next((k for k,r in records.items() if secrets.compare_digest(r["digest"], code)), None)
        row = records.get(uid)
        if op == "forget" and not args:
            if uid:
                self.revoke(uid)
            return {"id":uid}
        if row and not 0 <= now - row["seen"] < REMEMBER_DAYS * DAY:
            row = None
        recovery = any(r["key"] for r in records.values()) and self.keys.supported
        locked = row and (row["locked"] or row["key"] and now - row["verified"] >= 30 * DAY)
        if op == "resume" and not args:
            if not row or locked:
                return dict(state="locked" if locked else "unknown", recover=recovery)
            renew = now - row["seen"] >= DAY
            if renew:
                self.update(uid, dict(row, seen=now))
            return dict(state="ready", id=uid, name=row["name"], renew=renew,
                        passkey=bool(row["key"]))
        if op == "unlock-start" and not args:
            require(recovery, 409, "unavailable")
            return self.keys.begin(records, now)
        if op == "unlock-finish":
            # The credential is looked up in the *current* set after signature verification.
            found = self.keys.finish(args, records, now)
            token = secrets.token_urlsafe(32)
            self.update(found, dict(records[found], digest=hashed(token), seen=now, verified=now, locked=False))
            return dict(id=found, browser=token, name=records[found]["name"])
        require(row and not locked, 401, "unauthorized")
        if op=="ink-access" and not args:
            return dict(epoch=self.store.ink.access(uid))
        if op=="ink":
            return self.store.ink.phone(uid,args)
        if op == "lock" and not args:
            require(row["key"] and self.keys.supported, 409, "unavailable")
            self.update(uid, dict(row, locked=True))
            return {"id":uid}
        require(not row["key"] and now - row["created"] < 600, 409, "stale")
        if op == "register-start" and not args:
            return self.keys.begin(records, now, uid)
        if op == "register-finish":
            key = self.keys.finish(args, records, now, uid)
            self.update(uid, dict(row, key=key, verified=now))
            return {"ok":True}
        raise Refusal(404, "missing")
