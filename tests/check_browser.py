"""Isolated realistic browser restarts. Never print URLs carrying an access credential."""
from test_resident import account, running, wait_ready, app, here, server
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright, expect, TimeoutError
import hashlib,sys,time,traceback,re
def short_error(kind,e,tb):
    print('FAIL',kind.__name__,[f.lineno for f in traceback.extract_tb(tb) if Path(f.filename)==Path(__file__)])
sys.excepthook=short_error
def launch(pw,profile,comet):
    options={'executable_path':'/Applications/Comet.app/Contents/MacOS/Comet','no_viewport':True,'args':['--window-size=1360,850']} if comet else {'channel':'chrome','viewport':{'width':1360,'height':850}}
    ctx=pw.chromium.launch_persistent_context(str(profile),headless=True,service_workers='block',locale='zh-CN',**options)
    if comet:
        # The first tab in a fresh Comet profile may reload once when its shell initializes.
        warm=ctx.new_page()
        warm.route('**/*',lambda route:route.fulfill(content_type='text/html',body='<!doctype html><title>Local</title>'))
        warm.goto('http://127.0.0.1:40088/')
        try:warm.wait_for_event('domcontentloaded',timeout=2300)
        except TimeoutError:pass
        warm.close()
    return ctx

def new(ctx,origin,errors,requests):
    p=ctx.new_page()
    p.set_default_timeout(9000)
    p.on('pageerror',lambda err:errors.append(re.sub(r'[A-Za-z0-9_-]{32,}','[redacted]',str(err.stack or err))[:340]))
    def check(r):
        req=r.request
        u=urlsplit(req.url)
        if u.scheme in ('data','blob'):return r.continue_()
        if u.netloc!=urlsplit(origin).netloc or u.scheme!='http':
            errors.append('unrelated');return r.abort()
        requests.append((req.method,u.path))
        if req.method=='POST' and u.path=='/stars':
            # Startup reads star status. No connection, import, change or withdrawal is expected here.
            if u.query or req.post_data_json!={'action':'status'}:
                errors.append('unexpected star operation');return r.abort()
            return r.continue_()
        if req.method=='POST' and u.path not in ('/hello','/status','/read','/annotations','/resolve','/search','/visibility','/bye'):
            errors.append('unplanned '+u.path);return r.abort()
        return r.continue_()
    p.route('**/*',check)
    return p

def ready(p):
    expect(p.locator('#live')).to_have_text('已连接',timeout=14000)
    expect(p.locator('#rows .row').first).to_be_visible(timeout=12000)
    expect(p.locator('#body p').first).to_be_visible(timeout=10000)
    assert not urlsplit(p.url).fragment
    assert not p.evaluate("""() => Object.values(localStorage).some(x=>x.includes(sessionStorage.getItem("session")))""")

def test(pw,comet):
    errors=[];requests=[]
    with account() as (root,state):
        note=root/'测试笔记.md'
        old=hashlib.sha256(note.read_bytes()).digest()
        profile=root.parent/'isolated-profile'
        ctx=launch(pw,profile,comet)
        print('Reader',app.name,'Comet' if comet else 'Chrome',ctx.browser.version)
        with running() as srv:
            origin=srv.origin
            port=srv.server_port
            p=new(ctx,origin,errors,requests)
            p.goto(origin)
            expect(p.locator('#rows')).to_contain_text('打开轻阅')
            assert not p.locator('#rows .row').count()
            assert not any(v[1] in ('/search','/read','/stars') for v in requests)
            p.close()
            p=new(ctx,origin,errors,requests)
            p.goto(srv.boot)
            expect(p.locator('#live')).to_have_text('等待笔记库')
            assert not p.locator('#rows .row').count()
            (root/'.obsidian').mkdir()
            ready(p)
            assert ('POST','/stars') in requests
            p.locator('#menu').click()
            expect(p.locator('#residentInfo')).to_contain_text('随本机账户登录启动')
            expect(p.locator('#exit')).to_have_text('暂时停止服务')
            p.keyboard.press('Escape')
            assert p.evaluate("""async()=>{const db=await new Promise((resolve,reject)=>{const r=indexedDB.open('qingyue-browser');r.onsuccess=()=>resolve(r.result);r.onerror=reject});
            const s=db.transaction('keys','readonly').objectStore('keys');
            const k=await new Promise((resolve,reject)=>{const r=s.get('reader');r.onsuccess=()=>resolve(r.result);r.onerror=reject});db.close();return !k.extractable&&k.usages.length===1&&k.usages[0]==='sign'}""")
            print('PASS unpaired browser sees no vault data, launcher grants access, deferred vault auto-loads, non-extractable browser credential, clean address')
            ctx.close()
            srv.last_use=time.monotonic()-86400
            time.sleep(.15)
            assert not srv._BaseServer__is_shut_down.is_set()
            print('PASS all browser windows closed and simulated 24h of inactivity without server exit')
        ctx=launch(pw,profile,comet)
        with running(port) as srv:
            wait_ready(srv)
            p=new(ctx,origin,errors,requests)
            p.goto(origin)
            ready(p)
            assert ('GET','/challenge') in requests
            expect(p.locator('#total')).to_have_text('1')
            p.locator('[data-act=edit]').click()
            p.locator('#text').fill('不应丢失这份未保存的草稿')
            print('PASS fresh browser process and restarted test server: clean URL without launcher reopens the vault')
        with running(port) as srv:
            wait_ready(srv)
            count=requests.count(('GET','/challenge'))
            p.evaluate('()=>check()')
            p.wait_for_function("() => document.getElementById('live').textContent==='已连接' && !checking")
            assert requests.count(('GET','/challenge'))>count
            expect(p.locator('#text')).to_have_value('不应丢失这份未保存的草稿')
            p.on('dialog',lambda dlg:dlg.accept())
            p.locator('[data-act=cancel]').click()
            p.reload();ready(p)
            print('PASS live tab reconnects after restart while editing, preserves the draft and never sends a save')
            p.locator('#menu').click()
            p.locator('#exit').click()
            expect(p.locator('body')).to_contain_text('轻阅已停止')
            assert srv._BaseServer__is_shut_down.wait(3)
            print('PASS manual stop')
        ctx.close()
        assert hashlib.sha256(note.read_bytes()).digest()==old
        if errors:print('Unexpected events',len(errors))
        assert not errors
        print('PASS no accidental edits, non-local requests or JS errors')
if __name__=='__main__':
    with sync_playwright() as pw:test(pw,'--comet' in sys.argv)
