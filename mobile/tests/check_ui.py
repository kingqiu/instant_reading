"""4B 界面验收。只启动临时实例，测试用浏览器不复用现有用户资料。"""
import argparse
import re
import sys
import time
import traceback
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

MOBILE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MOBILE))
from rehearsal import Rehearsal
from transport import WORK

SHOTS = WORK.with_name("mobile-4b-private")
SHOTS.mkdir(mode=0o700, parents=True, exist_ok=True)

BROWSERS = {
    "chrome": "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "comet": "/Applications/Comet.app/Contents/MacOS/Comet",
}
PRIVATE = ("铜铃日记", "灰兔草稿", "红陶底片", "烛台暗号", "蓝色书签",
           "intertidal", "A Day on the Shore", "正午")


class CheckFailure(AssertionError):
    """Only static, non-sensitive reasons may be emitted by the test runner."""


def require(condition, reason):
    if not condition:
        raise CheckFailure(reason)


def report(message):
    print("PASS", message, flush=True)


def new_page(browser, url, size, violations, *, mobile=False):
    target = urlsplit(url)
    role = "reader" if mobile else "admin"
    expected = r"qy-" + role + r"-[a-f0-9]{16}\.localhost"
    require(target.scheme == "http" and re.fullmatch(expected, target.hostname or "")
            and target.port and target.port != 17839 and target.path in ("", "/")
            and not (target.query or target.fragment or target.username or target.password),
            "仅允许本轮隔离服务的本机临时端口")
    context = browser.new_context(
        viewport=dict(zip(("width", "height"), size)), locale="zh-CN",
        is_mobile=mobile, has_touch=mobile,
        accept_downloads=False,
    )
    context.set_default_timeout(10_000)

    def intercept(route):
        dest = urlsplit(route.request.url)
        # Chromium renders PDFs using its packaged offline viewer, including
        # chrome://resources stylesheets. Neither origin is an HTTP destination.
        if ((dest.scheme, dest.netloc) == ("chrome-extension", "mhjfbmdgcfjbbpaeojofohoefgiehjai")
                or (dest.scheme, dest.netloc) == ("chrome", "resources")):
            route.continue_()
            return
        if (dest.scheme, dest.netloc) != (target.scheme, target.netloc):
            scheme = dest.scheme if dest.scheme in ("http", "https", "chrome", "chrome-extension", "blob", "data") else "other"
            destination = "loopback" if (dest.hostname or "").endswith(".localhost") else "other"
            violations.add(f"出现非本实例请求，已阻止 {scheme} / {destination} / {route.request.resource_type}")
            route.abort()
            return
        page_number = dest.path.startswith("/media/") and re.fullmatch(r"page=[1-9][0-9]*", dest.fragment)
        if dest.query or (dest.fragment and not page_number):
            violations.add("请求地址包含额外参数")
        route.continue_()

    def audit(response):
        path = urlsplit(response.url).path
        if path.startswith(("/api/", "/media/")) and "no-store" not in response.headers.get("cache-control", ""):
            violations.add("敏感响应缺少 no-store")

    context.route("**/*", intercept)
    context.route_web_socket("**/*", lambda ws: ws.close())
    # Do not inject Playwright's navigator.serviceWorker shim into the PDF plugin.
    # A fresh context starts without workers. Treat any registration as a failure.
    context.on("serviceworker", lambda sw: violations.add("不应注册 Service Worker"))
    context.on("response", audit)
    page = context.new_page()
    page.on("pageerror", lambda err: violations.add("前端有未处理错误"))
    page.goto(url)
    return page


def check_browser_state(page):
    # Comet may add unrelated browser cookies even in a fresh context.
    cookies = [cookie for cookie in page.context.cookies()
               if cookie["domain"] == urlsplit(page.url).hostname]
    require(cookies and all(c["secure"] and c["httpOnly"] and c["sameSite"] == "Strict"
                            for c in cookies), "Cookie 安全属性不全")
    require(not page.evaluate("localStorage.length + sessionStorage.length"), "浏览器存储不为空")
    require(not (urlsplit(page.url).fragment or urlsplit(page.url).query), "页面地址包含参数")


def pair(admin, reader, name):
    reader.locator("#deviceName").fill(name)
    reader.locator("#pair").click()
    code = reader.locator("#pairCode")
    expect(code).to_be_visible()
    pending = admin.locator("#pending .pair").filter(has_text=name)
    expect(pending).to_be_visible()
    digits = "".join(code.inner_text().split())
    require(re.fullmatch(r"[0-9]{6}", digits) and digits == pending.locator(".code").inner_text().strip(),
            "配对核对码不匹配")
    pending.locator(".approve").click()
    expect(reader.locator("#library")).to_be_visible()
    check_browser_state(reader)


def publish(admin):
    for book, options in (("coast", ["highlight"]), ("sky", []),
                          ("gallery", ["dawn", "dusk"]), ("guide", [])):
        item = admin.locator(f"#items .book[data-id='{book}']")
        item.locator(".pick").check()
        for option in options:
            item.locator(f".option[value='{option}']").check()
    admin.locator("#preview").click()
    review = admin.locator("#review")
    expect(review).to_be_visible()
    expect(review.locator("article[data-kind]")).to_have_count(4)
    verify_scope(review)
    admin.locator("#publish").click()
    expect(review).to_be_hidden()


def verify_scope(node):
    content = node.text_content().casefold()
    require(not any(word.casefold() in content for word in PRIVATE), "存在未授权资料")


def search(page, q, matches):
    def submitted(res):
        return (urlsplit(res.url).path == "/api/library"
                and res.request.post_data_json.get("q") == q)

    with page.expect_response(submitted) as result:
        page.locator("#search").fill(q)
    payload = result.value.json()
    require(len(payload["books"]) == matches, "搜索结果数不符")
    require(not any(word.casefold() in str(payload).casefold() for word in PRIVATE),
            "搜索返回未授权信息")
    expect(page.locator("#books .book")).to_have_count(matches)
    if not matches:
        expect(page.locator("#books .empty")).to_be_visible()


def open_book(page, kind):
    page.locator(f"#books .book[data-kind='{kind}']").click()
    expect(page.locator(f"#reader[data-kind='{kind}']")).to_be_visible()
    verify_scope(page.locator("#reader"))


def screenshot(page, name):
    require(page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"),
            "页面超出屏幕宽度")
    expect(page.locator("#gate")).to_be_hidden()
    page.screenshot(path=SHOTS / name, animations="disabled")


def read_pdf(page, name):
    with page.expect_response(lambda r: "/media/" in r.url
                              and r.headers.get("content-type", "").startswith("application/pdf")) as pdf:
        open_book(page, "pdf")
    require(pdf.value.status in (200, 206), "PDF 读取失败")
    expect(page.locator("#page")).to_have_attribute("max", "2")
    expect(page.locator("#content iframe")).to_be_visible()
    # Native viewer paints asynchronously after its own HTML has loaded.
    page.wait_for_timeout(1100)
    screenshot(page, name)


def confirm(admin, control):
    control.click()
    admin.locator("#confirmYes").click()


def cleared(page, state, timeout=10_000):
    expect(page.locator(f"#gate[data-state='{state}']")).to_be_visible(timeout=timeout)
    expect(page.locator("#library")).to_be_hidden()
    require("潮间带的一天" not in page.locator("body").text_content(), "锁定后仍残留资料标题")
    expect(page.locator("#books .book, #content > *")).to_have_count(0)


def exercise(app, browser, name):
    violations = set()
    admin = new_page(browser, app.admin_url, (1380, 920), violations)
    admin.locator("#code").fill(app.code)
    admin.locator("#login").click()
    expect(admin.locator("#desk")).to_be_visible()
    check_browser_state(admin)
    phone = new_page(browser, app.reader_url, (390, 844), violations, mobile=True)
    pair(admin, phone, "试读手机")
    expect(phone.locator("#books .empty")).to_be_visible()
    report("本机登录、双端核对申请、手机配对、初始书架为空")

    publish(admin)
    expect(phone.locator("#books .book")).to_have_count(4, timeout=14_000)
    verify_scope(phone.locator("#library"))
    screenshot(phone, f"{name}-phone-shelf.png")
    require(not violations, "，".join(sorted(violations)))
    report("只发布选中的四份资料，已打开的书架自动更新")
    read_pdf(phone, f"{name}-phone-pdf.png")
    phone.locator("#back").click()
    expect(phone.locator("#books .book")).to_have_count(4)
    for term in PRIVATE:
        search(phone, term, 0)
    search(phone, "退潮线", 1)
    open_book(phone, "md")
    expect(phone.locator("#content mark").first).to_be_visible()
    expect(phone.locator("#content .note")).to_have_count(0)
    phone.locator("#chapter").select_option("3")
    phone.locator("#save").click()
    expect(phone.locator("#toast")).to_contain_text("已记住续读位置")
    report("未授权样本与未选项均无命中，正文搜索、单独授权划线、记段落可用")

    tablet = new_page(browser, app.reader_url, (1024, 820), violations, mobile=True)
    pair(admin, tablet, "试读平板")
    open_book(tablet, "md")
    expect(tablet.locator("#chapter")).to_have_value("3")
    expect(tablet.locator("#books")).to_be_visible()
    screenshot(tablet, f"{name}-tablet-read.png")
    open_book(tablet, "html")
    expect(tablet.locator("#content")).to_contain_text("北极星")
    expect(tablet.locator("#content script, #content iframe, #content img")).to_have_count(0)
    open_book(tablet, "gallery")
    image = tablet.locator("#content img").first
    expect(image).to_be_visible()
    for step in (0, 1):
        if step:
            tablet.locator("#next").click()
        require(image.evaluate("async img => { await img.decode(); return img.naturalWidth }") > 0,
                "图集没有加载有效图片")
    expect(tablet.locator("#next")).to_be_disabled()
    read_pdf(tablet, f"{name}-tablet-pdf.png")
    open_book(tablet, "md")
    expect(tablet.locator("#chapter")).to_have_value("3")
    check_browser_state(tablet)
    require(not violations, "，".join(sorted(violations)))
    report("手机记段落，平板分栏续读，查阅静态 HTML、两张获准图片和 PDF 后原位置保留")

    tablet.locator("#chapter").select_option("5")
    tablet.locator("#save").click()
    expect(tablet.locator("#toast")).to_contain_text("已记住续读位置")
    phone.locator("#chapter").select_option("7")
    phone.locator("#save").click()
    expect(phone.locator("#conflict")).to_be_visible()
    expect(phone.locator("#comparison")).to_contain_text("第 6 段")
    expect(phone.locator("#comparison")).to_contain_text("第 8 段")
    phone.locator("#keep").click()
    expect(phone.locator("#conflict")).to_be_hidden()
    report("旧端写入时显示两处冲突位置，选择保留另一端的位置")

    phone.context.set_offline(True)
    cleared(phone, "offline")
    def before_reconnect(route):
        if phone.locator("#library").is_visible() or phone.locator("#content > *").count():
            violations.add("重新验权前恢复了内容")
        route.continue_()
    phone.route(app.reader_url.rstrip("/") + "/api/status", before_reconnect, times=1)
    with phone.expect_response(lambda r: urlsplit(r.url).path == "/api/status") as status:
        phone.context.set_offline(False)
    require(status.value.json()["state"] == "ready", "重连核验失败")
    expect(phone.locator("#library")).to_be_visible()
    expect(phone.locator("#resume")).to_have_count(0)
    # Reconnection restores this open view. Reopening the list row uses the saved position.
    expect(phone.locator("#chapter")).to_have_value("7")
    phone.locator("#back").click()
    open_book(phone, "md")
    expect(phone.locator("#chapter")).to_have_value("5")
    check_browser_state(phone)
    require(not violations, "，".join(sorted(violations)))
    report("手机断网清屏、重连验权，检索词未写入网址，客户端未使用持久存储")

    started = time.monotonic()
    confirm(admin, admin.locator("#devices .device").filter(has_text="试读手机").locator(".revoke"))
    cleared(phone, "revoked", 30_000)
    elapsed = time.monotonic() - started
    require(elapsed < 30, "单机撤销清屏超时")
    expect(tablet.locator("#reader")).to_be_visible()
    report(f"单机撤销后手机 {elapsed:.2f} 秒清屏，平板继续阅读")

    confirm(admin, admin.locator("#items .book[data-id='coast'] .withdraw"))
    expect(tablet.locator("#books .book")).to_have_count(3)
    expect(tablet.locator("#resume")).to_have_count(0)
    expect(tablet.locator("#books .book[data-id='coast']")).to_have_count(0)
    expect(tablet.locator("#reader")).to_be_hidden()
    expect(tablet.locator("#content > *")).to_have_count(0)
    open_book(tablet, "html")
    report("单篇撤回后平板清除当前文章与续读位置，其他资料仍能打开")

    started = time.monotonic()
    confirm(admin, admin.locator("#access"))
    cleared(tablet, "paused", 30_000)
    elapsed = time.monotonic() - started
    require(elapsed < 30, "全部关闭清屏超时")
    report(f"关闭全部移动访问后平板 {elapsed:.2f} 秒清屏")
    require(not violations, "，".join(sorted(violations)))
    report("无非目标请求、敏感响应禁缓存、无页面脚本异常")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser", choices=BROWSERS, default="chrome")
    name = parser.parse_args().browser
    SHOTS.mkdir(parents=True, exist_ok=True)
    expect.set_options(timeout=10_000)
    with Rehearsal() as app, sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=BROWSERS[name], headless=True,
            args=["--disable-background-networking", "--disable-component-update",
                  "--disable-sync", "--no-first-run", "--no-proxy-server",
                  "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE *.localhost"],
        )
        try:
            print(f"轻阅 4B · {name} {browser.version} · 手机 390×844 + 平板 1024×820", flush=True)
            exercise(app, browser, name)
        finally:
            browser.close()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # 禁止把 Playwright 调用参数（如管理码、配对码）或请求内容带入报告。
        frames = [str(f.lineno) for f in traceback.extract_tb(exc.__traceback__) if f.filename == __file__]
        print("FAIL", type(exc).__name__, "check_ui.py", " → ".join(frames), file=sys.stderr)
        if isinstance(exc, CheckFailure):
            print(str(exc), file=sys.stderr)
        sys.exit(1)
