"""End-to-end phone test with synthetic books, disposable TLS and a clean WebKit.

Default uses only loopback. --own-tailscale additionally exercises the Mac's
private address with a short-lived TCP forward. No certificate is requested
from Tailscale. Only this machine's address can reach the disposable TLS server.
"""
import argparse
import contextlib
import http.client
import io
import ipaddress
import os
import secrets
import select
import shutil
import signal
import socket
import socketserver
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_ui import (BROWSERS, SHOTS, CheckFailure, check_browser_state, cleared,
                      confirm, expect, new_page, open_book, pair, publish, report,
                      require, search, sync_playwright, verify_scope)
from test_rehearsal import fingerprint
from rehearsal import Rehearsal
import private_link as link

sys.path.insert(0, str(SHOTS / 'test-libs'))
from PIL import Image
import zxingcpp


def decode(selector):
    image = Image.open(io.BytesIO(selector.screenshot(animations='disabled')))
    code = zxingcpp.read_barcode(image)
    require(code is not None, '屏幕二维码无法解码')
    return code.text


def self_check():
    status = link.read_json('status', '--json')
    net = link.inspect_status(status)
    me = status['Self']
    link.verify_device(link.Device('', '', net.local, me['UserID'], me['ID']))
    for kind in ('serve','funnel'):
        require(link.idle(link.read_json(kind,'status','--json')), '已有转发，未执行私网转发测试')
    return next(ip for ip in net.local if ipaddress.ip_address(ip).version == 4)


class TestRelay(socketserver.BaseRequestHandler):
    """Preserve sender metadata while terminating the short-lived test TLS."""
    def handle(self):
        self.request.settimeout(5)
        ip, backend = self.server.source, self.server.target
        try:
            if self.server.actual:
                # Read exactly to the first CRLF without buffering any TLS bytes.
                with self.request.makefile('rb', buffering=0) as header:
                    line = header.readline(109)
                fields = line.strip().split()
                if (not line.endswith(b'\r\n') or len(fields) != 6 or
                        fields[:4] != [b'PROXY',b'TCP4',ip.encode(),ip.encode()] or
                        fields[5] != str(self.server.server_address[1]).encode() or
                        not fields[4].isdigit() or not 0 < int(fields[4]) <= 65535):
                    return
                source_port = int(fields[4])
            else:
                source_port = self.client_address[1]
            with socket.create_connection(('127.0.0.1',backend),timeout=4) as receiver:
                # Serve writes PROXY to the backend before the negotiated TLS
                # connection yields HTTP. Early EOF must also abort the probe.
                receiver.sendall(f'PROXY TCP4 {ip} {ip} {source_port} {backend}\r\n'.encode())
                if select.select([receiver],[],[],.05)[0]:
                    return
                with self.server.ctx.wrap_socket(self.request,server_side=True) as client:
                    while True:
                        ready = [client] if client.pending() else select.select([client,receiver],[],[],6)[0]
                        if not ready:
                            return
                        for src in ready:
                            data = src.recv(65536)
                            if not data:
                                return
                            (client if src is receiver else receiver).sendall(data)
        except OSError:
            pass  # Closed browser connection or an intentionally rejected TLS handshake.


@contextlib.contextmanager
def temporary_tls(ip, target, actual, *, bridge=False):
    with tempfile.TemporaryDirectory(prefix='session-',dir=SHOTS) as path:
        key, cert = str(Path(path)/'key.pem'), str(Path(path)/'cert.pem')
        subprocess.run([shutil.which('openssl'),'req','-x509','-newkey','rsa:2048','-nodes',
                        '-days','1','-subj','/CN=disposable.invalid','-addext','subjectAltName=IP:'+ip,
                        '-keyout',key,'-out',cert],check=True,timeout=8,
                       stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(cert,key)
        with socketserver.ThreadingTCPServer(('127.0.0.1',0),TestRelay) as server:
            server.source, server.actual, server.target, server.ctx = ip, actual, target, ctx
            server.daemon_threads = True
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                yield (server if bridge else server.server_address[1]),cert
            finally:
                server.shutdown()
                thread.join()


class SelfLink(link.PrivateLink):
    """Fixture only. Test the real HTTP, device selection UI, browser pairing and IPC.

    The device list and certificate issuer are simulated. Forwarding, if selected,
    must be an exclusive plain TCP mapping to the self-only test TLS server.
    """
    def __init__(self,target,ip,relay,actual,cert):
        super().__init__(target)
        self.ip, self.relay, self.actual = ip, relay, actual
        self.cert = cert
        self.found = False
        self.url = f'https://{ip}:{link.PORT if actual else relay}'
        self.sample = link.Device('sample','示例 iPhone',(ip,),12,'phone')

    def inspect(self):
        if self.active:
            return self.state()
        if not self.found:
            return dict(phase='waiting',qr=link.qr(link.APP_URL))
        return dict(phase='choose', domain='shelf.virtual.ts.net',
                    devices=[dict(id=self.sample.uid, name=self.sample.name)])

    def route_matches(self):
        config = link.read_json('serve','status','--json')
        return link.is_ours(config, self.relay, '')

    def open(self,uid,domain):
        require(uid == self.sample.uid and domain == 'shelf.virtual.ts.net','设备选择异常')
        if self.actual:
            require(self_check() == self.ip,'私网地址变化')
            self.process = subprocess.Popen(
                [link.CLI,'serve','--bg=false',f'--tcp={link.PORT}','--proxy-protocol=1',
                 f'tcp://127.0.0.1:{self.relay}'],
                env=dict(os.environ, TAILSCALE_BE_CLI="1"),
                stderr=subprocess.DEVNULL,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL)
            try:
                deadline = time.monotonic()+5
                while time.monotonic() < deadline and self.process.poll() is None:
                    if self.route_matches():
                        break
                    time.sleep(.18)
                else:
                    raise link.NotReady('failed')
            except Exception:
                self.close()
                raise
        grant = dict(grant=secrets.token_hex(16),sources=[self.ip],destinations=[self.ip],
                     host=urlsplit(self.url).netloc)
        self.active = dict(link=grant,url=self.url,device=self.sample)
        self.next_check = time.monotonic()+2
        return grant

    def tls_ready(self,current):
        return link.check_https(self.ip,self.ip,urlsplit(self.url).port,cafile=self.cert)

    def valid(self,current):
        return not self.actual or (self.process and self.process.poll() is None and self.route_matches())

    def close(self,reason=''):
        self.reason, self.active = reason, None
        proc, self.process = self.process, None
        if proc and proc.poll() is None:
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=4)


def request(url, cert, path='/', token='', data=None, extra=None):
    u = urlsplit(url)
    ctx = ssl.create_default_context(cafile=cert)
    with contextlib.closing(http.client.HTTPSConnection(u.hostname,u.port,context=ctx,timeout=5)) as conn:
        headers = {'Origin':url, 'Content-Type':'application/json','Cookie':token, **(extra or {})}
        conn.request('GET' if data is None else 'POST', path, body=data,headers=headers)
        res = conn.getresponse()
        require('no-store' in res.getheader('Cache-Control',''), '缺少禁止缓存声明')
        return res.status, res.read()


def exercise(app,ts,cert,webkit,admin_browser,next_device):
    violations = set()
    admin = new_page(admin_browser,app.admin_url,(1350,960),violations)
    admin.locator('#code').fill(app.code)
    admin.locator('#login').click()
    expect(admin.locator('#desk')).to_be_visible()
    expect(admin.locator('#status')).to_have_text('仅本机')
    expect(admin.locator('#readerLink')).to_contain_text('这台 Mac')
    publish(admin)
    expect(admin.locator('#published')).to_contain_text('4 份')
    admin.locator('#phoneStart').click()
    expect(admin.locator('#phonePanel details')).to_be_visible()
    admin.locator('#phonePanel summary').click()
    require(decode(admin.locator('.appQR')) == link.APP_URL,'安装二维码指向异常')
    admin.screenshot(path=SHOTS/'phone-setup.png')
    ts.found = True
    expect(admin.locator('#phoneDevice')).to_be_visible(timeout=14000)
    expect(admin.locator('#phonePanel .disclosure')).to_contain_text('公开证书日志')
    expect(admin.locator('#phonePanel code')).to_have_text('shelf.virtual.ts.net')
    admin.screenshot(path=SHOTS/'phone-choice.png')
    admin.locator('#phoneOpen').click()
    expect(admin.locator('#phoneUrl')).to_be_visible(timeout=18000)
    url = decode(admin.locator('.shelfQR'))
    require(url == ts.url == admin.locator('#phoneUrl').input_value(),'手机二维码、实际地址不一致')
    require(url.startswith('https://') and not urlsplit(url).query and not urlsplit(url).fragment,
            '手机地址不应携带配对信息')
    report('识别两种屏幕二维码，自动发现模拟设备，核对域名提示和独立的 HTTPS 手机入口')
    try:
        request(url,None)
    except ssl.SSLCertVerificationError:
        pass
    else:
        raise CheckFailure('未信任的测试证书被错误接受')
    try:
        link.check_https(ts.ip,'different.invalid',urlsplit(url).port,cafile=cert)
    except ssl.SSLCertVerificationError:
        pass
    else:
        raise CheckFailure('证书域名不符时应拒绝')
    code, html = request(url,cert)
    require(code == 200 and '轻阅'.encode() in html,'TLS 通道未打开')
    require(request(url,cert,'/api/library',data=b'{"q":""}')[0] == 401,'未配对读取书架')
    require(request(url,cert,'/admin.js')[0] == 401,'管理资源可达')
    report('严格 TLS 校验通过，拒绝不受信任和域名不符的证书，未配对无法读取书架及管理资源')

    ctx = webkit.new_context(**next_device,locale='zh-CN',accept_downloads=False,
                             ignore_https_errors=True)
    # This context trusts the disposable certificate solely on the exact test
    # endpoint. No changes are made to the system trust store or actual Safari.
    def restricted(route):
        dest = urlsplit(route.request.url)
        if (dest.scheme,dest.netloc) != ('https',urlsplit(url).netloc) or dest.query:
            violations.add('非本测试服务请求或网址含检索参数')
            route.abort()
        else:
            route.continue_()
    ctx.route('**/*',restricted)
    ctx.route_web_socket('**/*',lambda ws:ws.close())
    ctx.set_default_timeout(11000)
    phone = ctx.new_page()
    phone.on('pageerror',lambda e:violations.add('WebKit 脚本错误'))
    phone.goto(url)
    expect(phone.locator('.eyebrow')).to_contain_text('手机私网')
    expect(phone.locator('#deviceName')).to_be_visible()
    phone.screenshot(path=SHOTS/'webkit-entry.png',scale='css')
    pair(admin,phone,'试读设备')
    expect(admin.locator('#devices .channel')).to_have_text('手机私网')
    expect(phone.locator('#books .book')).to_have_count(4)
    verify_scope(phone.locator('#library'))
    check_browser_state(phone)
    require(phone.evaluate('window.isSecureContext && document.documentElement.scrollWidth <= innerWidth'),
            '手机布局或安全上下文异常')
    phone.screenshot(path=SHOTS/'webkit-shelf.png',scale='css')
    report('iPhone 15 视口 WebKit 核对两端数字、批准配对，四份已发布资料可见，安全 Cookie 正常')
    search(phone,'铜铃日记',0)
    search(phone,'退潮线',1)
    open_book(phone,'md')
    expect(phone.locator('#content mark').first).to_be_visible()
    phone.locator('#chapter').select_option('3')
    phone.locator('#save').click()
    expect(phone.locator('#toast')).to_contain_text('已记住续读位置')
    phone.reload()
    expect(phone.locator('#resume')).to_have_count(0)
    open_book(phone,'md')
    expect(phone.locator('#chapter')).to_have_value('3')
    phone.screenshot(path=SHOTS/'webkit-reading.png',scale='css')
    phone.locator('#back').click()
    open_book(phone,'html')
    expect(phone.locator('#content')).to_contain_text('北极星')
    phone.locator('#back').click()
    open_book(phone,'gallery')
    for i in (1,2):
        if i==2:
            phone.locator('#next').click()
        expect(phone.locator('#counter')).to_contain_text(str(i)+' / 2')
        require(phone.locator('#content img').evaluate('async x=>{await x.decode();return x.naturalWidth>0}'),
                '图片解码失败')
    path = phone.locator('#content img').get_attribute('src')
    ck = next(c for c in ctx.cookies() if c['name']=='__Host-qy-phone')
    token = ck['name']+'='+ck['value']
    require(request(url,cert,path,token)[0]==200,'已配对图片不可读')
    require(request(url,cert,path)[0]==401,'未配对图片可读')
    phone.screenshot(path=SHOTS/'webkit-gallery.png',scale='css')
    report('搜索、未授权内容隔离、划线、刷新续读、静态 HTML、图集翻页和图片授权通过')
    ctx.set_offline(True)
    cleared(phone,'offline',16000)
    ctx.set_offline(False)
    expect(phone.locator('#reader[data-kind="gallery"]')).to_be_visible(timeout=16000)
    expect(phone.locator('#counter')).to_have_text('2 / 2')
    expect(phone.locator('#content img')).to_have_attribute('src',path)
    report('模拟切换网络。离线时清屏，重连重新验权后仍在刚才的第二张图')
    phone.locator('#back').click()
    with phone.expect_response(lambda r:urlsplit(r.url).path=='/api/book') as book:
        open_book(phone,'pdf')
    pdf = book.value.json()['book']['media'][0]['url']
    require(request(url,cert,pdf,token,extra={'Range':'bytes=0-3'}) == (206,b'%PDF'),'PDF 分段异常')
    page_urls = []
    for i in (1,2):
        if i == 2:
            phone.get_by_role('button', name='下一页').click()
        expect(phone.locator('#counter')).to_have_text(f'{i} / 2')
        image = phone.locator('#content img')
        page_urls.append(image.get_attribute('src'))
        require(image.evaluate('async el=>{await el.decode();return el.naturalWidth===1200 && el.naturalHeight===1650}'),
                '折页图片加载失败')
        shot = image.screenshot(animations='disabled')
        rendered = Image.open(io.BytesIO(shot)).convert('RGB')
        require(rendered.convert('L').getextrema()[0] < 110,'手机 PDF 页面没有显示内容')
        phone.screenshot(path=SHOTS/f'webkit-pdf-{i}.png',scale='css')
    require(page_urls[0] != page_urls[1], 'PDF 没有切换到第二页')
    phone.locator('#save').click()
    expect(phone.locator('#toast')).to_contain_text('已记住续读位置')
    phone.reload()
    open_book(phone,'pdf')
    expect(phone.locator('#counter')).to_have_text('2 / 2')
    expect(phone.locator('#content img')).to_have_attribute('src',page_urls[-1])
    report('两页 PDF 逐页解码、屏幕非空、翻页和第二页续读，HTTPS 原件分段读取正常')
    phone.locator('#back').click()
    open_book(phone,'html')
    before = time.monotonic()
    confirm(admin,admin.locator('#devices .revoke'))
    cleared(phone,'revoked',20000)
    require(all(request(url,cert,asset,token)[0]==401 for asset in (path,pdf,*page_urls)),
            '已撤销的会话仍能读取媒体')
    report(f'撤销后 {time.monotonic()-before:.2f} 秒清屏，旧图片和 PDF 授权失效')
    pair(admin,phone,'试读设备')
    expect(phone.locator('#books .book')).to_have_count(4)
    admin.locator('#phoneClose').click()
    expect(admin.locator('#phoneStart')).to_be_visible()
    expect(admin.locator('#devices .device')).to_have_count(0)
    expect(admin.locator('#published')).to_contain_text('4 份')
    cleared(phone,'offline',25000)
    require(not violations,'，'.join(sorted(violations)))
    ctx.close()
    report('手机入口关闭，手机配对清除，Mac 保留已发布的书架。无跨站访问或脚本异常')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--own-tailscale',action='store_true')
    actual = parser.parse_args().own_tailscale
    os.umask(0o077)
    ip = self_check() if actual else '127.0.0.1'
    print('4B · '+('本机 Tailscale 地址自回连' if actual else '本机回环')+
          ' · 模拟 iOS 身份 · 临时 TLS 证书', flush=True)
    expect.set_options(timeout=10000)
    with Rehearsal() as app, sync_playwright() as pw:
        before=fingerprint(app.catalog.root)
        next_device = pw.devices['iPhone 15']
        with temporary_tls(ip,app.phone.target,actual) as (port,cert):
            require(port != 17839 and app.phone.target != 17839,'隔离端口异常')
            app.phone = SelfLink(app.phone.target,ip,port,actual,cert)
            desktop = pw.chromium.launch(executable_path=BROWSERS['comet'],headless=True,
                args=['--disable-background-networking','--no-first-run','--no-proxy-server',
                      '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE *.localhost'])
            webkit = pw.webkit.launch()
            try:
                print(f'Comet {desktop.version} · WebKit {webkit.version}',flush=True)
                exercise(app, app.phone,cert,webkit,desktop,next_device)
            finally:
                with app.lock:
                    app.close_phone()
                webkit.close()
                desktop.close()
                if actual:
                    require(self_check()==ip,'转发未恢复或私网状态变化')
                    report('真实 Tailscale 前台转发已退出，Serve 和 Funnel 均无配置')
        require(before==fingerprint(app.catalog.root),'源样本被改动')
        require(not Path(cert).exists(),'测试证书未移除')
        report('虚拟源文件内容和修改时间未变，临时证书及密钥已移除')


if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        frames = [str(f.lineno) for f in traceback.extract_tb(exc.__traceback__) if f.filename==__file__]
        print('FAIL',type(exc).__name__,'check_private.py',' → '.join(frames),flush=True)
        if isinstance(exc,CheckFailure):
            print(str(exc),flush=True)
        sys.exit(1)
