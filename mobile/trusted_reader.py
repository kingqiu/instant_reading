"""Short reading sessions for 4C. Runs inside the same no-files/no-dial sandbox as 4B."""
import secrets
import base64
import time

from reader_service import Reader, digest
from transport import MAX_MESSAGE, Cookies, Refusal, receive_packet, require, send_packet


class TrustedReader(Reader):
    permanent = True

    def __init__(self, broker):
        super().__init__()
        self.broker = broker
        self.actor = None
        self.known_blocks = None
        self.broker.settimeout(6)
        self.passkeys = False
        self.directory = False
        self.stars = False
        self.aliases = {}

    def rpc(self, **request):
        # Always serialized under self.lock. A broken IPC channel must not leave
        # an old revision, a stale reply or cached authorization usable.
        try:
            if self.actor is not None and ("fetch" in request or "point" in request):
                request["actor"]=self.actor
            send_packet(self.broker, request)
            reply = receive_packet(self.broker, MAX_MESSAGE if "fetch" in request or
                                   request.get("action")=="ink" else 16384)
        except (ValueError, OSError, EOFError):
            self.enabled = False
            self.disconnect_phone()
            self.broker.close()
            raise Refusal(503, "unavailable") from None
        if "error" in reply:
            raise Refusal(reply["status"], reply["error"])
        return reply

    def save_progress(self, book, pos):
        point = dict(id=book["id"], version=book["version"], position=pos, rev=self.counter + 1)
        self.rpc(point=point)
        super().save_progress(book, pos)

    def invalidate(self, uid, revoke=False):
        for key, item in list(self.devices.items()):
            if item["phone"] and item["id"] == uid:
                if revoke:
                    item["state"] = "revoked"
                else:
                    del self.devices[key]

    def control(self, data):
        with self.lock:
            if data["op"]=="replace":
                self.directory = data.get("directory",False)
                self.stars = data.get("stars",False)
                self.aliases = {b["id"]:b for b in data.get("aliases",[])}
                if self.directory:
                    self.books = {b["id"]:b for b in data["books"]}
                    self.index, self.media_files = {}, {}
                    self.revision = data["revision"]
                    self.progress = data.get("progress")
                    if self.progress and (self.books.get(self.progress["id"]) or
                            self.aliases.get(self.progress["id"],{})).get("version") != self.progress["version"]:
                        self.progress = None
                    return {"ok":True}
            if data["op"] == "initial":
                self.counter, self.progress = data["counter"], data["progress"]
                return {"ok":True}
            if data["op"] == "invalidate":
                self.invalidate(data["id"], True)
                return {"ok":True}
            if data["op"] == "phone_open":
                self.passkeys = data.get("passkeys", False)
            return super().control(data)

    def start_session(self, link, profile, proof, *, fresh=False):
        now = self.clock()
        token = secrets.token_urlsafe(32)
        key = self.session_key(token, link)
        # Bound concurrent cookies for a duplicated Safari / Home Screen session.
        existing = [k for k, d in self.devices.items() if d["id"] == profile["id"]]
        for old in existing[:-3]:
            del self.devices[old]
        self.devices[key] = dict(id=profile["id"], name=profile["name"], phone=True,
                                 state="ready", grant=link["grant"], active=now, created=now, proof=digest(proof),
                                 passkey=profile.get("passkey", False), fresh=fresh)
        return key, token

    def status(self, link, key, proof):
        device = self.devices.get(key)
        cookies = None
        first = bool(device and device["state"] == "approved")
        if first:
            claim = self.rpc(grant=link["grant"], action="claim", id=device["id"])
            del self.devices[key]
            key, token = self.start_session(link, device, claim["browser"], fresh=True)
            cookies = Cookies(token, claim["browser"])
        elif not device:
            profile = self.rpc(grant=link["grant"], action="resume", args={}, proof=proof)
            if profile["state"] != "ready":
                state = "locked" if profile["state"] == "locked" else (
                    "expired" if proof or key != digest("") else "unpaired")
                return dict(state=state, recover=profile["recover"]), None
            key, token = self.start_session(link, profile, proof)
            cookies = Cookies(token, proof if profile["renew"] else None)
        result, _ = self.state(key, link)
        d = self.devices.get(key)
        if result["state"] == "ready":
            result["continuity"] = self.continuity(link,d)
            result["remembered"] = True
            access=self.rpc(grant=link["grant"],action="ink-access",proof=claim["browser"] if first else proof,
                            args={})
            if self.directory or access.get("offline",{}).get("pending"):
                result["offline"]=access["offline"]
            if self.directory:
                result["serverTime"]=int(time.time()*1000)
                result["readingRev"]=self.counter
                epoch=access["epoch"]
                if epoch:
                    result["ink"]=epoch
            result["first"] = first
            result["passkey"] = self.passkeys and d["passkey"]
            result["enroll"] = self.passkeys and d["fresh"] and not d["passkey"] and (
                self.clock() - d["created"] < 600)
        return result, cookies

    @staticmethod
    def continuity(link,device):
        # An equality tag, never a credential. A new phone grant or pairing
        # cannot inherit a hidden page's unsaved position, even with the same name.
        return digest("position:"+link["grant"]+":"+device["id"]).hex()[:24]

    def resolve(self,args):
        if type(args["id"]) is str and args["id"] in self.aliases:
            book=self.aliases[args["id"]]
            require(book["version"]==args["version"],404,"missing")
            return book
        return super().resolve(args)

    def state(self,key,link=None):
        reply,cookie=super().state(key,link)
        if reply["state"]=="ready" and self.stars:
            reply["stars"]=True
        return reply,cookie

    def library(self,q):
        if not self.directory:
            return super().library(q)
        if not q.strip():
            return list(self.books.values())
        result=self.rpc(fetch="search",key=q,revision=self.revision)
        return [self.books[uid] for uid in result["ids"]]

    def detail(self,book):
        if not self.directory:
            return super().detail(book)
        if self.known_blocks is not None:
            return self.rpc(fetch="offline-book",key=[book["id"],self.known_blocks],
                            revision=self.revision)["book"]
        return self.rpc(fetch="book",key=book["id"],revision=self.revision)["book"]

    def media(self, path, token, *, link=None, proof=""):
        with self.lock:
            if link is not None:
                self.expire()
                d = self.devices.get(self.session_key(token, link))
                require(d and d.get("proof") == digest(proof), 401, "unauthorized")
            if not self.directory:
                return super().media(path, token, link=link)
            self.expire()
            key=self.session_key(token,link)
            self.require_access(key)
            revision=self.revision
            actor={"actor":[link["grant"],self.devices[key]["id"],proof]} if link else {}
            data=self.rpc(fetch="media",key=path,revision=revision,**actor)
            def valid():
                with self.lock:
                    self.expire()
                    return (self.enabled and self.revision==revision and
                            (link is None or self.authorized_link(link)) and
                            self.devices.get(key,{}).get("state")=="ready")
            return "image/jpeg",base64.b64decode(data["image"],validate=True),valid

    def post(self, path, args, token, *, link=None, proof=""):
        if link is None:
            return super().post(path, args, token)
        with self.lock:
            self.expire()
            key = self.session_key(token, link)
            d = self.devices.get(key)
            if d and d.get("proof") and not secrets.compare_digest(d["proof"], digest(proof)):
                key, token = digest(""), ""
                d = None
            if path == "/api/status" and not args:
                return self.status(link, key, proof)
            if path == "/api/pair" and args.keys() == {"name"}:
                if proof:
                    old = self.rpc(grant=link["grant"], action="resume", proof=proof, args={})
                    require(old["state"] == "unknown", 409, "existing")
                result, request = self.pair(key, args["name"], link)
                return result, Cookies(request, "" if proof else None)
            if path == "/api/logout" and not args:
                item = self.rpc(grant=link["grant"], action="forget", proof=proof, args={})
                self.invalidate(item["id"])
                self.devices.pop(key, None)
                return {"ok":True}, Cookies("", "")
            if path in {"/api/register-start", "/api/register-finish", "/api/unlock-start",
                        "/api/unlock-finish", "/api/lock"}:
                op = path[5:]
                if not op.startswith("unlock-"):
                    self.require_access(key)
                result = self.rpc(grant=link["grant"], action=op, proof=proof, args=args)
                if op == "unlock-finish":
                    self.invalidate(result["id"])
                    new_proof = result["browser"]
                    _, token = self.start_session(link, dict(result, passkey=True), new_proof)
                    return {"ok":True}, Cookies(token, new_proof)
                if op == "lock":
                    self.invalidate(result["id"])
                    return {"ok":True}, Cookies("", None)
                if op == "register-finish":
                    d["passkey"] = True
                return result, None
            with_ink = path == "/api/book" and "inkEpoch" in args
            offline_book = path == "/api/book" and "knownBlocks" in args
            if path == "/api/offline" or offline_book:
                self.require_access(key)
                require(self.directory and self.authorized_link(link) and d and d.get("proof")==digest(proof)
                        and args.get("continuity")==self.continuity(link,d),403,"changed")
            if path == "/api/offline":
                require(args.keys()=={"sources","continuity"})
                result=self.rpc(fetch="offline",key=args["sources"],revision=self.revision,
                                actor=[link["grant"],d["id"],proof])
                return dict(result,revision=self.revision),None
            if offline_book:
                args=dict(args)
                known=args.pop("knownBlocks")
                require(type(known) is list and len(known)<=8 and
                        all(type(i) is str and len(i)==64 for i in known))
            if path=="/api/ink" or with_ink:
                self.require_access(key)
                require(self.directory and self.authorized_link(link) and d and d.get("proof")==digest(proof)
                        and args.get("continuity")==self.continuity(link,d),403,"ink-denied")
            if path=="/api/ink":
                require("revision" not in args and args.get("op")!="shelf")
                request={k:v for k,v in args.items() if k!="continuity"}
                return self.rpc(grant=link["grant"],action="ink",proof=proof,
                                args=dict(request,revision=self.revision)),None
            if path=="/api/progress" and "movement" in args:
                self.require_access(key)
                require(self.directory and args.keys()=={"id","version","position","rev","movement","continuity"}
                        and args["continuity"]==self.continuity(link,d),403,"changed")
                book=self.resolve(args)
                position=args["position"]
                require(type(position) is int and 0<=position<book["count"])
                point=dict(id=book["id"],version=book["version"],position=position,rev=self.counter+1)
                result=self.rpc(point=point,seen=args["rev"],movement=args["movement"],
                                revision=self.revision,actor=[link["grant"],d["id"],proof])
                self.counter,self.progress=result["counter"],result["progress"]
                d["active"]=self.clock()
                return dict(revision=self.revision,progress=self.progress,readingRev=self.counter,
                            accepted=result["accepted"]),None
            ink_epoch = None
            entry = None
            if with_ink:
                ink_epoch = args["inkEpoch"]
                require(type(ink_epoch) is str and len(ink_epoch)==32)
                if "inkEntry" in args:
                    entry=args["inkEntry"]
                    require(entry in ("star","resume"))
                args = {k:v for k,v in args.items() if k not in ("inkEpoch","inkEntry")}
            if path in ("/api/book","/api/progress") and "continuity" in args:
                self.require_access(key)
                require(args["continuity"]==self.continuity(link,d),403,"changed")
                args={k:v for k,v in args.items() if k!="continuity"}
            # No proof survives this request. The reader lock covers both the
            # RPC and the cleanup, including exception paths.
            self.require_access(key)
            self.actor=[link["grant"],d["id"],proof]
            self.known_blocks=known if offline_book else None
            try:
                # Resolve both the requested and the selected edition in this
                # publication. Only the controller can choose a different ID.
                underlines=None
                requested=None
                if ink_epoch:
                    require(args.keys()=={"id","version"},404,"missing")
                    requested=self.resolve(args)
                if requested and requested["kind"] in ("md","html"):
                    try:
                        lookup=dict(op="list",**args,epoch=ink_epoch,revision=self.revision)
                        if entry:
                            lookup.update(op="shelf",entry=entry)
                        underlines=self.rpc(grant=link["grant"],action="ink",proof=proof,args=lookup)
                        selected=underlines.pop("selected",None)
                        if selected:
                            require(entry and selected in requested.get("editions",[]),404,"missing")
                            args=selected
                    except Refusal as exc:
                        # A reader can lose comment permission while opening a
                        # book. Keep the independently authorized text readable.
                        if exc.payload["error"] not in ("ink-denied","ink-storage"):
                            raise
                result,cookie=super().post(path,args,token,link=link)
                if underlines is not None:
                    result["underlines"]=underlines
                if self.directory:
                    result["readingRev"]=self.counter
                return result,cookie
            finally:
                self.actor=None
                self.known_blocks=None
