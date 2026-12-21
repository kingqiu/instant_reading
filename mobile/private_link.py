"""Opt-in Tailscale ingress for the mobile shelf. Never touch the desktop reader."""
import base64
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import select
import signal
import socket
import ssl
import stat
import subprocess
import sys
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

PORT = 17849
APP_URL = "https://apps.apple.com/app/tailscale/id1470499037"
CLI = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
if not os.access(CLI, os.X_OK):
    CLI = next((p for p in ("/opt/homebrew/bin/tailscale", "/usr/local/bin/tailscale")
                if os.access(p, os.X_OK)), "/usr/local/bin/tailscale")
DNS = re.compile(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.){2,}ts\.net")
PRIVATE = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))
CHECK_INTERVAL = 5


class NotReady(Exception):
    pass


def read_json(*arguments):
    try:
        output = subprocess.run([CLI, *arguments], env=dict(os.environ, TAILSCALE_BE_CLI="1"),
                                check=True, stdin=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, stdout=subprocess.PIPE, timeout=2.5)
        reply = json.loads(output.stdout)
        if isinstance(reply, dict):
            return reply
    except (ValueError, OSError, subprocess.SubprocessError):
        pass
    raise NotReady("unavailable")


def addresses(device):
    found = []
    for text in device.get("TailscaleIPs") or []:
        try:
            addr = ipaddress.ip_address(text)
        except ValueError:
            continue
        if any(addr in net for net in PRIVATE):
            found.append(str(addr))
    return tuple(sorted(set(found)))


@dataclass(frozen=True)
class Device:
    uid: str
    name: str = field(compare=False)  # A rename does not change the peer's identity.
    ips: tuple
    owner: int
    node: str
    online: bool = field(default=True, compare=False)
    platform: str = field(default="", compare=False)


@dataclass(frozen=True)
class Network:
    domain: str
    controller: str
    local: tuple
    devices: tuple

    def choose(self, uid):
        matches = [d for d in self.devices if d.uid == uid]
        if len(matches) != 1:
            raise NotReady("changed")
        return matches[0]

    def display_name(self, device):
        # Tailscale assigns unique machine names. If a peer lacks one, two OS
        # hostnames may coincide. Show just enough address to tell them apart.
        peers = [d for d in self.devices if d.name.casefold() == device.name.casefold()]
        if len(peers) < 2:
            return device.name
        def ending(d):
            v4 = next((ip for ip in d.ips if "." in ip), None)
            return ".".join(v4.split(".")[-2:]) if v4 else d.ips[0].split(":")[-1]
        suffix = ending(device)
        if sum(ending(d) == suffix for d in peers) > 1:
            suffix += " · " + device.uid[:6]
        return f"{device.name} · …{suffix}"

    def binding(self, device):
        # Persist no IP, account number, device name or DNS name. A radio handover
        # may change the IP set. Neither a reused address nor a renamed peer is an ID.
        data = ["qy4c", self.controller, self.domain, PORT, device.owner, device.node]
        return hashlib.sha256(json.dumps(data).encode()).hexdigest()


def device_name(peer, domain):
    """Prefer the name registered in this tailnet, without disclosing its suffix."""
    def usable(label):
        return (label and not re.fullmatch(
            r"(?:localhost(?:-\d+)?(?:\.local(?:domain)?)?|ip6-localhost|127(?:\.\d+){3}|\[?::1\]?)",
            label, re.IGNORECASE))

    dns = peer.get("DNSName")
    if isinstance(dns, str):
        label, _, suffix = dns.rstrip(".").partition(".")
        if (suffix.lower() == domain.partition(".")[2]
                and re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
                and usable(label)):
            return label
    host = peer.get("HostName")
    if isinstance(host, str):
        host = "".join(c for c in host if c.isprintable()).strip().rstrip(".")
        if usable(host) and not host.lower().endswith(".ts.net"):
            return host[:64]
    if peer["OS"].lower() in ("macos","darwin"):
        return "Mac 电脑"
    if peer["OS"].lower() == "android":
        return "Android 设备"
    return "iPadOS 设备" if peer["OS"].lower() == "ipados" else "iOS 设备"


def inspect_status(status, *, paired_node=None, paired_binding=None, include_offline=False):
    me = status.get("Self") or {}
    owner = me.get("UserID")
    if not (status.get("BackendState") == "Running" and me.get("Online") and
            me.get("ID") and owner and not me.get("Expired") and not me.get("Tags")
            and me.get("MachineAuthorized") is not False and addresses(me)):
        raise NotReady("offline")
    domain = me.get("DNSName", "").rstrip(".").lower()
    if not (DNS.fullmatch(domain) and domain in (status.get("CertDomains") or [])
            and (status.get("CurrentTailnet") or {}).get("MagicDNSEnabled")):
        raise NotReady("https")
    eligible = []
    local = Network(domain, me["ID"], addresses(me), ())
    peers = tuple((status.get("Peer") or {}).values())
    # Never admit an ambiguous source, even if the other node isn't a phone.
    from collections import Counter
    counts = Counter(ip for peer in (me, *peers) for ip in addresses(peer))
    for dev in peers:
        if (dev.get("UserID") != owner or not dev.get("ID") or dev.get("ID") == me["ID"]
                or dev.get("OS", "").lower() not in {"ios", "ipados", "android"}
                or any(counts[ip] != 1 for ip in addresses(dev))
                or dev.get("Tags") or dev.get("ShareeNode") or dev.get("Expired")
                or dev.get("MachineAuthorized") is False or not addresses(dev)):
            continue
        # Include both nodes and current addresses so a stale UI cannot open a replacement.
        identification = [me["ID"], dev["ID"], owner, domain, addresses(dev)]
        uid = hashlib.sha256(json.dumps(identification).encode()).hexdigest()[:24]
        device = Device(uid, device_name(dev, domain), addresses(dev), owner, dev["ID"],
                        dev.get("Online") is True, dev["OS"].lower())
        if (include_offline or device.online or device.node == paired_node
                or (paired_binding and local.binding(device) == paired_binding)):
            eligible.append(device)
    return Network(domain, local.controller, local.local, tuple(eligible))


def verify_device(device):
    # Verify the stable owner and device behind the address independently of display names.
    for ip in device.ips:
        entry = read_json("whois", "--json", ip)
        node = entry.get("Node") or {}
        profile = entry.get("UserProfile") or {}
        if (profile.get("ID") != device.owner or node.get("User") != device.owner or
                node.get("StableID") != device.node or node.get("Tags") or
                node.get("Expired") or node.get("MachineAuthorized") is False or
                ip not in {x.split("/")[0] for x in node.get("Addresses", [])}):
            raise NotReady("changed")


def check_https(address, domain, port=PORT, *, cafile=None):
    # No system proxy or DNS resolution. Talk to the local private IP with the
    # approved name as SNI. Send no HTTP request and never bypass TLS verification.
    with socket.create_connection((address, port),timeout=4) as connection:
        connection.settimeout(65)  # First issuance can complete during this handshake.
        with ssl.create_default_context(cafile=cafile).wrap_socket(connection,server_hostname=domain):
            return True


def idle(config):
    # Strict emptiness is still required for isolated network tests.
    return not any(config.get(k) for k in config if k != "ETag")


def _mapping(value):
    if not isinstance(value, dict):
        raise NotReady("unsafe")
    return value


def _port(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,5}", value) or not 0 < int(value) <= 65535:
        raise NotReady("unsafe")
    return int(value)


def _host_port(key):
    if not isinstance(key, str) or not re.fullmatch(r"(?:[\w.-]+|\[[0-9a-fA-F:]+\]):[0-9]+", key):
        raise NotReady("unsafe")
    return _port(key.rsplit(":", 1)[1])


def _check_destination(value, target):
    # Other front doors must not forward to our fixed port or our local relay.
    if not isinstance(value, str) or not value or value != value.strip():
        raise NotReady("unsafe")
    if value.startswith("unix:") and value[5:]:
        return
    if value.isdecimal():
        port = _port(value)
    else:
        try:
            url = urlsplit(value if "://" in value else "//" + value)
            if not url.hostname or url.scheme not in ("", "http", "https", "https+insecure", "tcp"):
                raise NotReady("unsafe")
            port = url.port
            if port is None and url.scheme not in ("http", "https", "https+insecure"):
                raise NotReady("unsafe")
        except ValueError:
            raise NotReady("unsafe") from None
    if port == PORT or (target is not None and port == target):
        raise NotReady("occupied")


def _check_other(scope, target, *, service=False):
    # Inspect each ServeConfig independently. Never submit a modified copy of
    # the user's config. Only the CLI's own foreground session can be closed.
    allowed = {"TCP", "Web", "Tun"} if service else {"TCP", "Web", "AllowFunnel", "Services"}
    if _mapping(scope).keys() - allowed or scope.get("Tun", False) is not False:
        raise NotReady("unsafe")
    for key, item in _mapping(scope.get("TCP", {})).items():
        if _port(key) == PORT:
            raise NotReady("occupied")
        if _mapping(item).keys() - {"HTTPS", "HTTP", "TCPForward", "TerminateTLS", "ProxyProtocol"}:
            raise NotReady("unsafe")
        if "TCPForward" in item:
            _check_destination(item["TCPForward"], target)
        elif item.get("HTTPS") is not True and item.get("HTTP") is not True:
            raise NotReady("unsafe")
    for key, web in _mapping(scope.get("Web", {})).items():
        if _host_port(key) == PORT:
            raise NotReady("occupied")
        if _mapping(web).keys() - {"Handlers"}:
            raise NotReady("unsafe")
        for handler in _mapping(web.get("Handlers", {})).values():
            if _mapping(handler).keys() - {"Path", "Proxy", "Text", "AcceptAppCaps", "Redirect"}:
                raise NotReady("unsafe")
            if "Proxy" in handler:
                _check_destination(handler["Proxy"], target)
    for key, enabled in _mapping(scope.get("AllowFunnel", {})).items():
        if type(enabled) is not bool:
            raise NotReady("unsafe")
        if _host_port(key) == PORT:
            raise NotReady("occupied")
    for entry in _mapping(scope.get("Services", {})).values():
        _check_other(entry, target, service=True)


def check_routes(config, target, domain=None):
    """Preflight with no domain. Otherwise identify exactly one private session."""
    _check_other({k:v for k,v in _mapping(config).items() if k not in ("Foreground", "ETag")}, target)
    session = None
    for key, scope in _mapping(config.get("Foreground", {})).items():
        if not isinstance(key, str) or not key:
            raise NotReady("unsafe")
        tcp = _mapping(_mapping(scope).get("TCP", {}))
        if domain is None or str(PORT) not in tcp:
            _check_other(scope, target)
            continue
        item = _mapping(tcp[str(PORT)])
        tls = item.get("TerminateTLS", "")
        if (session is not None or set(scope) != {"TCP"} or len(tcp) != 1
                or item.keys() - {"TCPForward", "TerminateTLS", "ProxyProtocol"}
                or type(item.get("ProxyProtocol")) is not int or item["ProxyProtocol"] != 1
                or item.get("TCPForward") != "127.0.0.1:" + str(target)
                or not isinstance(tls, str) or tls.rstrip(".").lower() != domain):
            raise NotReady("occupied")
        session = key
    return session


def is_ours(config, target, domain):
    try:
        return check_routes(config, target, domain) is not None
    except NotReady:
        return False


def foreground(target):
    # A pipe owned by the admin process is our lifetime switch. EOF also works
    # when Terminal or the Python controller disappears without normal cleanup.
    if (not 1024 <= target <= 65535 or target in (8810, 17839, PORT)
            or not stat.S_ISFIFO(os.fstat(0).st_mode)):
        return 1
    command = [CLI, "serve", "--bg=false", "--proxy-protocol=1",
               f"--tls-terminated-tcp={PORT}", f"tcp://127.0.0.1:{target}"]
    with subprocess.Popen(command, env=dict(os.environ, TAILSCALE_BE_CLI="1"),
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as proc:
        try:
            while proc.poll() is None:
                if select.select([sys.stdin], [], [], .4)[0] and not os.read(0, 1):
                    break
        finally:
            if proc.poll() is None:
                proc.send_signal(signal.SIGINT)
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
        return 0


def qr(url):
    # Local generation only. No online QR service receives the Tailscale hostname.
    try:
        import io
        import segno
        image = io.BytesIO()
        segno.make_qr(url, error="m").save(image, kind="png", scale=7, border=4)
        return "data:image/png;base64," + base64.b64encode(image.getvalue()).decode("ascii")
    except ImportError:
        pass
    executable = Path("/opt/homebrew/bin/python3")
    if not executable.is_file():
        executable = Path(sys.executable)
    try:
        result = subprocess.run([str(executable), "-IB", str(Path(__file__).with_name("qr_image.py"))],
                                input=url.encode("ascii"), stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=4, check=True)
        if result.stdout.startswith(b"\x89PNG\r\n\x1a\n"):
            return "data:image/png;base64," + base64.b64encode(result.stdout).decode("ascii")
    except (OSError, subprocess.SubprocessError):
        pass
    return ""  # Always offer a copyable HTTPS URL as well.


class PrivateLink:
    """Only called by the authenticated local manager, never by a reader request."""
    def __init__(self, target):
        self.target = target
        self.process = self.active = None
        self.next_check = 0
        self.reason = ""
        self.app_qr = None

    def candidates(self, pins):
        net = inspect_status(read_json("status","--json"), include_offline=True)
        if self.active:
            expected = self.active["network"]
            if (net.domain,net.controller,net.local)!=(expected.domain,expected.controller,expected.local):
                raise NotReady("changed")
        return dict(phase="add", domain=net.domain,
                    devices=[dict(id=d.uid, name=net.display_name(d), online=d.online,
                                  platform=d.platform, added=net.binding(d) in pins) for d in net.devices])

    def additional(self, uid, domain):
        net = inspect_status(read_json("status","--json"))
        if net.domain!=domain:
            raise NotReady("changed")
        device = net.choose(uid)
        verify_device(device)
        return net,device

    def inspect(self):
        if self.active:
            return self.state()
        try:
            net = inspect_status(read_json("status", "--json"))
        except NotReady as exc:
            return dict(phase=str(exc))
        if not net.devices:
            if self.app_qr is None:
                self.app_qr = qr(APP_URL)
            return dict(phase="waiting", qr=self.app_qr)
        devices = [dict(id=d.uid, name=net.display_name(d)) for d in net.devices]
        try:
            check_routes(read_json("serve", "status", "--json"), self.target)
        except NotReady as exc:
            return dict(phase=str(exc), devices=devices)
        return dict(phase="choose", domain=net.domain, devices=devices)

    def state(self):
        if self.active:
            name = self.active.get("display", self.active["device"].name)
            if not self.active.get("ready"):
                return {"phase":"preparing", "name":name}
            return {"phase": "on", "name": name,
                    "url": self.active["url"], "qr": self.active["qr"]}
        return {"phase": "off", "reason": self.reason}

    def spawn(self):
        return subprocess.Popen([sys.executable, "-IBS", os.path.abspath(__file__), str(self.target)],
                                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)

    def open(self, uid, domain):
        if self.active or self.process:
            raise NotReady("occupied")
        net = inspect_status(read_json("status", "--json"))
        if net.domain != domain:
            raise NotReady("changed")
        device = net.choose(uid)
        return self._open(net, device)

    def restore(self, binding):
        """Any one still verified phone may bootstrap the shared route."""
        if self.active or self.process:
            raise NotReady("occupied")
        pins = {binding} if isinstance(binding, str) else set(binding)
        net = inspect_status(read_json("status", "--json"), include_offline=True)
        for device in sorted(net.devices, key=lambda d: not d.online):
            if net.binding(device) in pins:
                try:
                    verify_device(device)
                except NotReady:
                    continue
                return self._open(net, device)
        raise NotReady("waiting")

    def verified(self, current, pins):
        """Check the one route, then renew each node independently.

        Run outside the controller lock. Never let a late check add a peer.
        A phone sleeping or being renamed does not alter its stable identity.
        """
        if self.process is None or self.process.poll() is not None:
            raise NotReady("lost")
        net = inspect_status(read_json("status", "--json"), include_offline=True)
        expected = current["network"]
        if ((net.domain, net.controller, net.local) !=
                (expected.domain, expected.controller, expected.local)):
            raise NotReady("changed")
        session = check_routes(read_json("serve", "status", "--json"), self.target, net.domain)
        if not session or session != current.get("session"):
            raise NotReady("lost")
        selected = {}
        for device in net.devices:
            pin = net.binding(device)
            if pin in pins:
                if pin in selected:
                    raise NotReady("changed")
                selected[pin] = device
        def checked(pair):
            pin, device = pair
            try:
                verify_device(device)
            except (NotReady, OSError, ValueError, TypeError, AttributeError):
                return None
            return pin, device
        if len(selected) > 1:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=4) as pool:
                devices = dict(pair for pair in pool.map(checked, selected.items()) if pair)
        else:
            devices = dict(pair for pair in map(checked, selected.items()) if pair)
        return net, devices

    def _open(self, net, device):
        if self.target in (8810, 17839, PORT) or not 1024 <= self.target <= 65535:
            raise NotReady("occupied")
        verify_device(device)
        before = read_json("serve", "status", "--json")
        check_routes(before, self.target)
        previous = set(before.get("Foreground", {}))
        url = f"https://{net.domain}:{PORT}"
        try:
            self.process = self.spawn()
            deadline = time.monotonic() + 6
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    break
                cfg = read_json("serve", "status", "--json")
                session = check_routes(cfg, self.target, net.domain)
                if session in previous:
                    raise NotReady("occupied")
                if session is not None:
                    grant = dict(grant=secrets.token_hex(16), sources=device.ips,
                                 destinations=net.local, host=f"{net.domain}:{PORT}")
                    self.active = dict(network=net, device=device, link=grant, url=url,
                                       session=session, display=net.display_name(device), ready=False)
                    self.next_check = time.monotonic() + CHECK_INTERVAL
                    return grant
                time.sleep(.2)
            raise NotReady("failed")
        except Exception:
            self.close()
            raise

    def tls_ready(self, current):
        net = current["network"]
        return check_https(net.local[0], net.domain)

    def valid(self, current):
        try:
            if self.process is None or self.process.poll() is not None:
                return False
            expected, device = current["network"], current["device"]
            # A short radio handover can mark a phone offline. Keep the lease
            # only while the *same* device still passes all ownership checks.
            now = inspect_status(read_json("status", "--json"), paired_node=device.node)
            latest = now.choose(device.uid)
            if ((now.domain, now.controller, now.local) != (expected.domain, expected.controller, expected.local)
                    or latest != device):
                return False
            verify_device(latest)
            session = check_routes(read_json("serve", "status", "--json"), self.target, now.domain)
            if session is None or session != current.get("session"):
                return False
            current["display"] = now.display_name(latest)
            current["device"] = latest
            return True
        except (NotReady, ValueError, TypeError, AttributeError):
            return False

    def close(self, reason=""):
        self.active = None
        self.reason = reason
        proc, self.process = self.process, None
        if proc:
            proc.stdin.close()
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                # Only our own foreground child group, never reset the daemon's configuration.
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()


if __name__ == "__main__":
    if len(sys.argv) != 2 or not sys.argv[1].isdigit():
        sys.exit(1)
    sys.exit(foreground(int(sys.argv[1])))
