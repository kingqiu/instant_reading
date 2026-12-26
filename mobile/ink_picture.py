"""Identity is scoped to an occurrence in a particular source, never a URL.
No filenames or unmodified SVG data are included in a reader response.
"""
import base64
import hashlib
import html
import math
import re
import unicodedata
from vault_source import key

VECTOR = ':vector:'
EMBED = ':raster:'
LIMIT = 1 << 20
DATA = re.compile(r'data:image/(?:png|jpeg|webp|gif);base64,([a-z0-9+/=\r\n]+)', re.I)
KEEP = frozenset('svg g rect path line polyline polygon circle ellipse text tspan'.split())
ATTR = frozenset(('x y x1 y1 x2 y2 width height cx cy r rx ry d points transform fill fill-rule '
                  'stroke stroke-width stroke-linecap stroke-linejoin stroke-dasharray stroke-opacity '
                  'fill-opacity opacity dx dy text-anchor font-size font-family font-weight').split())
COLOR = re.compile(r'(?:#[a-f0-9]{3,8}|[a-z]{1,24}|rgba?\([0-9., %]+\))',re.I)
SHAPE = re.compile(r"[-+0-9a-z%,. \t\r\n()]+",re.I)
SENSITIVE = re.compile(r'(?i)/Users/|/private/|file:|obsidian:|\.obsidian/|https?://|data:|[\\\x00-\x08]')


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def identity(path,body,i,sha):
    """Single occurrences survive unrelated edits. Repeated occurrences also
    need unique neighboring text, or else the identical projection and slot.
    """
    norm=lambda s:unicodedata.normalize('NFC',s)
    images=body['images']
    ref=norm(images[i][0])
    matches=[j for j,(name,_) in enumerate(images) if norm(name)==ref]
    location='single'
    if len(matches)>1:
        blocks=body['blocks']
        def context(j):
            at=images[j][1]
            return key('context',blocks[at-1]['text'][-128:] if at else '',
                       blocks[at]['text'][:128] if at<len(blocks) else '')
        at=context(i)
        location=at if sum(context(j)==at for j in matches)==1 else key('slot',body,i)
    return key('picture-v1',norm(path),ref,sha,location)


def embedded(value):
    if not value.lower().startswith('data:image/') or len(value)>6<<20:
        return
    match=DATA.fullmatch(value)
    if match:
        try:
            raw=base64.b64decode(match[1].replace('\n','').replace('\r',''),validate=True)
        except ValueError:
            return
        if raw.startswith((b'\xff\xd8\xff',b'\x89PNG\r\n\x1a\n',b'GIF8')) or raw[:4]==b'RIFF' and raw[8:12]==b'WEBP':
            return raw


def dimensions(a):
    if 'viewbox' in a:
        box=[float(i) for i in re.split(r'[ ,\t\r\n]+',a['viewbox'].strip())]
    else:
        box=[0,0,float(a['width'].replace('px','')),float(a['height'].replace('px',''))]
    if len(box)!=4 or not all(math.isfinite(i) and abs(i)<=100000 for i in box):
        raise ValueError()
    x,y,w,h=box
    if min(w,h)<1 or max(w,h)/min(w,h)>32:
        raise ValueError()
    scale=1024/max(w,h)
    return round(w*scale),round(h*scale),' '.join(format(n,'.9g') for n in box)


class Vector:
    """Reconstruct a small allow-list of static shapes. Never pass the source
    element, stylesheets, links, scripts or external references to AppKit.
    """
    def __init__(self,attrs):
        self.bad=False
        self.nodes=0
        self.depth=1
        self.stack=[]
        self.out=[]
        self.add('svg',attrs)

    def add(self,tag,attrs):
        self.nodes+=1
        if (self.bad or self.nodes>5000 or len(self.stack)>32 or tag not in KEEP
                or len(attrs)>48 or (tag=='svg' and self.stack)):
            self.bad=True
            return
        try:
            row=dict(attrs)
            if len(row)!=len(attrs) or any(k.startswith('on') or ':' in k or k in
                    ('href','src','hidden','filter','mask','clip-path') for k,_ in attrs):
                raise ValueError()
            style={}
            for item in (row.get('style') or '').split(';'):
                if item.strip():
                    k,sep,v=item.partition(':')
                    name=k.strip().lower()
                    if not sep or name not in ATTR|{'background','background-color','max-width','height'}:
                        raise ValueError()
                    style[name]=v.strip()
            result=[]
            bg=None
            if tag=='svg':
                w,h,box=dimensions(row)
                result.append(f' xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="{box}"')
                bg=style.get('background-color',style.get('background'))
                if bg and not COLOR.fullmatch(bg):raise ValueError()
            for name,val in sorted({**row,**style}.items()):
                if name not in ATTR or (tag=='svg' and name in ('width','height')):
                    continue
                if not val or len(val)>(65536 if name in ('d','points') else 320) or SENSITIVE.search(val):
                    raise ValueError()
                if name in ('fill','stroke'):
                    if not COLOR.fullmatch(val):raise ValueError()
                elif name=='font-family':
                    # Fixed platform fonts only. No network, CSS or local font URLs.
                    val='PingFang SC'
                elif not SHAPE.fullmatch(val) or 'url' in val.lower() or (
                        '(' in val and (name!='transform' or
                        not re.fullmatch(r'(?:(?:matrix|translate|rotate|scale|skewX|skewY)\([-0-9eE+., ]+\)[ ,]*)+',val))):
                    raise ValueError()
                result.append(' '+name+'="'+html.escape(val,quote=True)+'"')
            self.out.append('<'+tag+''.join(result)+'>')
            if bg:
                x,y,w,h=box.split()
                self.out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{bg}"/>')
            self.stack.append(tag)
        except (ValueError,KeyError,AttributeError,OverflowError):
            self.bad=True

    def text(self,value):
        if self.bad or not value.strip() and self.stack[-1] not in ('text','tspan'):
            return
        if self.stack[-1] not in ('text','tspan') or SENSITIVE.search(value):
            self.bad=True
            return
        self.out.append(html.escape(value))

    def end(self,tag):
        if self.bad or not self.stack or self.stack.pop()!=tag:
            self.bad=True
            return
        self.out.append('</'+tag+'>')

    def finish(self):
        if self.bad or self.stack or self.nodes<2:
            return
        result=''.join(self.out).encode()
        if len(result)<=LIMIT:
            return result
