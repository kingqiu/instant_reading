"""4C resident shelf. The local controller alone owns read-only source grants."""
import socket
import secrets
import threading
import time

from mobile_store import Broker, Cabinet
from mobile_ink import InkShelf
from folders import Folders
from star_publication import Combined
from star_desk import MiniDesk
from star_shelf import StarShelf
from star_wire import Ingress
from vault_source import SourceIssue
from private_link import NotReady, PrivateLink
from rehearsal import Rehearsal
from transport import Refusal, require


class Resident(Rehearsal):
    permanent = True
    retry_seconds = 10

    def __init__(self, root, registry=None):
        super().__init__()
        self.store = Cabinet(root)
        self.folders = Folders(self, registry)
        self.stars = StarShelf(self)
        self.store.ink = InkShelf(self.store,lambda:(self.stars.table or {}).get('peer'))
        self.desk = MiniDesk(self)
        self.ingress = None
        self.work = self.store.root / "run"
        self.broker = Broker(self.store)
        self.parent, self.peer = socket.socketpair()
        self.store_fd = self.peer.fileno()
        self.writer = threading.Thread(target=self.broker.serve, args=(self.parent,), daemon=True)
        self.writer.start()
        self.resume_at = 0
        self.generation = 0
        self.restoring = None

    def restore(self):
        self.peer.close()
        self.store_fd = -1
        self.ingress=Ingress(self.stars.link,self.phone.target)
        self.phone.target=self.ingress.server_address[1]
        current = self.store.data
        self.enabled = current["enabled"]
        if not self.enabled:
            super().command("access", enabled=False)
        # Rebuild only the same verified source and options. Never approve a new
        # version or new selection as a side effect of upgrading or restarting.
        self.folders.restore()
        self.stars.restore()
        self.restoring = current["shelf"]
        try:
            if self.restoring:
                chosen = [dict(id=k, options=v["options"]) for k,v in self.restoring.items()]
                preview = self.stage(chosen)
                self.publish(preview["ticket"])
        finally:
            self.restoring = None
        self.command("initial", counter=self.store.data["counter"],
                     progress=None if self.folders.active or self.stars.active else self.store.data["progress"])

    def display(self,directory,stars,**updates):
        """Compose independent grants. Retire old capabilities before notifying
        the reader. Do not hold the broker's lock across a reader command.
        """
        view=Combined(stars,directory,self.store) if stars else directory
        with self.store.lock:
            data=self.store.data
            point=data['progress']
            lookup=view.lookup if view else {}
            saved=point
            if point and lookup.get(point['id'],{}).get('version')!=point['version']:
                # Each source restores on its own worker. Do not let the
                # faster one erase the other's resume position. An unverified
                # position never goes to the reader, even during that window.
                is_star=point['id'] in data.get('starPoints',{})
                pending=(updates.get('starTable',data.get('starTable')) and self.stars.suspended
                         if is_star else updates.get('publication',data.get('publication')) and not directory)
                if not pending:
                    saved=None
                point=None
            updates.update(shelf={},progress=saved)
            if not updates.get('starTable',data.get('starTable')):
                updates['starPoints']={}
            elif stars and not self.stars.suspended:
                updates['starPoints']={i:p for i,p in data.get('starPoints',{}).items()
                                       if stars.lookup.get(i,{}).get('version')==p['version']}
            if any(data.get(k)!=v for k,v in updates.items()):
                self.store.commit(**updates)
            self.store.published=view
        self.selection,self.grants,self.preview=[],{},None
        self.command('replace',directory=bool(view),stars=bool(stars),
                     revision=view.revision if view else secrets.token_hex(12),
                     books=view.books if view else [],aliases=getattr(view,'aliases',[]),
                     media={},progress=point)

    def maintenance(self):
        self.folders.tick()
        self.stars.tick()

    def issue_code(self):
        with self.lock:
            self.folders.reset_admin()
            self.stars.catalog=None
            return super().issue_code()

    def replace(self, selection, grants):
        if self.restoring:
            safe = {}
            for uid, saved in self.restoring.items():
                g = grants.get(uid)
                if g and g["source"] == saved["source"] and g["book"]["count"] == saved["count"]:
                    g["book"]["version"] = saved["version"]
                    safe[uid] = g
            grants = safe
            selection = [s for s in selection if s["id"] in safe]
        self.store.shelf(selection, grants)
        super().replace(selection, grants)

    def close(self):
        self.stop.set()
        self.desk.close()
        self.stars.finish()
        self.folders.finish()
        try:
            super().close()
        finally:
            if self.ingress:
                self.ingress.finish()
            self.peer.close()
            try:
                self.parent.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.writer.join(timeout=2)
            self.store.close()

    def monitor(self):
        try:
            super().monitor()
        finally:
            self.stop.set()

    def healthy(self):
        return (not self.stop.is_set() and not self.store.failed.is_set() and self.writer.is_alive()
                and self.reader.poll() is None and self.runner.is_alive() and self.guard.is_alive()
                and self.ingress.runner.is_alive())

    def open_phone(self, args):
        require(not self.store.data["binding"], 409, "occupied")
        return super().open_phone(args)

    def activate_phone(self, current):
        self.broker.attach(current)
        try:
            self.command("phone_open", link=current["link"], passkeys=self.broker.keys.supported)
        except BaseException:
            self.broker.detach()
            raise

    def close_phone(self, reason=""):
        # Explicit stop erases all trust. A transient link outage only ends sessions.
        if not reason:
            self.stars.link.clear()
        self.generation += 1
        try:
            self.broker.detach(forget=not reason)
        finally:
            super().close_phone(reason)

    def reconnect(self):
        with self.lock:
            pin = self.store.data["binding"]
            if (not pin or not self.enabled or self.stop.is_set() or self.phone.active
                    or time.monotonic() < self.resume_at):
                return
            self.resume_at = time.monotonic() + self.retry_seconds
            candidate = PrivateLink(self.phone.target)
            generation = self.generation
        # Identity, CLI and TLS checks may be slow. Revocation remains available.
        try:
            candidate.restore(pin)
            with self.lock:
                if (generation != self.generation or self.store.data["binding"] != pin or
                        self.phone.active or not self.enabled or self.stop.is_set()):
                    candidate.close()
                    return
                self.phone = candidate
                self.prepare_phone()
        except (NotReady, OSError, Refusal, ValueError, TypeError, AttributeError) as exc:
            candidate.close()
            with self.lock:
                if generation == self.generation and not self.phone.active:
                    self.phone.reason = str(exc) if isinstance(exc, NotReady) else "unavailable"

    def command(self, op, **fields):
        if op == "state":
            result = super().command(op, **fields)
            result["revision"]=self.revision
            saved = self.broker.profiles()
            ids = {r["id"] for r in saved}
            result["devices"] = saved + [d for d in result["devices"] if d["id"] not in ids]
            return result
        if op == "approve":
            pending = super().command("state")["pending"]
            item = next((d for d in pending if d["id"] == fields["id"] and d["phone"]), None)
            if item:
                require(item["code"] == fields["code"], 409, "stale")
                self.broker.reserve(item)
                try:
                    return super().command(op, **fields)
                except Exception:
                    self.broker.revoke(item["id"])
                    raise
        if op == "revoke":
            require(isinstance(fields["id"], str))
            if self.broker.revoke(fields["id"]):
                return super().command("invalidate", id=fields["id"])
        if op == "access":
            self.generation += 1
            if not fields["enabled"]:
                self.broker.detach(forget=True, enabled=False)
            else:
                self.store.commit(enabled=True)
        return super().command(op, **fields)

    def media(self, path, token):
        if path.startswith("/api/admin/folder-media/"):
            try:
                return self.folders.media(path,token)
            except (OSError, ValueError):
                raise Refusal(404,"missing") from None
        return super().media(path, token)

    def post(self, path, args, token):
        if path.startswith("/api/admin/stars-"):
            try:
                return self.stars.post(path.removeprefix('/api/admin/stars-'),args,token),None
            except SourceIssue as exc:
                raise Refusal(409,exc.reason) from None
            except (OSError,ValueError):
                raise Refusal(409,'unavailable') from None
        if path.startswith("/api/admin/folders-"):
            try:
                return self.folders.post(path.removeprefix("/api/admin/folders-"),args,token),None
            except SourceIssue as exc:
                raise Refusal(409,exc.reason) from None
            except (OSError, ValueError):
                raise Refusal(409,"unavailable") from None
        with self.lock:
            require(not self.store.failed.is_set(), 503, "storage")
            if path=="/api/admin/ink":
                require(self.authorized(token),401,"unauthorized")
                with self.store.lock:
                    return self.store.ink.configure(args),None
            if path in ("/api/admin/preview","/api/admin/publish","/api/admin/withdraw"):
                require(self.authorized(token),401,"unauthorized")
                require(not self.folders.active and not self.folders.job and not self.stars.active,409,"stale")
            if (path == "/api/admin/phone-list" and not args and self.store.data["binding"]
                    and not self.phone.active and self.authorized(token)):
                return {"phase":"resuming", "reason":self.phone.reason}, None
            answer, cookie = super().post(path, args, token)
            if path=="/api/admin/access" and not self.enabled:
                self.stars.link.clear()
            if path == "/api/admin/state":
                if self.store.data["binding"] and not self.phone.active:
                    answer["phone"] = dict(phase="resuming", reason=self.phone.reason)
                answer["persistent"] = True
                answer["folders"] = self.folders.state()
                answer["stars"] = self.stars.state()
                with self.store.lock:
                    answer["ink"] = self.store.ink.options()
            return answer, cookie
