"""One private Serve route, one independently verified grant per approved phone."""
import secrets
import time

from mobile_store import MAX_PHONES
from private_link import NotReady, PrivateLink
from transport import Refusal, require


class PhoneAccess:
    """Controller methods. Only local authenticated management can change pins."""

    def open_phone(self, args):
        require(not self.store.data["bindings"], 409, "occupied")
        return super().open_phone(args)

    def verify_active(self, current):
        # Periodic checks run outside the UI lock. Never renew another phone
        # on the strength of one good WHOIS response.
        pins = current.get("pins", ())
        if len(pins) <= 1:
            if not self.phone.valid(current):
                return None
            device, net = current["device"], current["network"]
            return net, {net.binding(device):device}
        try:
            net, devices = self.phone.verified(current, pins)
            return (net,devices) if devices else None
        except (NotReady,OSError,TypeError,ValueError,AttributeError):
            return None

    def _configure(self, current, pins, checked, action):
        net, devices = checked
        old = current.get("channels", {})
        previous = current["link"]
        if not old:
            old = {current["network"].binding(current["device"]):previous}
        links = {}
        for pin in pins:
            if pin in devices:
                grant = old[pin]["grant"] if pin in old else secrets.token_hex(16)
                links[pin] = dict(grant=grant, host=previous["host"], sources=devices[pin].ips,
                                  destinations=previous["destinations"])
        require(links,409,"changed")
        # The broker holds the durable ownership check. Do not hold its mutex
        # during IPC: the reader can concurrently be waiting for the broker.
        self.broker.route(links,pins)
        try:
            if action == "phone_open":
                self.command(action,link=next(iter(links.values())),links=list(links.values()),
                             passkeys=self.broker.keys.supported)
            else:
                self.command(action,grant=previous["grant"],links=list(links.values()))
        except BaseException:
            self.broker.detach()
            raise
        first = next(iter(links))
        current.update(network=net,device=devices[first],link=links[first],
                       display=net.display_name(devices[first]),pins=tuple(pins),
                       channels=links,verified=devices,
                       sources=frozenset(ip for d in devices.values() for ip in d.ips))

    def activate_phone(self, current, verified):
        pins = current.get("pins") or list(verified[1])
        self._configure(current,pins,verified,"phone_open")

    def renew_phone(self, current, verified):
        self._configure(current,current["pins"],verified,"phone_refresh")

    def close_phone(self, reason=""):
        if not reason:
            self.stars.link.clear()
        self.generation += 1
        try:
            self.broker.detach(forget=not reason)
        finally:
            super().close_phone(reason)

    def reconnect(self):
        with self.lock:
            pins = self.store.data["bindings"]
            if (not pins or not self.enabled or self.stop.is_set() or self.phone.active
                    or time.monotonic() < self.resume_at):
                return
            self.resume_at = time.monotonic() + self.retry_seconds
            candidate = PrivateLink(self.phone.target)
            generation = self.generation
        try:
            candidate.restore(pins[0] if len(pins)==1 else pins)
            with self.lock:
                if (generation!=self.generation or self.store.data["bindings"]!=pins or
                        self.phone.active or not self.enabled or self.stop.is_set()):
                    candidate.close()
                    return
                self.phone = candidate
                candidate.active["pins"] = tuple(pins)
                self.prepare_phone()
        except (NotReady, OSError, Refusal, ValueError, TypeError, AttributeError) as exc:
            candidate.close()
            with self.lock:
                if generation == self.generation and not self.phone.active:
                    self.phone.reason = str(exc) if isinstance(exc, NotReady) else "unavailable"

    def _set_phones(self, current, pins, net, devices):
        # A stale renewal in flight must not reinstate a removed phone. A
        # local UI action alone never extends the short network lease.
        current["generation"] = current.get("generation",0) + 1
        try:
            self._configure(current,pins,(net,devices),"phone_set")
        except Refusal:
            self.close_phone("lost")
            raise

    def phone_action(self, action, args, token):
        with self.lock:
            require(self.authorized(token),401,"unauthorized")
            require(self.enabled and not self.stop.is_set(),409,"paused")
            current = self.phone.active
            pins = self.store.data["bindings"]
            generation = self.generation
            if action=="phone-remove":
                require(args.keys()=={"id"})
                matches = [p for p in pins if p[:24]==args["id"]]
                require(len(matches)==1,409,"changed")
                pin = matches[0]
                keep = [p for p in pins if p!=pin]
                self.generation += 1
                if not keep:
                    self.close_phone()
                else:
                    devices = dict((current or {}).get("verified",{}))
                    devices.pop(pin,None)
                    if devices:
                        self._set_phones(current,keep,current["network"],devices)
                    else:
                        self.broker.route({},keep)
                        self.close_phone("lost")
                        self.resume_at = 0
                return {"ok":True}
            require(action in ("phone-candidates","phone-add"))
            require(not current or current.get("ready"),409,"starting")
            phone = self.phone
        try:
            if action=="phone-candidates":
                require(not args)
                listing = phone.candidates(pins)
                with self.lock:
                    require(self.authorized(token) and pins==self.store.data["bindings"]
                            and self.enabled and phone is self.phone,409,"changed")
                return listing
            require(args.keys()=={"device","domain","consent"} and args["consent"] is True
                    and isinstance(args["device"],str) and isinstance(args["domain"],str))
            net,device = phone.additional(args["device"],args["domain"])
            pin = net.binding(device)
            with self.lock:
                require(self.authorized(token) and self.enabled and phone is self.phone
                        and current is phone.active and generation==self.generation
                        and pins==self.store.data["bindings"] and pin not in pins,409,"changed")
                require(len(pins)<MAX_PHONES,409,"limit")
                updated = [*pins,pin]
                if not current:
                    # The original phone might have left the network. Never
                    # overwrite its saved grant just to bring up another one.
                    phone.open(device.uid,net.domain)
                    phone.active["pins"] = tuple(updated)
                    self.generation += 1
                    return self.prepare_phone()
                expected = current["network"]
                require((net.domain,net.controller,net.local)==
                        (expected.domain,expected.controller,expected.local)
                        and not set(device.ips).intersection(current["sources"]),409,"changed")
                self._set_phones(current,updated,net,{**current["verified"],pin:device})
                return self.phone.state()
        except NotReady as exc:
            raise Refusal(409,str(exc)) from None
        except OSError:
            raise Refusal(503,"unavailable") from None

    def phone_groups(self):
        current = self.phone.active or {}
        devices = current.get("verified",{})
        result = []
        for pin in self.store.data["bindings"]:
            d = devices.get(pin)
            result.append(dict(id=pin[:24],online=bool(d and d.online),
                               name=current["network"].display_name(d) if d else "已授权手机",
                               platform=d.platform if d else "", verified=bool(d)))
        return result
