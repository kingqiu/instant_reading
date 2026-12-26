"""Keep an isolated mobile browser open through cold restarts of the virtual service."""
from contextlib import ExitStack
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_resident import (BROWSERS, Fixture, OUT, Resident, authenticator, cleared, confirm,
    expect, manager, open_book, open_profile, pair, private, publish, report, require, sync_playwright)
from mobile_store import DAY


def main():
    os.umask(0o077)
    expect.set_options(timeout=12000)
    errors = set()
    with ExitStack() as stack:
        pw = stack.enter_context(sync_playwright())
        folder = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=OUT))).resolve()
        host = "127.0.0.1"
        desktop = pw.chromium.launch(executable_path=BROWSERS["chrome"],headless=True,
                   args=["--disable-background-networking","--no-first-run","--no-proxy-server",
                         "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE *.localhost"])
        stack.callback(desktop.close)
        server, cert = stack.enter_context(private.temporary_tls(host,0,False,bridge=True))
        def link(target):
            return Fixture(target,host,server,False,cert)
        stack.enter_context(patch("device_access.PrivateLink", link))
        root = folder / "service"
        with Resident(root) as first:
            first.phone = link(first.phone.target)
            admin = manager(first,desktop,errors)
            publish(admin)
            admin.locator("#phoneStart").click()
            admin.locator("#phoneOpen").click()
            expect(admin.locator("#phoneUrl")).to_be_visible()
            url = admin.locator("#phoneUrl").input_value()
            phone = stack.enter_context(open_profile(pw,"chrome",folder/"isolated",url,errors))
            pair(admin,phone,"随身阅读")
            key = authenticator(phone)
            phone.locator("#addKey").click()
            expect(phone.locator("#toast")).to_contain_text("通行密钥已设置")
            open_book(phone,"pdf")
            phone.locator("#next").click()
            expect(phone.locator("#counter")).to_have_text("2 / 2")
            phone.locator("#save").click()
            expect(phone.locator("#toast")).to_contain_text("已记住续读位置")
            phone.locator("#back").click()
            expect(phone.locator("#books")).to_be_visible()
            admin.context.close()
        cleared(phone,"offline",16000)
        report("保持浏览器和网络在线，后台服务退出后旧标签自动清屏")
        with Resident(root) as second:
            second.reconnect()
            admin = manager(second,desktop,errors)
            expect(admin.locator("#phoneUrl")).to_have_value(url)
            expect(phone.locator("#books .book")).to_have_count(4,timeout=18000)
            expect(phone.locator("#resume")).to_have_count(0)
            open_book(phone,"pdf")
            expect(phone.locator("#counter")).to_have_text("2 / 2")
            phone.locator("#back").click()
            expect(admin.locator("#pending .pair")).to_have_count(0)
            expect(admin.locator("#devices")).to_contain_text("通行密钥")
            report("重启后台后原标签自动恢复，保留 PDF 位置及通行密钥，不需要再次配对")
            admin.context.close()
        # Use a deterministic 31-day application clock without changing the system time.
        with Resident(root) as third:
            prior = third.store.clock()
            third.store.clock = lambda: prior + 31 * DAY
            third.reconnect()
            admin = manager(third,desktop,errors)
            expect(admin.locator("#phoneUrl")).to_have_value(url)
            cleared(phone,"locked",21000)
            phone.locator("#unlockKey").click()
            expect(phone.locator("#books .book")).to_have_count(4)
            expect(admin.locator("#pending .pair")).to_have_count(0)
            report("模拟 31 天后，用原通行密钥重新验证即可读取，Mac 侧无新审批")
            phone.context.clear_cookies()
            phone.reload()
            expect(phone.locator("#unlockKey")).to_be_visible()
            confirm(admin,admin.locator("#devices .revoke"))
            expect(phone.locator("#unlockKey")).to_be_hidden(timeout=15000)
            expect(phone.locator("#library")).to_be_hidden()
            expect(phone.locator("#request")).to_be_visible()
            require(key is not None and not third.broker.profiles(),"未清除配对")
            admin.context.close()
            report("撤销后即使保留通行密钥，也不再提供恢复入口")
    require(not errors,"页面异常")


if __name__ == "__main__":
    try:
        main()
    except Exception as err:
        import traceback
        frames = [(Path(t.filename).name,t.lineno) for t in traceback.extract_tb(err.__traceback__)]
        print("FAIL",type(err).__name__,frames[-7:],flush=True)
        sys.exit(1)
