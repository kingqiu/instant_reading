"""Cold-start regression. Only a disposable profile and the synthetic paired reader."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import base64
import hashlib
import json
import os
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import threading

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_ui import BROWSERS, expect, sync_playwright
from test_dual_reading import Pair
from test_rehearsal import fingerprint
from transport import assets, reader_headers


def run(pair, pw, profile):
    # Use a real loopback origin: page.route cannot serve the worker's script.
    # Browser authentication is exercised by the HTTPS suite. This fixture
    # maps one disposable client to a synthetic reader, never to an admin API.
    files = assets('reader', True)
    errors = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, mime, data):
            self.send_response(200)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(data)))
            for name, value in reader_headers(worker=True).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.headers.get('Host') != host or self.path not in files:
                return self.send_error(404)
            self.reply(*files[self.path])

        def do_POST(self):
            size = int(self.headers.get('Content-Length') or 0)
            if (self.headers.get('Host') != host or self.headers.get('Origin') != origin
                    or self.path not in ('/api/status','/api/library','/api/book','/api/ink','/api/offline')
                    or not 0 < size <= 8192):
                return self.send_error(403)
            payload = json.loads(self.rfile.read(size))
            result = pair.phone.request(self.path, payload)
            self.reply('application/json', json.dumps(result).encode())

    # A previously unrecognized browser opts in just once.
    def launch():
        ctx = pw.chromium.launch_persistent_context(profile, headless=True,
            executable_path=BROWSERS['chrome'], viewport={'width':360,'height':720},
            args=['--no-proxy-server','--disable-sync','--disable-background-networking',
                  '--ignore-certificate-errors-spki-list=' + pin,
                  '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'])
        page = ctx.pages[0]
        page.on('pageerror', lambda exc: errors.append(exc.name))
        page.set_default_timeout(8000)
        return ctx, page

    def read(page):
        page.locator('#books .book').first.click()
        expect(page.locator('#shortTitle')).to_have_text('岩岸')
        expect(page.locator('article')).to_contain_text('渔船回来了')
        expect(page.locator('article .inkLine')).to_have_count(1)
        expect(page.locator('#localStatus')).to_have_text('可离线读')

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        host = '127.0.0.1:' + str(server.server_port)
        origin = 'https://' + host
        with tempfile.TemporaryDirectory() as directory:
            key, cert = (str(Path(directory) / name) for name in ('key.pem', 'cert.pem'))
            subprocess.run(['openssl', 'req', '-x509', '-nodes', '-newkey', 'rsa:2048',
                            '-days', '1', '-subj', '/CN=disposable.invalid',
                            '-addext', 'subjectAltName=IP:127.0.0.1', '-keyout', key, '-out', cert],
                           capture_output=True, timeout=12, check=True)
            public = subprocess.check_output(['openssl', 'x509', '-in', cert, '-pubkey', '-noout'])
            spki = subprocess.check_output(['openssl', 'pkey', '-pubin', '-outform', 'DER'], input=public)
            pin = base64.b64encode(hashlib.sha256(spki).digest()).decode('ascii')
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.load_cert_chain(cert, key)
            server.socket = tls.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            ctx, page = launch()
            try:
                page.goto(origin)
                page.locator('#pairOptions').click()
                page.locator('#localManage').click()
                page.locator('#localEnable').click()
                expect(page.locator('#localEnable')).to_be_hidden()
                page.locator('#localDone').click()
                page.locator('#done').click()
                read(page)
                print('PASS opened article and one line stored in a new consenting profile')
            finally:
                ctx.close()
        finally:
            server.shutdown()
            thread.join()

    # No page, listening socket, temporary cookie injection or server fallback.
    ctx, page = launch()
    try:
        ctx.set_offline(True)
        page.goto(origin)
        expect(page.locator('#shelfTitle')).to_have_text('本机离线')
        read(page)
        assert not errors and fingerprint(pair.v) == pair.starting
        print('PASS original bookmark, worker, full article and line after browser restart without a server')
    finally:
        ctx.close()


if __name__ == '__main__':
    os.umask(0o077)
    fixture = Pair()
    try:
        fixture.prepare()
        fixture.create('潮水')
        with tempfile.TemporaryDirectory() as folder, sync_playwright() as pw:
            run(fixture, pw, folder)
    finally:
        fixture.close()
