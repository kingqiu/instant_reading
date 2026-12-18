from pathlib import Path
import base64,sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from htmlpreview import preview,plain_text,links
from playwright.sync_api import sync_playwright
one = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='
contents = ('''<!doctype html><html lang="zh-CN"><head>
<title>标题</title>
<base href="https://no.example/"><meta http-equiv="refresh" content="0;url=https://no.example">
<style>@import url('https://no.example/style.css');h1 { color: rgb(10, 100, 10); }
.b {background-image:url(b.png)}.c {background: url(https://no.example/asset)}</style>
<style>
html { scroll-behavior: smooth; }
.stats { --reader-behavior: grid; display: var(--reader-behavior); grid-template-columns: repeat(4,1fr) }
@media (max-width: 440px) { .stats { grid-template-columns: repeat(2,1fr) } }
</style>
<style>.blocked { BeHaViOr /**/: url(b.png) }</style>
<style>.blocked { -ms-behavior: url(b.png) }</style>
<style>.blocked { -moz-binding: url(b.png) }</style>
<style>.blocked { width: expression(1) }</style>
<script>window.attack = 1</script></head><body onload="window.attack=2">
<aside class="stats" style="overscroll-behavior: contain; transition-behavior: allow-discrete; padding: 9px">
<span>一</span><span>二</span><span>三</span><span>四</span></aside>
<h1>原文</h1><p hidden>隐藏信息</p><div style="display:none">隐藏的面板</div>
<a href="../local%20folder/test.md#标题"><b>内部链接</b></a><a href="#section">到小节</a>
<a href="https://no.example/attack">外部链接</a><a href="javascript:alert(1)">攻击</a>
<a href="other.pdf"><img src="one.png" alt="另一个附件"></a>
<img src="//no.example/1.jpg" onerror="alert(3)">
<img src="data:image/png;base64,''' +one+ '''">
<svg viewBox="0 0 80 24"><circle cx="10" cy="12" r="8" fill="#123456" onmouseover="alert(3)"/><foreignObject><script>alert(1)</script></foreignObject></svg><img data-src="one.png"><div class="b c">照片</div>
<iframe srcdoc="2"></iframe><form action="https://no.example"><button>请求</button></form>
<section id="section">内容 &amp; 文本</section></body></html>''').encode()
def url_for(value,is_image):
    assert value in ('b.png','one.png') and is_image
    return '/asset/'+value
page=preview(contents,url_for)
assert b'.blocked' not in page
assert b'transition-behavior: allow-discrete' in page
assert all(x not in page for x in (b'<script',b'javascript:',b'<base',b'<form',b'no.example',b'<iframe',b'onerror=',b'onload='))
assert links(contents)==[('内部链接','../local%20folder/test.md#标题'),('另一个附件','other.pdf')]
assert '隐藏的面板' in plain_text(contents) and 'window.attack' not in plain_text(contents)
assert '静态正文' in preview(b'<div id="app"></div><script>123</script>',url_for,text_only=True).decode()
assert '中文' == plain_text('<meta charset="gbk"><p>中文</p>'.encode('gbk'))
with sync_playwright() as pw:
    b=pw.chromium.launch(headless=True)
    t=b.new_page()
    origin='http://127.0.0.1:8105'
    paths=[]
    def intercept(route):
        u=route.request.url
        paths.append(u)
        if u==origin+'/':
            route.fulfill(status=200,body='<iframe width="600" height="500" sandbox src="/preview"></iframe>',content_type='text/html')
        elif u.startswith(origin+'/preview'):
            route.fulfill(status=200,body=page if u==origin+'/preview' else preview(contents, url_for,text_only=True),
                        content_type='text/html; charset=utf-8',headers={'Content-Security-Policy':f"default-src 'none'; script-src 'none'; style-src 'unsafe-inline'; img-src data: {origin}; base-uri 'none'; form-action 'none'; frame-ancestors 'self'; sandbox"})
        elif u.startswith(origin+'/asset/'):
            route.fulfill(body=base64.b64decode(one),content_type='image/png')
        else:route.abort()
    t.route('**/*',intercept)
    t.goto(origin+'/')
    f=t.frame_locator('iframe')
    assert f.locator('h1').inner_text()=='原文'
    assert f.locator('h1').evaluate('(x)=>getComputedStyle(x).color')=='rgb(10, 100, 10)'
    assert f.locator('html').evaluate('e=>getComputedStyle(e).scrollBehavior')=='smooth'
    stats=f.locator('.stats')
    assert stats.evaluate('e=>getComputedStyle(e).overscrollBehavior')=='contain'
    assert stats.evaluate('e=>getComputedStyle(e).paddingTop')=='9px'
    for width, columns in ((600,4),(390,2),(600,4)):
        t.locator('iframe').evaluate('(e,w)=>e.width=w',width)
        assert stats.evaluate('e=>getComputedStyle(e).gridTemplateColumns.split(" ").length')==columns
    t.wait_for_timeout(250)
    print('path count', len(paths))
    assert all(u.startswith(origin+'/') for u in paths)
    assert f.locator('img[src]').evaluate_all('(all)=>all.map(x=>x.naturalWidth)')==[1,1,1]
    assert f.locator('svg circle').evaluate('(c)=>c.getBBox().width')==16
    assert not f.locator('svg foreignObject').count()
    t.locator('iframe').evaluate('(f)=>f.src="/preview?plain=1"')
    assert '隐藏的面板' in f.locator('pre').inner_text()
    b.close()
print('HTML and text preview checks passed')
