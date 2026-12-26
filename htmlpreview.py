"""Read local HTML as static content. The host also enforces CSP and a sandbox."""
from __future__ import annotations

import html
import json
from html.parser import HTMLParser
import re
from typing import Callable
from urllib.parse import unquote, urlsplit

_CHARSET = re.compile(br'<meta\s[^>]*?charset\s*=\s*["\']?([\w-]+)', re.I)
_RASTER = re.compile(r"data:image/(?:png|jpeg|jpg|gif|webp|avif|bmp);base64,[a-zA-Z0-9+/=\s]+", re.I)
_DOC = re.compile(r"\.(?:md|html?|pdf|png|jpe?g|gif|webp|avif|bmp|svg|hei[cf]|tiff?)$", re.I)
_BLOCK = set("""address article aside blockquote caption dd div dl dt figcaption figure footer
    h1 h2 h3 h4 h5 h6 header hr li main nav ol p pre section summary table tr ul br""".split())
_VOID = {"br", "hr", "col", "wbr", "img"}
_ALLOWED = _BLOCK | _VOID | set("""a abbr b bdi bdo cite code colgroup data del details dfn em i
    ins kbd mark picture q rp rt ruby s samp small span strike strong sub sup tbody td tfoot th
    thead time u var""".split())
_SKIP = {"script", "template", "iframe", "object", "textarea", "title", "xmp", "noscript"}
_ATTR = set("""class id style lang dir title alt width height colspan rowspan scope align valign
    bgcolor border cellpadding cellspacing start open reversed hidden role aria-label""".split())
# Preserve ordinary illustrations and plots, without foreignObject, animations or href.
_SHAPES = set("""svg g defs path circle ellipse rect line polyline polygon text tspan
    lineargradient radialgradient stop clippath""".split())
_GEOMETRY = set("""viewbox preserveaspectratio x y x1 y1 x2 y2 cx cy r rx ry d points fill
    fill-rule fill-opacity stroke stroke-width stroke-linecap stroke-linejoin stroke-dasharray
    stroke-opacity transform opacity text-anchor font-size font-family font-weight dy dx offset
    stop-color stop-opacity gradientunits clip-path""".split())
_CSS_URL = re.compile(r"""url\s*\(\s*(?:"([^"]*)"|'([^']*)'|([^)]*))\s*\)""", re.I)
_CSS_IMPORT = re.compile(r"@import\b[^;]*;?", re.I)
_CSS_COMMENT = re.compile(r"/\*.*?\*/", re.S)
# A hyphen is part of a CSS identifier. A word boundary alone would also
# reject scroll-behavior, overscroll-behavior and custom properties.
_CSS_ACTIVE = re.compile(
    r"expression\s*\(|javascript:|(?<![\w-])(?:-moz-binding|(?:-ms-)?behavior)\s*:", re.I
)

_BASE_CSS = """
:root { color-scheme: light; }
body { margin: 0 auto; padding: clamp(16px, 3vw, 48px); background: #fffefa;
  color: #213933; font: 16px/1.85 system-ui, sans-serif; overflow-wrap: anywhere; }
img, video, svg { max-width: 100%; height: auto; }
pre { white-space: pre-wrap; overflow-wrap: anywhere; }
a { color: #196453; }
"""


# Plain articles only. Authored layouts, slide decks and scripted pages
# retain the original preview rules and their own styles.
_ARTICLE_CSS = """
:root { --qy-article:1; font-size:clamp(18px,2.1vw,20px); }
.reading-unit { white-space:nowrap; }
body { font:1rem/1.78 "Songti SC","STSong","Noto Serif CJK SC","Source Han Serif SC",serif;
  max-width:38rem; padding:clamp(20px,4vw,44px); line-break:strict; text-autospace:normal; }
:where(h1,h2,h3,h4,h5,h6) { font-weight:600; line-height:1.38; margin:1.45em 0 .45em; text-wrap:balance; }
h1 { font-size:1.8rem; } h2 { font-size:1.4rem; } h3 { font-size:1.2rem; }
h4,h5,h6 { font-size:1.05rem; }
:where(body,main,article) > :first-child { margin-top:0; }
p { margin:0 0 .9em; text-wrap:pretty; }
pre,code,kbd { text-autospace:no-autospace; }
blockquote { margin:1.15em 0; padding:.7em 1em; border-inline-start:2px solid #83ad9e;
  background:#f4f8f6; color:#364e44; font-weight:400; }
blockquote > :first-child { margin-top:0; } blockquote > :last-child { margin-bottom:0; }
code { font:.86em/1.55 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
  color:#244f46; background:#edf3f0; border-radius:4px; padding:.09em .28em; }
pre { font:.85em/1.6 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
  border:1px solid #e0e5e2; border-radius:8px; margin:1.15em 0; padding:.9em 1em;
  white-space:pre; overflow:auto; overflow-wrap:normal; tab-size:4; background:#f5f7f6; }
pre code { font:inherit; padding:0; color:inherit; background:none; }
ul,ol { margin-block:.85em; padding-inline-start:1.75em; }
li { padding-inline-start:.15em; } li+li { margin-top:.32em; }
li::marker { font-variant-numeric:tabular-nums; color:#48675b; }
li :is(ol,ul) { margin-block:.3em 0; padding-inline-start:1.4em; }
li p { margin-bottom:.45em; }
.reading-table { overflow:auto; margin:1.15em 0; }
table { border-collapse:collapse; min-width:100%; font:.85rem/1.6 system-ui,sans-serif;
  font-variant-numeric:tabular-nums; }
th,td { border:0; border-bottom:1px solid #e0e5e2; min-width:5em; padding:.57em .8em; vertical-align:top; }
th:not([align]) { text-align:start; }
th { background:#edf4f0; font-weight:600; border-bottom-color:#bed3c9; }
table .reading-number { text-align:right; } td.reading-number { white-space:nowrap; }
#match { background:#ffe387; color:inherit; }
figure { margin:1.65em 0 1.3em; text-align:center; }
figcaption { margin-top:8px; font:clamp(14px,.75rem,16px)/1.55 system-ui,sans-serif;
  color:#556860; text-align:center; text-wrap:balance; }
figure > :is(img,svg), :where(body,main,article,section) > :is(img,svg) {
  display:block; margin-inline:auto; }
@media(min-width:840px) {
  :where(body,main,article,section) > p:has(> img:only-child) { text-align:center; }
}
"""
_PLAIN_CSS = """
body > pre { font:inherit; text-autospace:normal; white-space:pre-wrap; overflow:visible;
  overflow-wrap:anywhere; text-wrap:pretty; margin:0; padding:0; border:none; background:none; }
"""


def _decode(raw: bytes) -> str:
    if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        return raw.decode('utf-16', errors='replace')
    found = _CHARSET.search(raw[:4096])
    encoding = found[1].lower() if found else b''
    codec = {b'gb2312': 'gb18030', b'gbk': 'gb18030', b'gb18030': 'gb18030',
             b'big5': 'big5', b'windows-1252': 'cp1252'}.get(encoding, 'utf-8-sig')
    try:
        return raw.decode(codec)
    except UnicodeDecodeError:
        return raw.decode('gb18030', errors='replace')


def _relative(value: str) -> bool:
    """Only a relative URL. The host resolves it against the source directory."""
    if not value:
        return False
    decoded = unquote(value).strip()
    if not decoded or decoded.startswith(('/', '#')) or '\\' in decoded or re.search(r'[\x00-\x1f]', decoded):
        return False
    try:
        parts = urlsplit(decoded)
    except ValueError:
        return False
    return bool(parts.path and not parts.scheme and not parts.netloc)


def _image(value: str, url_for: Callable[[str, bool], str]) -> str:
    value = value.strip()
    if _RASTER.fullmatch(value):
        return value
    if not _relative(value):
        return ''
    url = url_for(value, True)
    return url if url and url.startswith('/') and not url.startswith('//') else ''


def _css(value: str, url_for: Callable[[str, bool], str]) -> str:
    # Keep local styles, never import a stylesheet from the source document.
    def local_image(m):
        src = next(v for v in m.groups() if v is not None).strip()
        if re.fullmatch(r"#[\w.-]+", src):
            return 'url(' + src + ')'
        url = _image(src, url_for)
        if not url:
            return 'none'
        return 'url("' + url.replace('\\', '%5C').replace('"', '%22') + '")'

    value = _CSS_IMPORT.sub('', _CSS_COMMENT.sub('', value))
    if _CSS_ACTIVE.search(value):
        return ''
    return _CSS_URL.sub(local_image, value).replace('<', r'\3c ')


class _Reader(HTMLParser):
    def __init__(self, mode: str, url_for=None):
        super().__init__(convert_charrefs=True)
        self.mode, self.url_for = mode, url_for
        self.out = []
        self.skipping = None
        self.in_style = False
        self.styled = False
        self.attrs = {'body': '', 'html': ''}
        self.anchor = ''
        self.label = []
        self.targets = {}
        self.stage=False
        self.open_stage=None
        self.deck_script=False
        self.scripted=False
        self.pages=None
        self.logo=''

    def _attributes(self, tag, attrs):
        kept = {}
        for name, val in attrs:
            val = val or ''
            if name == 'style':
                val = _css(val, self.url_for)
            elif tag in _SHAPES and name in _GEOMETRY:
                if 'url' in val.lower() and not re.fullmatch(r'url\(#[\w.-]+\)', val):
                    continue
            elif tag == 'img' and name == 'src':
                val = _image(val, self.url_for)
                if not val:
                    continue
            elif tag == 'a' and name == 'href' and val.startswith('#'):
                pass
            elif name not in _ATTR and not re.fullmatch(r'data-[a-z0-9_-]+', name):
                continue
            if name!='data-qy-figure':
                kept[name] = val
        if tag in ('img','svg'):
            kept['data-qy-figure']='%d-%d'%self.getpos()
        if tag == 'img':
            if 'src' not in kept:
                lazy = dict(attrs).get('data-src') or ''
                source = _image(lazy, self.url_for)
                if source:
                    kept['src'] = source
            kept['loading'] = 'lazy'
            kept['referrerpolicy'] = 'no-referrer'
        return ''.join(f' {k}="{html.escape(v, quote=True)}"' for k, v in kept.items())

    def _finish_anchor(self):
        if self.anchor:
            label = ' '.join(''.join(self.label).split()) or unquote(self.anchor)
            self.targets.setdefault(self.anchor, label)
        self.anchor, self.label = '', []

    def handle_starttag(self, tag, attrs):
        if self.skipping:
            return
        self.open_stage=None
        if self.mode!='links' and tag in ('div','main','script','img'):
            a=dict(attrs)
            if tag=='script':
                self.deck_script=a.get('id')=='data' and a.get('type')=='application/json'
                self.scripted=True
            elif tag=='img' and 'logo' in (a.get('class') or '').split():
                src=a.get('src') or ''
                if len(src)<200000 and _RASTER.fullmatch(src):
                    self.logo=src
            elif a.get('id')=='stage':
                self.open_stage=tag
        if tag in _SKIP or (tag == 'style' and self.mode != 'html'):
            self.skipping = tag
            return
        if self.mode == 'links':
            if tag == 'a':
                self._finish_anchor()
                href = (dict(attrs).get('href') or '').strip()
                if _relative(href) and _DOC.search(unquote(urlsplit(href).path)):
                    self.anchor = href
            elif tag == 'img' and self.anchor:
                self.label.append(dict(attrs).get('alt') or '')
            return
        if self.mode == 'text':
            if tag in _BLOCK:
                self.out.append('\n')
            elif tag == 'img':
                self.out.append(dict(attrs).get('alt') or '')
            elif tag in ('td', 'th'):
                self.out.append(' ')
            return
        if tag == 'style' or any(k=='style' and v for k,v in attrs):
            self.styled = True
        if tag == 'style':
            self.in_style = True
            self.out.append('<style>')
        elif tag in self.attrs:
            self.attrs[tag] = self._attributes(tag, attrs)
        elif tag in _ALLOWED or tag in _SHAPES:
            self.out.append(f'<{tag}{self._attributes(tag, attrs)}>')

    def handle_endtag(self, tag):
        if self.open_stage==tag:
            self.stage=True
        self.open_stage=None
        if self.skipping:
            if tag == self.skipping:
                self.skipping = None
                self.deck_script=False
            return
        if self.mode == 'links':
            if tag == 'a':
                self._finish_anchor()
        elif self.mode == 'text':
            if tag in _BLOCK:
                self.out.append('\n')
        elif tag == 'style' and self.in_style:
            self.in_style = False
            self.out.append('</style>')
        elif (tag in _ALLOWED or tag in _SHAPES) and tag not in _VOID:
            self.out.append(f'</{tag}>')

    def handle_data(self, data):
        if self.open_stage and data.strip():
            self.open_stage=None
        if self.deck_script and self.skipping=='script':
            self.pages=_slides(data)
        if self.skipping:
            return
        if self.mode == 'links':
            if self.anchor:
                self.label.append(data)
        elif self.mode == 'text':
            self.out.append(data)
        elif self.in_style:
            self.out.append(_css(data, self.url_for))
        else:
            self.out.append(html.escape(data, quote=False))

    def unknown_decl(self, data):
        pass


# Static reading for self-contained slide documents. The deck's code, page
# styles, private notes and hidden references never become part of this view.
def _slides(raw):
    if not raw or len(raw)>2_000_000 or re.search(r'[\ud800-\udfff]',raw):
        return None
    try:
        obj=json.loads(raw)
    except (ValueError, RecursionError):
        return None
    pages=obj.get('slides') if isinstance(obj,dict) else None
    if not isinstance(pages,list) or not 1<=len(pages)<=300:
        return None
    for p in pages:
        if not isinstance(p,dict) or not all(isinstance(p.get(k),str) for k in ('h','t','g','l')):
            return None
        if not p['h'].strip() or not isinstance(p.get('rows'),list) or len(p['rows'])>200:
            return None
        for row in [*p['rows'],p.get('foot',[])]:
            if not isinstance(row,list) or len(row)>32 or not all(isinstance(c,str) for c in row):
                return None
    if pages[0]['t']!='cover':
        return None
    # JSON can carry invalid Unicode escapes even in well-formed UTF-8.
    try:
        json.dumps(pages,ensure_ascii=False).encode('utf-8')
    except (UnicodeError,RecursionError):
        return None
    return pages


_DECK_CSS="""
html{background:#f1f3f4}
body[data-qy-deck]{padding:0;color:#202124;background:transparent;line-height:1.62;--ink:#1d1d1f;--canvas:white;--muted:#606064;--primary:#ff6900;--primary-hover:#df5000}
article{box-sizing:border-box;min-height:100vh;background:white;margin-bottom:14px;display:flex;flex-direction:column}
article:last-child{margin-bottom:0}article:focus{outline:none}
nav{position:sticky;top:0;z-index:1;background:white;display:flex;align-items:center;gap:14px;padding:12px 4vw;border-bottom:1px solid #e6e7e7;font-size:14px}
nav img{width:104px;max-height:38px;object-fit:contain}
nav b{margin-right:auto}nav small{font:600 13px ui-monospace,monospace;color:#48504d}
nav a{border:1px solid #d8dfdb;border-radius:8px;padding:5px 11px;font-weight:600;text-decoration:none;white-space:nowrap}
nav a:hover{background:#e6f3ee}
section{margin:auto 0;padding:clamp(22px,4vw,60px) 5vw}
h1,h2,h3,p{margin:0}
h1,h2{white-space:pre-line;line-height:1.23;letter-spacing:-.025em;text-wrap:balance}
h1{font-size:clamp(30px,5.3vw,80px)}h2{font-size:clamp(24px,3.3vw,56px)}
.lead{font-size:clamp(17px,1.9vw,28px);margin:1em 0 1.4em;color:#51565b}
.cover{display:grid;grid-template-columns:55% 42%;gap:3%;align-items:center}
.cover svg{width:100%;max-height:72vh;background:#f7f7f8;border-radius:4px}
.take{margin-top:1.4em;padding:14px 20px;border-left:4px solid var(--primary);background:#f6f6f7}
.take b{display:block;margin-bottom:.2em}
aside{padding:12px 5vw;border-top:1px solid #e6e7e7;color:#52635c;font-size:14px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(230px,100%),1fr));gap:12px}
.grid div{background:#f6f6f8;border-top:3px solid #ff6900;padding:16px}
.grid p{margin-top:.45em}.grid p+p{color:#535960}
table{width:100%;table-layout:fixed;border-collapse:collapse;font-size:clamp(15px,1.4vw,20px)}
th,td{text-align:left;vertical-align:top;border-bottom:1px solid #dedee1;padding:12px}
th{background:#f5f5f7}td:first-child{font-weight:bold}
@media(max-width:700px){
 nav{gap:7px;padding:10px 3vw;font-size:13px}nav img{width:68px}nav b{overflow:hidden;white-space:nowrap;text-overflow:ellipsis}nav a{padding:4px 6px}
 .cover{display:block}.cover svg{max-height:32vh;margin-top:1em}h1{font-size:8.5vw}
 .sheet{overflow-x:auto}table{min-width:580px}
}
@media print{article{min-height:0;break-after:page}nav a,aside{display:none}}
"""


def _deck_body(pages,logo,art):
    out=[]
    for i,p in enumerate(pages,1):
        rows=p['rows']
        group=html.escape(p['g'])
        out.append(f'<article id="slide-{i}" tabindex="-1"><nav>')
        if i==1 and logo:
            out.append(f'<img src="{html.escape(logo,quote=True)}" alt="">')
        out.append(f'<b>{group}</b><small>{i:02d} / {len(pages):02d}</small>')
        if i>1:
            out.append(f'<a href="#slide-{i-1}">上一页</a>')
        if i<len(pages):
            out.append(f'<a href="#slide-{i+1}">下一页</a>')
        level='h1' if i==1 else 'h2'
        heading=f'<{level}>{html.escape(p["h"])}</{level}><p class="lead">{html.escape(p["l"])}</p>'
        out.append('</nav><section>')
        if i==1:
            if art:
                out.append('<div class="cover"><div>')
            out.append(heading)
            if rows:
                out.append('<div class="take">'+html.escape(' '.join(c for r in rows for c in r))+'</div>')
            if art:
                out.append('</div>'+art+'</div>')
        else:
            out.append(heading)
            if p['t'] in ('map','table','flow'):
                out.append('<div class="sheet"><table>')
                for n,row in enumerate(rows):
                    cell='td' if n else 'th'
                    out.append('<tr>'+''.join(f'<{cell}>{html.escape(c)}</{cell}>' for c in row)+'</tr>')
                out.append('</table></div>')
            else:
                out.append('<div class="grid">')
                for row in rows:
                    if row:
                        out.append('<div><h3>'+html.escape(row[0])+'</h3>'+''.join('<p>'+html.escape(c)+'</p>' for c in row[1:])+'</div>')
                out.append('</div>')
        foot=p.get('foot')
        if foot:
            out.append('<div class="take"><b>'+html.escape(foot[0])+'</b>'+html.escape(' '.join(foot[1:]))+'</div>')
        out.append('</section>')
        if i==1:
            out.append('<aside>可滚动阅读或用左右键翻页。查看原版演示和图表跳转，请点上方「交互阅读」。</aside>')
        out.append('</article>')
    return ''.join(out)


def _cover_art(raw):
    """Only redraw supported geometry. Resolve local shape copies to paths,
    never preserve a use element, link, raw template, or event handler."""
    match=re.search(br'<template id="art">\s*(<svg\b.{1,32000}?</svg>)\s*</template>',raw,re.S)
    if not match:
        return ''
    class Shapes(_Reader):
        def __init__(self):
            super().__init__('html',lambda *_:'')
            self.paths={}
            self.copies=0
        def handle_starttag(self,tag,attrs):
            attrs=dict(attrs)
            if tag=='path' and attrs.get('id') and attrs.get('d'):
                self.paths['#'+attrs['id']]=attrs['d']
            if tag=='use':
                path=self.paths.get(attrs.get('href'))
                if path and self.copies<32:
                    self.copies+=1
                    attrs['d']=path
                    self.handle_starttag('path',attrs.items())
                    self.out.append('</path>')
            elif tag in _SHAPES or tag=='pattern':
                safe=[(k,v) for k,v in attrs.items() if k in _GEOMETRY or k in ('id','aria-label','role','patternunits','patterntransform')]
                shape='g' if tag=='pattern' else tag
                kept=self._attributes(shape,safe)
                if tag=='pattern':
                    kept=''.join(f' {k}="{html.escape(v,quote=True)}"' for k,v in safe if v and k in ('id','width','height','patternunits','patterntransform'))
                self.out.append(f'<{tag}{kept}>')
        def handle_endtag(self,tag):
            if tag in _SHAPES or tag=='pattern':
                self.out.append(f'</{tag}>')
        def handle_data(self,data):
            if data.strip():
                self.out.append(html.escape(data))
    art=Shapes()
    try:
        art.feed(match[1].decode('utf-8'))
        art.close()
    except (UnicodeError,AssertionError,ValueError):
        return ''
    return ''.join(art.out)


def _parse(raw, mode, url_for=None):
    parser = _Reader(mode, url_for)
    try:
        parser.feed(_decode(raw))
        parser.close()
    except AssertionError:
        # HTMLParser rejects certain broken declarations. Never serve the raw source.
        pass
    return parser


def plain_text(raw: bytes) -> str:
    """Readable text including CSS-hidden sections, excluding code in scripts/styles."""
    parsed=_parse(raw,'text')
    if parsed.stage and parsed.pages:
        return '\n'.join(c for p in parsed.pages for c in
                         (p['g'],p['h'],p['l'],*(x for r in p['rows'] for x in r),*p.get('foot',[])) if c)
    text = ''.join(parsed.out)
    return '\n'.join(line.strip() for line in text.splitlines() if line.strip())


def links(raw: bytes) -> list[tuple[str, str]]:
    parser = _parse(raw, 'links')
    parser._finish_anchor()
    return [(label, url) for url, label in parser.targets.items()]


def preview(raw: bytes, url_for: Callable[[str, bool], str], *, text_only=False, hit="") -> bytes:
    """Return a static UTF-8 document intended only for a sandboxed response."""
    css = _BASE_CSS
    if text_only:
        css += _ARTICLE_CSS + _PLAIN_CSS
        text=plain_text(raw)
        match=re.search(re.escape(hit[:200]),text,re.I) if hit else None
        if match:
            body='<pre>'+html.escape(text[:match.start()])+'<mark id="match">'+html.escape(match[0])+'</mark>'+html.escape(text[match.end():])+'</pre>'
        else:body='<pre>'+html.escape(text)+'</pre>'
        if body == '<pre></pre>':
            body = '<p>未找到静态正文。此文件可能依赖脚本生成内容，或只含图片。</p>'
        outer = inner = ''
    else:
        parsed = _parse(raw, 'html', url_for)
        if not (parsed.styled or parsed.stage or parsed.scripted):
            css += _ARTICLE_CSS
        outer, inner = parsed.attrs['html'], parsed.attrs['body']
        body = ''.join(parsed.out)
        if parsed.stage and parsed.pages:
            outer,inner='',f' data-qy-deck="{len(parsed.pages)}"'
            body='<style>'+_DECK_CSS+'</style>'+_deck_body(parsed.pages,parsed.logo,_cover_art(raw))
        elif parsed.stage and parsed.scripted:
            body=body.replace(' id="stage">',' id="stage"><p>此演示需要脚本生成页面。确认文件来源可信后，请点上方「交互阅读」。</p>',1)
        if not body.strip():
            body = '<p>此文件没有可直接显示的静态内容。</p>'
    return (f'<!doctype html><html{outer}><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<style>{css}</style></head><body{inner}>{body}</body></html>').encode()
