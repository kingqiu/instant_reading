"""4C acceptance using isolated browser profiles, mock iOS identity and temporary TLS."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_ui import (BROWSERS, SHOTS as OLD, cleared, confirm, expect, new_page, open_book,
                      pair, publish, report, require, search, sync_playwright)
import check_private as private
import private_link as ts
from resident import Resident

OUT = OLD.with_name("mobile-4c")
OUT.mkdir(exist_ok=True, mode=0o700, parents=True)
private.SHOTS = OUT
sys.path.insert(0,str(OUT/"lib"))


class Fixture(private.SelfLink):
    def __init__(self, target, ip, bridge, actual, cert):
        super().__init__(target, ip, bridge.server_address[1], actual, cert)
        self.bridge = bridge
        self.found = True
        if not actual:
            self.url = self.url.replace("127.0.0.1","localhost")

    def open(self, uid, domain):
        grant = super().open(uid, domain)
        self.bridge.target = self.target
        self.active["network"] = ts.Network(domain,"demo",(self.ip,),(self.sample,))
        return grant

    def restore(self, pin):
        net = ts.Network("shelf.virtual.ts.net","demo",(self.ip,),(self.sample,))
        require(net.binding(self.sample) == pin, "未匹配到原授权设备")
        return self.open(self.sample.uid, net.domain)


def manager(app, desktop, errors):
    a = new_page(desktop, app.admin_url, (1380,1020), errors)
    a.locator("#code").fill(app.code)
    a.locator("#login").click()
    expect(a.locator("#desk")).to_be_visible()
    return a


@contextmanager
def open_profile(pw, kind, folder, url, errors):
    config = dict(locale="zh-CN", headless=True, accept_downloads=False,
                  ignore_https_errors=True, **pw.devices["iPhone 15"])
    config.pop("default_browser_type", None)
    if kind == "webkit":
        engine = pw.webkit
    else:
        engine = pw.chromium
        if kind == "comet":
            # Comet starts an internal onboarding WebContents without a window.
            # Only size our own tab so the launcher need not resize that target.
            config = dict(locale="zh-CN", headless=True, accept_downloads=False,
                          ignore_https_errors=True, no_viewport=True)
        config.update(executable_path=BROWSERS[kind],args=[
            "--disable-background-networking","--no-first-run","--no-proxy-server",
            "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE *.localhost"])
    ctx = engine.launch_persistent_context(folder, **config)
    try:
        p = ctx.new_page() if kind == "comet" or not ctx.pages else ctx.pages[0]
        def guard(route):
            u = urlsplit(route.request.url)
            if u.scheme != "https" or u.netloc != urlsplit(url).netloc or u.query or u.fragment:
                if route.request.frame.page == p:
                    errors.add("不应访问其他来源或携带参数")
                route.abort()
                return
            route.continue_()
        ctx.route("**/*",guard)
        ctx.route_web_socket("**/*",lambda ws:ws.close())
        ctx.set_default_timeout(12000)
        if kind == "comet":
            p.set_viewport_size({"width":390, "height":844})
        p.on("pageerror",lambda e:errors.add("脚本错误"))
        p.goto(url)
        yield p
    finally:
        ctx.close()


def authenticator(page):
    # Virtual ES256 platform authenticator only in this disposable test process.
    client = page.context.new_cdp_session(page)
    client.send("WebAuthn.enable")
    client.send("WebAuthn.addVirtualAuthenticator",{"options":{
        "protocol":"ctap2","transport":"internal","hasResidentKey":True,"hasUserVerification":True,
        "isUserVerified":True,"automaticPresenceSimulation":True}})
    return client


def check_key(page, admin):
    device = authenticator(page)
    expect(page.locator("#addKey")).to_be_visible()
    page.locator("#addKey").click()
    expect(page.locator("#toast")).to_contain_text("通行密钥已设置")
    expect(admin.locator("#devices")).to_contain_text("通行密钥")
    page.locator("#pairOptions").click()
    expect(page.locator("#lockNow")).to_be_visible()
    page.screenshot(path=OUT/"passkey.png",scale="css")
    page.locator("#lockNow").click()
    cleared(page,"locked")
    page.locator("#unlockKey").click()
    expect(page.locator("#library")).to_be_visible()
    page.context.clear_cookies()
    page.reload()
    expect(page.locator("#unlockKey")).to_be_visible()
    page.locator("#unlockKey").click()
    expect(page.locator("#books .book")).to_have_count(4)
    expect(admin.locator("#devices .device")).to_have_count(1)
    report("独立虚拟平台认证器完成注册、锁定和解锁。仅在选定设备内，清除站点数据后再次验证可恢复访问")
    return device


def run(pw, root, folder, desktop, link, kind, actual):
    name = kind + ("-private" if actual else "")
    issues = set()
    with patch("device_access.PrivateLink",link):
        with Resident(root) as app:
            app.phone = link(app.phone.target)
            admin = manager(app,desktop,issues)
            publish(admin)
            expect(admin.locator("#published")).to_contain_text("4 份")
            admin.locator("#phoneStart").click()
            expect(admin.locator("#phonePanel code")).to_have_text("shelf.virtual.ts.net")
            admin.locator("#phoneOpen").click()
            expect(admin.locator("#phoneUrl")).to_be_visible(timeout=18000)
            url = private.decode(admin.locator(".shelfQR"))
            require(url == app.phone.url == admin.locator("#phoneUrl").input_value(), "手机入口不一致")
            require("/" not in urlsplit(url).path and not urlsplit(url).query and not urlsplit(url).fragment,
                    "不应在 URL 中携带身份信息")
            report("固定 HTTPS 入口和二维码一致，地址不含密钥和参数")
            with open_profile(pw,kind,folder,url,issues) as phone:
                cleared(phone,"unpaired")
                pair(admin,phone,"试读手机")
                expect(phone.locator("#pairedTip")).to_be_visible()
                expect(admin.locator("#devices")).to_contain_text("已记住")
                expect(phone.locator("#books .book")).to_have_count(4)
                if not actual:
                    phone.screenshot(path=OUT/(name+"-paired.png"),scale="css")
                    admin.screenshot(path=OUT/(name+"-manager.png"),scale="css")
                if kind=="chrome" and not actual:
                    device = check_key(phone,admin)
                    require(device is not None, "虚拟认证器丢失")
                else:
                    phone.locator("#dismissTip").click()
                search(phone,"铜铃日记",0)
                search(phone,"退潮线",1)
                open_book(phone,"md")
                expect(phone.locator("#content mark").first).to_be_visible()
                phone.locator("#back").click()
                search(phone,"",4)
                open_book(phone,"gallery")
                phone.locator("#next").click()
                expect(phone.locator("#counter")).to_have_text("2 / 2")
                phone.locator("#save").click()
                expect(phone.locator("#toast")).to_contain_text("已记住续读位置")
                phone.context.set_offline(True)
                cleared(phone,"offline",16000)
                phone.context.set_offline(False)
                expect(phone.locator("#reader[data-kind=gallery]")).to_be_visible(timeout=18000)
                expect(phone.locator("#counter")).to_have_text("2 / 2")
                report("完成一次配对，搜索和授权隔离通过，网络切换后原位续读")
            admin.context.close()
        # A completely new controller, sandboxed child, relay lease and browser process.
        with Resident(root) as app:
            app.reconnect()
            admin = manager(app,desktop,issues)
            expect(admin.locator("#phoneUrl")).to_have_value(url,timeout=22000)
            expect(admin.locator("#devices .device")).to_have_count(1)
            with open_profile(pw,kind,folder,url,issues) as phone:
                expect(phone.locator("#books .book")).to_have_count(4)
                expect(phone.locator("#pairedTip")).to_be_hidden()
                expect(admin.locator("#pending .pair")).to_have_count(0)
                phone.screenshot(path=OUT/(name+"-return.png"),scale="css")
                expect(phone.locator("#resume")).to_have_count(0)
                open_book(phone,"gallery")
                expect(phone.locator("#counter")).to_have_text("2 / 2")
                require(phone.locator("#content img").evaluate("async e=>{await e.decode();return e.naturalWidth>0}"),
                        "重启后媒体无法解码")
                report("退出整个浏览器并重启服务后，用原网址直接进入书架并续读第 2 张，未再次配对")
                phone.locator("#back").click()
                open_book(phone,"html")
                expect(phone.locator("#content")).to_contain_text("北极星")
                phone.locator("#back").click()
                open_book(phone,"pdf")
                expect(phone.locator("#counter")).to_contain_text("1 / 2")
                require(phone.locator("#content img").evaluate("async e=>{await e.decode();return e.naturalWidth>0}"),
                        "重启后 PDF 无法解码")
                with tempfile.TemporaryDirectory(dir=OUT) as other:
                    with open_profile(pw,kind,other,url,issues) as guest:
                        cleared(guest,"unpaired")
                        report("相同网址在另一浏览器不会显示任何资料")
                start=time.monotonic()
                confirm(admin,admin.locator("#devices .revoke"))
                cleared(phone,"revoked",18000)
                report(f"当前页面撤销后 {time.monotonic()-start:.2f} 秒清屏")
                phone.reload()
                expect(phone.locator("#request")).to_be_visible()
                expect(phone.locator("#unlockKey")).to_be_hidden()
                expect(phone.locator("#library")).to_be_hidden()
                expect(admin.locator("#devices .device")).to_have_count(0)
            confirm(admin,admin.locator("#phoneClose"))
            expect(admin.locator("#phoneStart")).to_be_visible()
            admin.context.close()
        with Resident(root) as app:
            app.reconnect()
            require(app.phone.active is None and app.store.data["bindings"] == [], "已关闭入口被自动恢复")
    require(not issues, "、".join(issues))
    report("撤销后刷新无法恢复，手动关闭入口后重启保持关闭，全程没有跨站资源和脚本异常")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine",choices=["chrome","comet","webkit"],default="webkit")
    parser.add_argument("--own-tailscale",action="store_true")
    args = parser.parse_args()
    real = args.own_tailscale
    os.umask(0o077)
    expect.set_options(timeout=11000)
    ip = private.self_check() if real else "127.0.0.1"
    print("4C ·",args.engine,"·", "Tailscale 自回连" if real else "回环",
          "· 虚拟资料和模拟 iOS 身份 · 独立浏览器进程",flush=True)
    with sync_playwright() as pw, tempfile.TemporaryDirectory(dir=OUT) as tmp:
        temp=Path(tmp).resolve()
        desk=pw.chromium.launch(executable_path=BROWSERS["comet"],headless=True,
                 args=["--disable-background-networking","--no-first-run","--no-proxy-server",
                       "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE *.localhost"])
        try:
            with private.temporary_tls(ip,0,real,bridge=True) as (server,cert):
                def link(target):
                    return Fixture(target,ip,server,real,cert)
                run(pw,temp/"service",temp/"phone",desk,link,args.engine,real)
        finally:
            desk.close()
            if real:
                require(private.self_check()==ip,"未确认转发已清理")
                report("本轮临时 Tailscale 转发已退出，Serve 与 Funnel 为空")


if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        import traceback
        if type(exc).__name__ == "CheckFailure":
            print(str(exc)[:128],flush=True)
        print("FAIL",type(exc).__name__,[(Path(t.filename).name,t.lineno) for t in traceback.extract_tb(exc.__traceback__)[-9:]],flush=True)
        sys.exit(1)
