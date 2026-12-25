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

import offline_access
from catalog import _selection
from reading_points import changes, valid_order
from transport import REMEMBER_DAYS, Refusal, encode, receive_packet, require, send_packet

DAY = 86400
MAX_BROWSERS = 12
# Both publication types are bounded by MAX_ITEMS (12,000 each). Store
# positions and timing only, never paths, device names from Tailscale, or text.
MAX_STATE = 10 << 20
MAX_PHONES = MAX_BROWSERS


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


def upgrade(data):
    """Derive owners from the unique legacy binding, never the first online peer.

    A malformed legacy record stays untouched on disk. Persist the new schema
    with the next atomic state change, not before the service starts.
    """
    if type(data) is not dict or type(data.get("format")) is not int or data["format"] != 1:
        return data
    if (data.keys() - {"publication","starTable","starPoints","writer"} !=
           {"format","enabled","binding","records","shelf","counter","progress"}):
        raise ValueError("invalid legacy state")
    result = data.copy()
    pin = result.pop("binding")
    writer = result.pop("writer",None)
    if (type(data["records"]) is not dict or
            any(type(r) is not dict or "pin" in r for r in data["records"].values())):
        raise ValueError("invalid legacy records")
    writers = {}
    if writer is not None:
        if (type(writer) is not dict or writer.keys() != {"id","vault","epoch"}
                or not hex_id(writer["id"],24)):
            raise ValueError("invalid legacy writer")
        writers[writer["id"]] = dict(vault=writer["vault"],epoch=writer["epoch"])
    result.update(format=2, bindings=[] if pin is None else [pin], writers=writers,
                  records={uid:dict(r,pin=pin) for uid,r in data["records"].items()})
    check_state(result)
    point = data["progress"]
    if point and data.get("publication") and point["id"] not in data.get("starPoints",{}):
        result["folderPoints"] = {point["id"]:{k:v for k,v in point.items() if k!="id"}}
    return result


def check_state(data):
    def ensure(condition):
        if not condition:
            raise ValueError("invalid 4C state")
    ensure(type(data) is dict and data.keys() - {"publication","starTable","starPoints","folderPoints","starLast"} == {
        "format", "enabled", "bindings", "records", "writers", "shelf", "counter", "progress"})
    ensure(type(data["format"]) is int and data["format"] == 2 and type(data["enabled"]) is bool)
    pins = data["bindings"]
    ensure(type(pins) is list and len(pins)<=MAX_PHONES and (not pins or data["enabled"])
           and all(hex_id(pin,64) for pin in pins) and len(pins)==len(set(pins)))
    records = data["records"]
    ensure(type(records) is dict and len(records)<=MAX_BROWSERS)
    ensure(type(data["writers"]) is dict)
    for uid, setting in data["writers"].items():
        ensure(uid in records and type(setting) is dict and setting.keys()=={"vault","epoch"}
               and hex_id(setting["vault"],32) and hex_id(setting["epoch"],32))
    for uid, row in records.items():
        ensure(hex_id(uid, 24) and type(row) is dict and row.keys() == {
            "name", "digest", "seen", "created", "key", "verified", "locked", "pin"}
            and row["pin"] in pins)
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
    ensure(type(data["counter"]) is int and data["counter"] >= 0)
    for field, permission in (("starPoints",stars), ("folderPoints",publication)):
        points=data.get(field,{})
        ensure(type(points) is dict and len(points)<=12000 and (not points or permission))
        for uid,point in points.items():
            ensure(hex_id(uid,24) and type(point) is dict and point.keys()-{"order"}=={"version","rev","position"}
                   and hex_id(point["version"],32) and type(point["position"]) is int and point["position"]>=0
                   and type(point["rev"]) is int and 0<point["rev"]<=data["counter"])
            if "order" in point:
                ensure(valid_order(point["order"]))
    ensure(data.get("starLast") is None or data["starLast"] in data.get("starPoints",{}))
    _selection([dict(id=k, options=v["options"]) for k, v in shelf.items()])
    for entry in shelf.values():
        ensure(entry.keys() == {"options", "source", "version", "count"}
               and hex_id(entry["source"], 24) and hex_id(entry["version"], 32)
               and type(entry["count"]) is int and entry["count"] > 0)
    p = data["progress"]
    if p is not None:
        ensure(type(p) is dict and p.keys() == {"id", "version", "rev", "position"}
               and type(p["position"]) is int and p["position"] >= 0
               and (((publication or stars) and hex_id(p["id"],24) and hex_id(p["version"],32))
                    or (p["id"] in shelf and p["version"] == shelf[p["id"]]["version"]
                        and p["position"] < shelf[p["id"]]["count"]))
               and type(p["rev"]) is int and 0 < p["rev"] <= data["counter"])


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
                self.data = dict(format=2, enabled=True, bindings=[], writers={}, shelf={}, records={},
                                 counter=0, progress=None)
                self.commit()
            else:
                with os.fdopen(fd, "rb") as f:
                    raw = f.read(MAX_STATE + 1)
                if len(raw) > MAX_STATE:
                    raise ValueError("state too large")
                saved = json.loads(raw)
                if encode(saved) != raw:
                    raise ValueError("noncanonical state")
                self.data = upgrade(saved)
                check_state(self.data)
            self.original_browsers = offline_access.original_browsers(self)
            self.notice_key = offline_access.notice_key(self)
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

    def save_point(self, point, order=None, seen=None):
        # Bound the only mutable data from the reader to the live approved edition.
        require(type(point) is dict and point.keys() == {"id", "version", "rev", "position"})
        shelf = self.published.lookup if self.published else self.data["shelf"]
        item = shelf.get(point["id"]) if type(point["id"]) is str else None
        require(item and item["version"] == point["version"] and
                type(point["position"]) is int and 0 <= point["position"] < item["count"]
                and type(point["rev"]) is int and point["rev"] == self.data["counter"] + 1,
                409, "stale")
        if self.published:
            update=changes(self.data,self.published,point,order,seen,int(self.clock()*1000))
        else:
            require(order is None)
            update=dict(progress=point,counter=point["rev"])
        if update:
            self.commit(**update)
        return dict(ok=True,accepted=bool(update),progress=self.data["progress"],counter=self.data["counter"])


class Broker:
    """The sandbox's second socket accepts only small, fixed-schema operations.

    The local administrator alone can reserve enrollment. The reader cannot
    select a device, publish, change a path or grant itself a new enrollment.
    """
    def __init__(self, cabinet):
        self.store = cabinet
        self.lock = cabinet.lock
        self.approvals = {}
        self.channels = {}  # ephemeral grant -> (approved stable binding, device-scoped passkeys)

    @property
    def grant(self):
        return next(iter(self.channels),None)

    @property
    def keys(self):
        return self.channels[self.grant][1] if self.channels else None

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
        pin = active["network"].binding(active["device"])
        self.route({pin:active["link"]}, [pin])

    def route(self, links, pins):
        """Install an exact set of verified grants. Retired grants never resume."""
        from passkeys import Passkeys
        with self.lock:
            data = self.store.data
            require(data["enabled"] and set(links) <= set(pins),409,"changed")
            channels = {}
            for pin, link in links.items():
                grant = link["grant"]
                prior = self.channels.get(grant)
                require(grant not in channels and (not prior or prior[0]==pin),409,"changed")
                channels[grant] = prior or (pin, Passkeys(link["host"]))
            if list(pins) != data["bindings"]:
                records = {i:r for i,r in data["records"].items() if r["pin"] in pins}
                writers = {i:w for i,w in data["writers"].items() if i in records}
                self.store.commit(bindings=list(pins),records=records,writers=writers)
            self.approvals = {i:r for i,r in self.approvals.items() if r[2] in channels}
            self.channels = channels

    def detach(self, forget=False, enabled=None):
        with self.lock:
            self.channels.clear()
            self.approvals.clear()
            if forget:
                updates = dict(bindings=[], records={},writers={})
                if enabled is not None:
                    updates["enabled"] = enabled
                self.store.commit(**updates)

    def reserve(self, item, ink=False):
        with self.lock:
            now = self.store.clock()
            self.approvals = {k:v for k,v in self.approvals.items() if v[1] >= now}
            records = self.store.data["records"]
            grant = item.get("grant")
            require(grant in self.channels,409,"changed")
            require(len(records) + len(self.approvals) < MAX_BROWSERS, 409, "limit")
            require(item["id"] not in records, 409, "stale")
            vault = ""
            if ink:
                self.store.ink.mount()
                vault = self.store.ink.vault
                require(vault,409,"stale")
                self.store.ink.load()
            self.approvals[item["id"]] = (item["name"], now + min(120, item["expiresIn"]),grant,vault)

    def revoke(self, uid):
        with self.lock:
            was_pending = self.approvals.pop(uid, None)
            records = self.store.data["records"]
            if uid in records:
                self.store.commit(records={k:r for k,r in records.items() if k != uid},
                                  writers={k:w for k,w in self.store.data["writers"].items() if k!=uid})
                for pin,keys in self.channels.values():
                    if pin==records[uid]["pin"]:
                        keys.clear()
                return True
            return was_pending is not None

    def profiles(self):
        with self.lock:
            return [dict(id=uid, name=r["name"], phone=True, saved=True, pin=r["pin"], passkey=bool(r["key"]))
                    for uid,r in self.store.data["records"].items()]

    def update(self, uid, record):
        records = {**self.store.data["records"], uid:record}
        self.store.commit(records=records)

    def request(self, packet):
        data = self.store.data
        require(not self.store.failed.is_set(), 503, "storage")
        # A phone can be removed while a request waits behind an admin action.
        # Recheck the exact saved browser again at the durable operation.
        authorized_actor = "actor" in packet
        if authorized_actor:
            packet=dict(packet)
            grant,uid,proof=packet.pop("actor")
            row=data["records"].get(uid)
            now=self.store.clock()
            require(row and self.channels.get(grant,(None,))[0]==row["pin"]
                    and secrets.compare_digest(row["digest"],hashed(proof))
                    and not row["locked"] and 0<=now-row["seen"]<REMEMBER_DAYS*DAY
                    and (not row["key"] or now-row["verified"]<30*DAY),401,"unauthorized")
        if packet.keys() == {"fetch","key","revision"}:
            snapshot = self.store.published
            require(snapshot and data["enabled"] and snapshot.revision == packet["revision"],404,"missing")
            if packet["fetch"] == "offline":
                require(authorized_actor, 403, "changed")
                return offline_access.available(snapshot, packet["key"], data)
            if packet["fetch"] == "offline-book":
                require(authorized_actor, 403, "changed")
                which, known = packet["key"]
                value = snapshot.fetch("book", which)
                value = dict(book=offline_access.detail(snapshot, value["book"], known))
            else:
                value=snapshot.fetch(packet["fetch"],packet["key"])
            if packet["fetch"] in ("book","offline-book"):
                book=value["book"]
                saved=data.get("folderPoints",{}).get(book["id"])
                if saved and saved["version"]==book["version"] and saved["position"]<book["count"]:
                    value=dict(book=dict(book,start=saved["position"]))
            return value
        if packet.keys()=={"point","movement","seen","revision"}:
            require(self.store.published and self.store.published.revision==packet["revision"]
                    and packet["movement"] is not None,409,"stale")
            return self.store.save_point(packet["point"],packet["movement"],packet["seen"])
        if packet.keys() == {"point"}:
            return self.store.save_point(packet["point"])
        grant = packet.get("grant")
        require(grant in self.channels and data["enabled"], 403, "paused")
        pin, keys = self.channels[grant]
        op = packet["action"]
        now = int(self.store.clock())
        records = {i:r for i,r in data["records"].items() if r["pin"]==pin}
        if op == "claim" and packet.keys() == {"action", "grant", "id"}:
            uid = packet["id"]
            entry = self.approvals.get(uid)
            require(entry and grant == entry[2] and now < entry[1] and uid not in data["records"]
                    and len(data["records"]) < MAX_BROWSERS,409,"stale")
            del self.approvals[uid]
            token = secrets.token_urlsafe(32)
            row = dict(name=entry[0],pin=pin,digest=hashed(token),seen=now,created=now,
                       verified=now,key=None,locked=False)
            writers = dict(data["writers"])
            if entry[3]:
                self.store.ink.mount()
                require(entry[3]==self.store.ink.vault,409,"stale")
                writers[uid] = dict(vault=entry[3],epoch=secrets.token_hex(16))
            self.store.commit(records={**data["records"],uid:row},writers=writers)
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
        recovery = any(r["key"] for r in records.values()) and keys.supported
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
            return keys.begin(records, now)
        if op == "unlock-finish":
            # The credential is looked up in the *current* set after signature verification.
            found = keys.finish(args, records, now)
            token = secrets.token_urlsafe(32)
            self.update(found, dict(records[found], digest=hashed(token), seen=now, verified=now, locked=False))
            return dict(id=found, browser=token, name=records[found]["name"])
        require(row and not locked, 401, "unauthorized")
        if op=="ink-access" and not args:
            epoch = self.store.ink.access(uid) if hasattr(self.store, "ink") else ""
            scope = offline_access.browser_id(uid, row)
            view = self.store.published
            stars = getattr(view, "stars", None)
            directory = getattr(view, "directory", view)
            pending = bool((data.get("starTable") and not (stars and stars.vault)) or
                           (data.get("publication") and not directory))
            return dict(epoch=epoch, offline=dict(scope=scope, default=scope in self.store.original_browsers,
                        notice=offline_access.notice(self.store, scope), pending=pending,
                        writer=data["writers"].get(uid,{}).get("epoch","") if pending else "",
                        published=bool(getattr(getattr(self.store,"ink",None),"vault",None))))
        if op=="ink":
            return self.store.ink.phone(uid,args)
        if op == "lock" and not args:
            require(row["key"] and keys.supported, 409, "unavailable")
            self.update(uid, dict(row, locked=True))
            return {"id":uid}
        require(not row["key"] and now - row["created"] < 600, 409, "stale")
        if op == "register-start" and not args:
            return keys.begin(records, now, uid)
        if op == "register-finish":
            key = keys.finish(args, records, now, uid)
            self.update(uid, dict(row, key=key, verified=now))
            return {"ok":True}
        raise Refusal(404, "missing")
