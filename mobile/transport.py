"""Small loopback-only HTTP and framed JSON transports for the 4B rehearsal."""
import base64
import hashlib
import http.server
import ipaddress
import json
import re
import secrets
import struct
import threading
from dataclasses import dataclass
from pathlib import Path

BASE = Path(__file__).resolve().parent
PROJECT = BASE.parents[3] if BASE.parents[2].name == "outputs" else BASE.parent
WORK = PROJECT / "work" / "mobile-4b"
LOOPBACK = "127.0.0.1"
MAX_MESSAGE = 16 * 1024 * 1024
REMEMBER_DAYS = 180
SESSION = "__Host-qy4c-session"
REMEMBER = "__Host-qy4c-browser"


@dataclass(frozen=True)
class Cookies:
    session: str = None
    browser: str = None


class Refusal(Exception):
    def __init__(self, status, error, **details):
        super().__init__(error)
        self.status = status
        self.payload = {"error": error, **details}


def require(condition, status=400, error="invalid"):
    if not condition:
        raise Refusal(status, error)


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def send_packet(sock, obj):
    data = encode(obj)
    if len(data) > MAX_MESSAGE:
        raise ValueError("oversized snapshot")
    sock.sendall(struct.pack("!I", len(data)) + data)


def receive_packet(sock, maximum=MAX_MESSAGE):
    def exact(n):
        buf = bytearray()
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise EOFError()
            buf.extend(chunk)
        return buf
    size, = struct.unpack("!I", exact(4))
    if not 0 < size <= maximum:
        raise ValueError("invalid message length")
    return json.loads(exact(size))


def reader_headers(worker=False, frame=False):
    # The synthesized shell response must be as restrictive as its HTTPS original.
    return {
        "Cache-Control": "private, no-store, max-age=0",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
        "X-Frame-Options": "SAMEORIGIN" if frame else "DENY",
        "Content-Security-Policy":
            "default-src 'none'; base-uri 'none'; form-action 'none'; "
            "script-src 'self'; style-src 'self'; connect-src 'self'; worker-src " +
            ("'self'" if worker else "'none'") +
            "; img-src 'self' data:; frame-src 'self'; object-src 'self'; frame-ancestors " +
            ("'self'" if frame else "'none'")
    }


def assets(role, permanent=False):
    web = BASE / "web"
    html = (web / (role + ".html")).read_text(encoding="utf-8")
    if permanent:
        html = html.replace('<html lang="zh-Hans">', '<html lang="zh-Hans" data-edition="4C">')
        html = html.replace('4B 试运行 · 虚拟资料', '4C 常驻版 R9.5B').replace('4B 试运行', '4C 常驻版 R9.5B')
        html = html.replace('打开轻阅4B.command', '打开轻阅4C.command')
        html = html.replace('只发布选中的虚拟资料，未连接正式笔记库。','连接电脑后，点星的资料会自动加入手机。也可以单独开放目录。')
        html = html.replace('过期后可在终端输入 r 并回车获取新码', '过期后可重新双击获取新码')
        if role=="admin":
            html=html.replace('<!-- DIRECTORY_MANAGER -->',(web/'stars.html').read_text(encoding='utf-8')+
                              (web/'folders.html').read_text(encoding='utf-8'))
            html=html.replace('</head>','<link rel="stylesheet" href="/folders.css">\n'
                              '  <link rel="stylesheet" href="/stars.css"><script src="/stars.js" defer></script>\n'
                              '  <script src="/folders.js" defer></script>\n</head>')
        else:
            html=html.replace('<script defer src="/reader.js">','<script defer src="/ink.js"></script><script defer src="/offline.js"></script><script defer src="/reader.js">')
            html=html.replace('仅供本机试读 · 虚拟资料','仅限已授权的设备和浏览器')
    files = {
        "/": ("text/html; charset=utf-8", html.encode()),
        f"/{role}.js": ("text/javascript; charset=utf-8", (web / (role + ".js")).read_bytes()),
        f"/{role}.css": ("text/css; charset=utf-8", (web / (role + ".css")).read_bytes()),
        "/lake.svg": ("image/svg+xml", (BASE.parent / "web/lake.svg").read_bytes()),
    }
    if permanent and role=="reader":
        javascript = "text/javascript; charset=utf-8"
        for name in ("ink.js", "offline.js"):
            files["/" + name] = (javascript, (web / name).read_bytes())
        # The worker is specific to this complete build, not just the release
        # name. Never serve a partially updated shell after an interrupted install.
        manifest = {k:dict(sha=hashlib.sha256(v[1]).hexdigest(),mime=v[0],
                           data=base64.b64encode(v[1]).decode('ascii')) for k,v in files.items()}
        worker = (web / "reader-sw.js").read_bytes()
        files["/reader-sw.js"]=(javascript,worker.replace(b"/*QY_ASSETS*/{}",encode(manifest))
                                  .replace(b"/*QY_HEADERS*/{}",encode(reader_headers(True))))
    if permanent and role=="admin":
        files["/stars.js"]=("text/javascript; charset=utf-8",(web/"stars.js").read_bytes())
        files["/stars.css"]=("text/css; charset=utf-8",(web/"stars.css").read_bytes())
        files["/folders.js"]=("text/javascript; charset=utf-8",(web/"folders.js").read_bytes())
        files["/folders.css"]=("text/css; charset=utf-8",(web/"folders.css").read_bytes())
    return files


def parse_body(data):
    def unique(fields):
        item = dict(fields)
        if len(fields) != len(item):
            raise ValueError("duplicate")
        return item
    try:
        obj = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
        if type(obj) is not dict:
            raise ValueError("object required")
        encode(obj)  # reject non-finite numbers and unpaired surrogates
        return obj
    except (ValueError, RecursionError):
        raise Refusal(400, "invalid") from None


def media_slice(range_header, size):
    if range_header is None:
        return 0, size
    m = re.fullmatch(r"bytes=(\d{0,15})-(\d{0,15})", range_header)
    require(m and any(m.groups()), 416, "range")
    start, end = m.groups()
    if not start:
        require(int(end) > 0, 416, "range")
        return max(0, size - int(end)), size
    first = int(start)
    last = min(size, int(end) + 1) if end else size
    require(first < last, 416, "range")
    return first, last


class Request(http.server.BaseHTTPRequestHandler):
    # Never log request lines, headers, user input, or exception objects.
    def log_message(self, *args):
        pass

    def handle(self):
        self.link = None
        if self.server.private:
            # Only the separate loopback target of the TLS forwarder speaks PROXY v1.
            # Fail before parsing HTTP or serving the UI to any unapproved address.
            line = self.rfile.readline(109)
            if len(line) > 108 or not line.endswith(b"\r\n"):
                return
            try:
                marker, proto, src, dst, sport, dport = line[:-2].decode("ascii").split(" ")
                source, dest = ipaddress.ip_address(src), ipaddress.ip_address(dst)
                if (marker != "PROXY" or proto != f"TCP{source.version}" or
                        dest.version != source.version or not 0 < int(sport) <= 65535 or
                        int(dport) != self.server.server_port):
                    return
                self.link = self.server.app.match_phone(str(source), str(dest))
            except ValueError:
                return
            if not self.link:
                if source == dest and self.server.app.take_probe(str(source)):
                    # Serve connects and writes PROXY before finishing TLS. An
                    # immediate EOF here would abort the Mac's certificate check.
                    # Wait for its disconnect or discard the first byte. Never
                    # parse HTTP, reply, or promote this socket to a phone.
                    self.connection.settimeout(70)
                    self.rfile.read(1)
                return
        super().handle()

    def send_error(self, code, *args):
        self.answer(code, "application/json", b'{"error":"refused"}')

    def answer(self, status, mime, data, valid=None):
        self.close_connection = True
        start, end = 0, len(data)
        partial = valid and self.headers.get("Range")
        if partial:
            start, end = media_slice(partial, len(data))
            status = 206
        self.send_response_only(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(end - start))
        worker = bool(self.link and self.server.permanent and self.server.role == "reader"
                      and self.path == "/" and status == 200)
        for field, value in reader_headers(worker, bool(valid)).items():
            self.send_header(field, value)
        if valid:
            self.send_header("Accept-Ranges", "bytes")
            if mime == "application/pdf":
                self.send_header("Content-Disposition", 'inline; filename="qingyue.pdf"')
            if partial:
                self.send_header("Content-Range", f"bytes {start}-{end-1}/{len(data)}")
        for cookie in getattr(self, "new_cookies", []):
            self.send_header("Set-Cookie", cookie)
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command == "HEAD":
            return
        for offset in range(start, end, 32768):
            if valid and not valid():
                return
            self.wfile.write(data[offset:min(end, offset + 32768)])

    def route(self):
        srv = self.server
        host = self.link["host"] if self.link else srv.host
        origin = "https://" + host if self.link else srv.url
        require(self.headers.get_all("Host") == [host], 403, "origin")
        require(not any(k.lower() == "forwarded" or k.lower().startswith("x-forwarded-")
                        for k in self.headers), 403, "origin")
        require(self.requestline.split()[1] == self.path and "?" not in self.path,
                404, "missing")
        if self.command in ("GET", "HEAD") and self.path in srv.assets:
            return self.answer(200, *srv.assets[self.path])
        durable = self.link and srv.permanent
        cookie_name = srv.cookie if not self.link else SESSION if durable else "__Host-qy-phone"
        def read_cookie(name):
            values = [v for s in self.headers.get_all("Cookie", []) for part in s.split(";")
                      for k, _, v in [part.strip().partition("=")] if k == name]
            return values[0] if len(values) == 1 else ""
        token = read_cookie(cookie_name)
        scope = {"link": self.link} if self.link else {}
        if durable:
            scope["proof"] = read_cookie(REMEMBER)
        if self.command in ("GET", "HEAD"):
            require(self.headers.get("Sec-Fetch-Site") in (None, "same-origin", "none"),
                    403, "origin")
            mime, data, valid = srv.app.media(self.path, token, **scope)
            return self.answer(200, mime, data, valid)

        require(self.headers.get_all("Origin") == [origin] and
                self.headers.get("Sec-Fetch-Site") in (None, "same-origin"), 403, "origin")
        require(len(self.headers.get_all("Content-Type", [])) == 1 and
                self.headers.get_content_type() == "application/json", 415, "json")
        lengths = self.headers.get_all("Content-Length", [])
        limit = (1<<20) if srv.permanent and srv.role=="admin" and self.path in (
            "/api/admin/folders-preview","/api/admin/folders-publish") else 8192
        require(not self.headers.get("Transfer-Encoding") and len(lengths) == 1 and
                re.fullmatch(r"[0-9]{1,7}", lengths[0]) and int(lengths[0]) <= limit,
                413, "size")
        body = parse_body(self.rfile.read(int(lengths[0])))
        reply, cookie = srv.app.post(self.path, body, token, **scope)
        if isinstance(cookie, Cookies):
            require(durable, 503, "invalid")
            fields = [(SESSION, cookie.session), (REMEMBER, cookie.browser)]
        else:
            fields = [(cookie_name, cookie)]
        self.new_cookies = []
        for name, value in fields:
            if value is None:
                continue
            require(re.fullmatch(r"[A-Za-z0-9_-]{0,128}", value), 503, "invalid")
            age = "" if value else "; Max-Age=0"
            if name == REMEMBER and value:
                age = f"; Max-Age={REMEMBER_DAYS * 86400}"
            self.new_cookies.append(f"{name}={value}; Path=/; Secure; HttpOnly; SameSite=Strict" + age)
        self.answer(200, "application/json", encode(reply))

    def do_GET(self):
        try:
            self.route()
        except Refusal as exc:
            self.answer(exc.status, "application/json", encode(exc.payload))
        except OSError:
            self.close_connection = True
        except Exception:
            self.answer(503, "application/json", b'{"error":"unavailable"}')

    do_POST = do_HEAD = do_GET


class LocalHTTP(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, role, app, port=0, *, private=False):
        if private and role != "reader":
            raise ValueError("only the reader can be connected to the private relay")
        self.private = private
        self.role = role
        self.app = app
        self.permanent = bool(getattr(app, "permanent", False))
        self.assets = assets(role, self.permanent)
        self.slots = threading.BoundedSemaphore(24)
        super().__init__((LOOPBACK, port), Request)
        # Cookies are shared across ports. Give each role a distinct, disposable
        # loopback hostname so its cookie is never sent to other localhost apps.
        self.host = f"qy-{role}-{secrets.token_hex(8)}.localhost:{self.server_port}"
        self.url = "http://" + self.host
        self.cookie_path = "/"
        self.cookie = "__Host-qy-" + role

    def server_bind(self):
        # Bind IPv4 loopback without resolving the machine name.
        self.socket.bind(self.server_address)
        self.server_address = self.socket.getsockname()
        self.server_name, self.server_port = self.server_address

    def process_request(self, request, client_address):
        if client_address[0] != LOOPBACK or not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        request.settimeout(4)
        super().process_request(request, client_address)

    def process_request_thread(self, *args):
        try:
            super().process_request_thread(*args)
        finally:
            self.slots.release()

    def handle_error(self, *args):
        pass
