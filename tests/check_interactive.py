"""Verify manual interactive reading using only a disposable library and browser."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import traceback
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server

PAGE = """<!doctype html><meta charset=utf-8><title>测试课件</title>
<h1>测试投影</h1><button id="next">翻页</button><p id="result">尚未运行</p>
<script>
const label=document.querySelector('#result');
label.textContent='封面';
document.querySelector('#next').onclick=()=>{label.textContent='第二页'};
</script><div style="height:3000px"></div>"""
TEST = 'Work/单文件_确认阅读.html'
OTHER = 'Work/普通网页.html'


def run(srv, source, browser):
    page = browser.new_page(viewport={'width': 1330, 'height': 860}, locale='zh-CN')
    page.set_default_timeout(6500)
    errors, opens, responses = [], [], []

    def guard(route):
        req = route.request
        target = urlsplit(req.url)
        if target.netloc != srv.host:
            errors.append('outgoing')
            return route.abort()
        if target.path == '/interactive-open':
            opens.append(req.post_data_json['path'])
        return route.continue_()

    def collect(response):
        if urlsplit(response.url).path.startswith('/interactive/'):
            responses.append(response.status)

    page.on('response', collect)
    page.on('pageerror', lambda e: errors.append(type(e).__name__))
    page.route('**/*', guard)
    page.goto(srv.boot)
    page.wait_for_load_state('networkidle')
    view = page.locator('#interactiveView')
    trust = page.locator('#interactiveTrust')
    entry = page.locator('#actions [data-act="interactive"]')
    frame = page.locator('#interactiveView iframe')
    interactive = page.frame_locator('#interactiveView iframe')
    static = page.frame_locator('#body iframe')

    def check_static():
        expect(static.locator('#result')).to_have_text('尚未运行')
        expect(static.locator('script')).to_have_count(0)
        expect(view).to_be_hidden()
        expect(trust).to_be_hidden()
        expect(frame).to_have_count(0)

    def open_page(path):
        before = len(opens)
        page.locator('.row[data-path="' + path + '"] .title').first.click()
        page.wait_for_function('path=>manual && note?.path===path && !!note.rev', arg=path)
        check_static()
        expect(entry).to_be_visible()
        expect(page.locator('#home')).to_be_in_viewport()
        # Check that the sidebar is usable even when this version is trusted.
        page.locator('#filters [data-kind="html"]').click(trial=True)
        assert len(opens) == before

    def interact(number):
        expect(view).to_be_visible()
        expect(trust).to_be_hidden()
        expect(interactive.locator('#result')).to_have_text('封面')
        expect(frame).to_have_attribute('sandbox', 'allow-scripts')
        assert frame.evaluate('el=>el.contentDocument===null')
        interactive.locator('#next').click()
        expect(interactive.locator('#result')).to_have_text('第二页')
        assert opens == [TEST] * number and responses == [200] * number

    def leave():
        page.locator('#interactiveExit').click()
        check_static()

    def remember(number):
        entry.click()
        expect(trust).to_be_visible()
        page.locator('#interactiveRemember').check()
        page.locator('#interactiveStart').click()
        interact(number)

    open_page(TEST)
    static.locator('body').evaluate('b=>b.ownerDocument.scrollingElement.scrollTop=380')
    entry.click()
    expect(trust).to_be_visible()
    expect(page.locator('#interactiveName')).to_have_text(Path(TEST).name)
    page.locator('#interactiveCancel').click()
    assert not responses and not opens
    remember(1)
    leave()
    assert static.locator('body').evaluate('b=>b.ownerDocument.scrollingElement.scrollTop') == 380
    print('PASS static default, cancel, consent, navigation, isolated DOM and scroll')

    open_page(OTHER)
    entry.click()
    expect(trust).to_be_visible()
    page.locator('#interactiveCancel').click()
    open_page(TEST)
    page.reload()
    page.wait_for_load_state('networkidle')
    check_static()
    assert opens == [TEST] and responses == [200]
    entry.click()
    interact(2)
    page.locator('#interactiveForget').click()
    check_static()
    remember(3)
    leave()
    print('PASS distinct paths, remembered version still needs a click, revocation')

    old_rev = page.evaluate('note.rev')
    source.write_text(PAGE.replace('封面', '修订封面'), encoding='utf-8')
    entry.click()
    expect(page.locator('#notice')).to_contain_text('文件已变化')
    assert responses == [200] * 3
    page.locator('#notice [data-act=reload]').click()
    page.wait_for_function('old=>!!note?.rev && note.rev!==old', arg=old_rev)
    check_static()
    entry.click()
    expect(trust).to_be_visible()
    page.locator('#interactiveCancel').click()
    print('PASS changed file refused, re-confirmation required')

    page.set_viewport_size({'width': 390, 'height': 760})
    page.wait_for_timeout(400)
    if not entry.is_visible():
        page.locator('#headerMore').click()
        page.locator('#headerMenu').get_by_text('交互阅读', exact=True).click()
    else:
        entry.click()
    expect(trust).to_be_visible()
    assert trust.evaluate('d=>d.scrollWidth<=d.clientWidth+1')
    page.locator('#interactiveStart').click()
    expect(interactive.locator('#result')).to_have_text('修订封面')
    assert view.evaluate('d=>d.scrollWidth<=d.clientWidth+1')
    leave()
    assert not errors, errors
    print('PASS narrow viewport, new version, no external requests or page errors')
    page.close()


def main():
    with TemporaryDirectory() as directory, sync_playwright() as pw:
        root = Path(directory) / 'vault'
        source = root / TEST
        source.parent.mkdir(parents=True)
        source.write_text(PAGE, encoding='utf-8')
        (root / OTHER).write_text(PAGE, encoding='utf-8')
        service = server.Local(server.Storage(root, Path(directory) / 'backup'), 0)
        worker = Thread(target=service.serve_forever, daemon=True)
        worker.start()
        try:
            assert service.index.ready.wait(6)
            with pw.chromium.launch(headless=True) as browser:
                run(service, source, browser)
        finally:
            service.shutdown()
            worker.join(2)
            service.server_close()


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        # A full browser traceback could expose a temporary session URL.
        frames = traceback.extract_tb(exc.__traceback__)
        print('FAIL', type(exc).__name__, [f.lineno for f in frames if f.filename == __file__])
        sys.exit(1)
