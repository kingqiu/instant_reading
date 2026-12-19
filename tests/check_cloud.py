"""Chrome recovery checks with temporary notes and generated images."""
import time
from urllib.parse import urlsplit, parse_qs
from playwright.sync_api import sync_playwright, expect
import errno
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import test_backend as base
import server


class BrowserRecovery(unittest.TestCase):
    setUp = base.TestBackend.setUp
    close_service = base.TestBackend.close_service
    wait_for = base.TestBackend.wait_for
    request = base.TestBackend.request
    post = base.TestBackend.post
    media = base.TestBackend.media

    def test_browser(self):
        with sync_playwright() as pw:
            b = pw.chromium.launch(channel="chrome", headless=True)
            p = b.new_page()
            p.set_default_timeout(5000)
            p.goto(self.srv.boot)
            row = p.locator("#rows .row").filter(has_text="标题").first
            row.wait_for()
            p.wait_for_timeout(400)
            orig = self.srv.index.detail

            def slow(path):
                if path == base.NOTE:
                    raise TimeoutError(errno.ETIMEDOUT, "wait")
                return orig(path)

            with patch.object(self.srv.index, "detail", slow), patch.object(
                server, "_RETRY_DELAYS", (0.4, 0.5)
            ):
                row.click()
                p.locator("#body").get_by_text("自动重试", exact=False).wait_for()
                p.get_by_role("button", name="重新打开", exact=True).wait_for()
            p.get_by_role("button", name="重新打开", exact=True).click()
            p.locator("#body").get_by_text("正文包含", exact=False).first.wait_for()
            with patch.object(
                self.srv.index,
                "detail",
                side_effect=[BlockingIOError(errno.EAGAIN, "wait"), orig(base.NOTE)],
            ):
                row.click()
                p.wait_for_timeout(900)
                self.assertIn("正文包含", p.locator("#body").inner_text())
            b.close()

    def test_switch(self):
        with sync_playwright() as pw:
            b = pw.chromium.launch(channel="chrome", headless=True)
            p = b.new_page()
            p.set_default_timeout(4500)
            p.goto(self.srv.boot)
            rows = p.locator("#rows .row")
            row = rows.filter(has_text="标题").first
            row.wait_for()
            p.wait_for_timeout(400)
            orig = self.srv.index.detail

            def slow(path):
                if path == base.NOTE:
                    time.sleep(1.5)
                return orig(path)

            with patch.object(self.srv.index, "detail", slow):
                row.click()
                p.locator("#body").get_by_text("自动重试", exact=False).wait_for()
                rows.filter(has_text="PDF").first.click()
                p.wait_for_timeout(1200)
                self.assertNotIn("正文包含", p.locator("#body").inner_text())
                self.assertIn("PDF", p.locator("#meta").text_content())
            b.close()

    def test_chrome_cover_unavailable(self):
        names = ["Learning/demo/2026-01-01_示例图组_%02d_示例.png" % i for i in range(1, 7)]
        for name in names:
            base.write_file(self.root, name, base.PNG)
        self.srv.index.wake.set()
        self.wait_for(lambda: all(p in self.srv.index.data[0] for p in names))
        with sync_playwright() as pw:
            b = pw.chromium.launch(channel="chrome", headless=True)
            page = b.new_page(viewport={"width": 1400, "height": 920})
            page.set_default_timeout(5000)
            failed = []

            def intercept(req):
                target = parse_qs(urlsplit(req.request.url).query).get("path", [""])[0]
                if target == names[0] and not recovering[0]:
                    failed.append(target)
                    return req.fulfill(status=503, body="unavailable")
                return req.continue_()

            recovering = [False]
            page.route("**/media?*", intercept)
            read_asset = server.ready_asset

            def check_cover(store, path):
                if path == names[0]:
                    raise AssertionError("gallery should not require cover")
                return read_asset(store, path)

            with patch.object(server, "ready_asset", side_effect=check_cover):
                page.goto(self.srv.boot)
                page.locator("#query").fill("示例图组")
                row = page.locator("#rows .row").filter(has_text="图集 · 6 张").first
                row.locator(".title").click()
                expect(page.locator(".albumGrid .tile")).to_have_count(6)
            page.wait_for_function(
                "() => document.querySelectorAll('.tile img').length===6&&[...document.querySelectorAll('.tile img')].slice(1).every(i=>i.naturalWidth>0)",
                timeout=10000,
            )
            self.assertTrue(failed)
            self.assertEqual(page.locator(".tile img").first.evaluate("i=>i.naturalWidth"), 0)
            recovering[0] = True
            page.wait_for_function(
                "() => document.querySelector('#rows .row img')?.naturalWidth>0&&[...document.querySelectorAll('.tile img')].every(i=>i.naturalWidth>0)",
                timeout=10000,
            )
            page.locator(".tile").first.click()
            page.wait_for_function("() => document.querySelector('#picture')?.naturalWidth>0")
            self.assertIn("1 / 6", page.locator(".picPosition").inner_text())
            b.close()


if __name__ == "__main__":
    unittest.main()
