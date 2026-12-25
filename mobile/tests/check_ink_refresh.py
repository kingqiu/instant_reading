"""Run with Playwright and Chrome. Only the isolated two-phone fixture is reachable."""
from pathlib import Path
import os
import sys
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0,str(Path(__file__).resolve().parent))
from check_ui import BROWSERS
from test_dual_reading import Pair
from test_rehearsal import fingerprint


def check(page, pair):
    errors=[]
    types={'/':'text/html; charset=utf-8','/reader.css':'text/css','/reader.js':'text/javascript',
           '/ink.js':'text/javascript','/offline.js':'text/javascript','/lake.svg':'image/svg+xml'}
    def serve(route):
        request=route.request
        url=urlsplit(request.url)
        if url.netloc=='reader.invalid' and not url.query:
            if request.method=='GET' and url.path in types:
                return route.fulfill(content_type=types[url.path],body=pair.android.request(url.path))
            if request.method=='POST' and url.path in ('/api/status','/api/library','/api/book','/api/ink'):
                return route.fulfill(json=pair.android.request(url.path,request.post_data_json))
        errors.append('unexpected request')
        route.abort()
    page.route('**/*',serve)
    page.on('pageerror',lambda exc:errors.append(exc.name))
    # Hold actual list responses across a second heartbeat without relying on wall time.
    page.add_init_script("""{
      const send=window.fetch.bind(window);
      window.reads=[];
      window.fetch=async (url,opts)=>{
        const response=await send(url,opts);
        if(url==='/api/ink' && JSON.parse(opts.body).op==='list')
          await new Promise(done=>reads.push(done));
        return response;
      };
    }""")
    page.goto('https://reader.invalid/')
    page.locator('#books .book').first.click()
    lines=page.locator('article .inkLine')
    expect(lines).to_have_count(3,timeout=3000)
    expect(lines.first).to_have_css('text-decoration-line','underline')
    print('PASS existing lines with first book response')

    pair.create('渔船')
    page.evaluate('()=>check()')
    page.wait_for_function('reads.length===1',timeout=3000)
    page.evaluate('()=>check()')
    page.evaluate('reads.shift()()')
    expect(lines).to_have_count(4,timeout=3000)
    print('PASS a second status check does not discard the pending update')

    page.evaluate('()=>check()')
    page.wait_for_function('reads.length===1',timeout=3000)
    pair.grant(False,pair.row['id'])
    page.evaluate('()=>check()')
    expect(lines).to_have_count(0)
    page.evaluate('reads.shift()()')
    page.evaluate('()=>check()')
    expect(lines).to_have_count(0)
    expect(page.locator('#shortTitle')).to_have_text('岩岸')
    assert len(pair.ink()['lines'])==4 and fingerprint(pair.v)==pair.starting and not errors
    print('PASS a late reply cannot repaint after permission is withdrawn')


if __name__=='__main__':
    os.umask(0o077)
    pair=Pair()
    try:
        pair.prepare()
        for phrase in ('潮水','清晨','傍晚'):
            pair.create(phrase)
        pair.two()
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=BROWSERS['chrome'],headless=True,
                args=['--disable-background-networking','--host-resolver-rules=MAP * ~NOTFOUND'])
            try:
                check(browser.new_page(viewport={'width':360,'height':720},has_touch=True),pair)
            finally:
                browser.close()
    finally:
        pair.close()
