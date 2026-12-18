"""Read local HTML as static content. The host also enforces CSP and a sandbox."""
from __future__ import annotations

import html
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
        self.attrs = {'body': '', 'html': ''}
        self.anchor = ''
        self.label = []
        self.targets = {}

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
            kept[name] = val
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
        if tag == 'style':
            self.in_style = True
            self.out.append('<style>')
        elif tag in self.attrs:
            self.attrs[tag] = self._attributes(tag, attrs)
        elif tag in _ALLOWED or tag in _SHAPES:
            self.out.append(f'<{tag}{self._attributes(tag, attrs)}>')

    def handle_endtag(self, tag):
        if self.skipping:
            if tag == self.skipping:
                self.skipping = None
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
    text = ''.join(_parse(raw, 'text').out)
    return '\n'.join(line.strip() for line in text.splitlines() if line.strip())


def links(raw: bytes) -> list[tuple[str, str]]:
    parser = _parse(raw, 'links')
    parser._finish_anchor()
    return [(label, url) for url, label in parser.targets.items()]


def preview(raw: bytes, url_for: Callable[[str, bool], str], *, text_only=False, hit="") -> bytes:
    """Return a static UTF-8 document intended only for a sandboxed response."""
    if text_only:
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
        outer, inner = parsed.attrs['html'], parsed.attrs['body']
        body = ''.join(parsed.out)
        if not body.strip():
            body = '<p>此文件没有可直接显示的静态内容。</p>'
    return (f'<!doctype html><html{outer}><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<style>{_BASE_CSS}</style></head><body{inner}>{body}</body></html>').encode()
