"""Desktop reader integration tests. Only synthetic files and a temporary loopback port."""
from contextlib import closing
from hashlib import sha256
from http.client import HTTPConnection
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server

HTML = 'Work/演示 + 样例.html'
NOTE = 'Work/普通笔记.md'
EXCLUDED = '.obsidian/未索引.html'
RAW = b'<!doctype html><p>static page</p><script>document.title="demo-active"</script>'
REV = sha256(RAW).hexdigest()
FRAME = {'Sec-Fetch-Dest': 'iframe', 'Sec-Fetch-Site': 'same-origin'}


class InteractiveReader(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.root = base / 'vault'
        for path in (HTML, NOTE, EXCLUDED):
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(RAW)
        self.srv = server.Local(server.Storage(self.root, base / 'backups'), 0)
        worker = Thread(target=self.srv.serve_forever, args=(.02,), daemon=True)
        worker.start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(worker.join, 2)
        self.addCleanup(self.srv.shutdown)
        self.assertTrue(self.srv.index.ready.wait(5))
        self.assertIn(HTML, self.srv.index.data[0])
        self.assertIn(NOTE, self.srv.index.data[0])
        self.assertNotIn(EXCLUDED, self.srv.index.data[0])

    def request(self, url, data=None, headers=None, expected=200):
        head = {}
        if data is not None:
            head.update({'Origin': self.srv.origin, 'X-Reader': self.srv.token,
                         'Content-Type': 'application/json'})
        head.update(headers or {})
        body = json.dumps(data).encode() if data is not None else None
        with closing(HTTPConnection('127.0.0.1', self.srv.server_port, timeout=5)) as conn:
            conn.request('POST' if data is not None else 'GET', url, body, head)
            response = conn.getresponse()
            raw = response.read()
            if expected is None:
                self.assertTrue(400 <= response.status < 500, response.status)
            else:
                self.assertEqual(response.status, expected)
            if response.status >= 400:
                self.assertNotIn(b'demo-active', raw)
                self.assertNotIn(b'demo-changed', raw)
            self.assertIn('no-store', response.getheader('Cache-Control', ''))
            return response.headers, raw

    def ticket(self):
        _, body = self.request('/interactive-open', {'path': HTML, 'rev': REV})
        url = json.loads(body)['url']
        self.assertTrue(url.startswith('/interactive/') and '?' not in url)
        self.assertFalse(self.srv.media in url or self.srv.token in url)
        return url

    def test_authenticated_indexed_html_only(self):
        for headers in ({'X-Reader': ''}, {'Origin': 'https://example.invalid'}):
            self.request('/interactive-open', {'path': HTML, 'rev': REV}, headers, 403)
        for path in (NOTE, EXCLUDED, 'Work/不存在.html'):
            with self.subTest(path=path):
                self.request('/interactive-open', {'path': path, 'rev': REV}, expected=None)
        self.request('/interactive-open', {'path': HTML}, expected=None)
        self.request('/interactive-open', {'path': HTML, 'rev': '0' * 64}, expected=409)

    def test_only_same_origin_iframe(self):
        for headers in ({}, {'Sec-Fetch-Dest': 'iframe'}, {'Sec-Fetch-Site': 'same-origin'},
                        {**FRAME, 'Sec-Fetch-Dest': 'document'},
                        {**FRAME, 'Sec-Fetch-Site': 'cross-site'}):
            with self.subTest(headers=headers):
                self.request(self.ticket(), headers=headers, expected=None)

    def test_one_use_sandboxed_response(self):
        url = self.ticket()
        headers, body = self.request(url, headers=FRAME)
        self.assertEqual(body, RAW)
        self.assertEqual(headers.get_content_type(), 'text/html')
        self.assertEqual(headers['Referrer-Policy'], 'no-referrer')
        directives = {part.split()[0]: part.split()[1:] for part in
                      headers['Content-Security-Policy'].split(';') if part.strip()}
        self.assertEqual(directives['sandbox'], ['allow-scripts'])
        self.assertEqual(directives['default-src'], ["'none'"])
        self.assertEqual(directives['script-src'], ["'unsafe-inline'"])
        self.assertEqual(directives['frame-ancestors'], ["'self'"])
        self.assertEqual(directives['form-action'], ["'none'"])
        self.assertEqual(directives.get('connect-src', directives['default-src']), ["'none'"])
        self.request(url, headers=FRAME, expected=None)

    def test_expired_ticket(self):
        url = self.ticket()
        # Advance only the server's clock. Leave the HTTP client and index thread alone.
        with patch.object(server, 'time', wraps=time) as clock:
            clock.monotonic.return_value = time.monotonic() + 600
            self.request(url, headers=FRAME, expected=None)

    def test_revision_checked_again_at_redemption(self):
        url = self.ticket()
        (self.root / HTML).write_bytes(RAW.replace(b'demo-active', b'demo-changed'))
        self.request(url, headers=FRAME, expected=409)
        self.request('/interactive-open', {'path': HTML, 'rev': REV}, expected=409)

    def test_media_stays_static_after_interactive_read(self):
        self.request(self.ticket(), headers=FRAME)
        for extra in ({}, {'select': '1', 'rev': REV}, {'text': '1'}, {'interactive': '1'}):
            with self.subTest(options=extra):
                url = '/media?' + urlencode({'key': self.srv.media, 'path': HTML, **extra})
                headers, body = self.request(url)
                self.assertIn(b'static page', body)
                self.assertNotIn(b'demo-active', body)
                csp = headers['Content-Security-Policy']
                self.assertIn("script-src 'none'", csp)
                self.assertNotIn('allow-scripts', csp)
        self.assertEqual((self.root / HTML).read_bytes(), RAW)


if __name__ == '__main__':
    unittest.main()
