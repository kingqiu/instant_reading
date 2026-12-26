"""Turn authorized source bytes into text and inert, local image references."""
import html
from html.parser import HTMLParser
from pathlib import PurePosixPath
import re
from urllib.parse import unquote

from ink_picture import Vector, VECTOR, EMBED, embedded, digest
from vault_source import SourceIssue, TYPES, parts
from shelf_format import Structure

OMIT = {'script','style','head','svg','math','form','iframe','template','noscript','object',
        'canvas','audio','video','textarea','select','button','dialog','title','preload'}
VOID = {'area','base','br','col','embed','hr','img','input','link','meta','param','source','track','wbr'}
PARA = {'h1','h2','h3','h4','h5','h6','p','section','article','header','footer','li','tr',
        'div','br','hr','pre','blockquote','main','figure','figcaption','dl','dt','dd'}
URL = re.compile(r'(?i)\b(?:[a-z][a-z0-9+.-]{1,18}://|mailto:|obsidian:|data:[\w.+-]+/)[^\s<>\]），。]+'
                 r'|(?:/Users/|/private/|~/|[A-Za-z]:\\)[^\s<>\]），。]*')
PRIVATE = re.compile(r"(?im)^\s*(?:private|sensitive|draft|私密|草稿)\s*:\s*[\"']?(?:true|yes|on|1|是)\b"
                     r"|^\s*(?:mobile|publish|share|公开|移动阅读)\s*:\s*[\"']?(?:false|no|off|0|否)\b")
SECRETS = re.compile(r'(?i)-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----|'
                     r'\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_\w{40,}|tskey-\S{12,}|sk-[\w-]{24,})'
                     r'|(?:api[_-]?key|access[_-]?token|client[_-]?secret|password|密码)\s*[:=]\s*\S{6,}')
NOTE = re.compile(r'''(?im)^[ \t]*(?:type\s*:\s*["']?reading-note\b|source_vault_path\s*:|###\s+ann_\w+)''')
DENIED_HTML = re.compile(r'''(?is)<meta\b(?=[^>]*\bname\s*=\s*["']?(?:private|sensitive|draft)\b)'''
                         r'''(?=[^>]*\bcontent\s*=\s*["']?(?:true|yes|1)\b)|<meta\b'''
                         r'''(?=[^>]*\bname\s*=\s*["']?(?:publish|mobile|share)\b)'''
                         r'''(?=[^>]*\bcontent\s*=\s*["']?(?:false|no|0)\b)''')
WIKI = re.compile(r'(!?)\[\[([^\[\]\n]{1,1024})\]\]')
LINK = re.compile(r'(!?)\[([^\[\]\n]{0,1024})\]\(\s*(<[^>\n]+>|(?:[^()\n]|\([^()\n]*\)){1,3500})\s*\)')
HIDDEN = re.compile(r'(?:display:none|visibility:hidden|opacity:0(?:;|$))', re.I)


def clean(value):
    text = URL.sub('', html.unescape(value))
    return ' '.join(text.replace('\u200b','').split()).strip()


def reference(path, value):
    # Never access the file system. Resolve only literal relative image names
    # within the approved set later, never via basename or external resources.
    ref = unquote(value.split('|',1)[0].strip().strip('<>'))
    if ref.startswith('./'):
        ref = ref[2:]
    try:
        parts(ref)
    except SourceIssue:
        return ''
    if TYPES.get(PurePosixPath(ref).suffix.lower()) != 'gallery':
        return ''
    return str(PurePosixPath(path).parent/ref)


class Plain(HTMLParser):
    def __init__(self,path,inline=None,resolve=None,coords=None):
        super().__init__(convert_charrefs=True)
        self.path = path
        self.blocks, self.images, self.fragment, self.muted = [], [], [], []
        # One presentation code per existing block. Never add caption text
        # from alt attributes, filenames, hidden nodes, URLs or style rules.
        self.layout = []
        self.structure = None
        self.caption = False
        self.heading = 0
        self.title = ''
        self.code_depth = 0
        self.vector = None
        self.coords = coords
        self.inline = inline
        self.resolve = resolve
        self.inline_size = 0

    def flush(self):
        text = clean(''.join(self.fragment))
        if self.structure:
            self.structure.flush(len(self.blocks),text,self.fragment)
        self.fragment = []
        if text:
            if self.heading and not self.title:
                self.title = text[:180]
            self.blocks.append(dict(type='h2' if self.heading else 'p',text=text))
            role = str(self.heading) if self.heading else '0'
            if not self.heading and (self.caption or (
                    self.images and self.images[-1][1] == len(self.blocks)-1 and
                    len(text)<=120 and re.match(r'^[*_]?(?:图\s*[一二三四五六七八九十百〇\d]+|图[说注示][:：]|fig(?:ure)?\.?\s*\d+)',text,re.I))):
                role = 'c'
            self.layout.append(role)
        self.heading = 0

    def add_static(self,kind,raw):
        if not raw or len(self.images)>=128 or self.inline_size+len(raw)>12<<20:
            return
        ref=kind+digest(raw)
        self.inline_size+=len(raw)
        if self.inline is not None:
            self.inline[ref]=raw
        self.images.append((ref,len(self.blocks)))
        if self.coords is not None:
            self.coords.append(self.vector.coord if kind==VECTOR else self.getpos())

    def picture(self, name):
        if name.lower().startswith('data:'):
            self.add_static(EMBED,embedded(name))
            return
        ref = self.resolve(name) if self.resolve else reference(self.path,name)
        if ref and len(self.images)<128:
            self.images.append((ref,len(self.blocks)))
            if self.coords is not None:
                self.coords.append(self.getpos())

    def handle_starttag(self, tag, attrs):
        if self.vector:
            if tag=='svg':self.vector.depth+=1
            self.vector.add(tag,attrs)
            return
        attr = dict(attrs)
        style = ''.join((attr.get('style') or '').split())
        if self.muted:
            if tag == self.muted[-1]:
                self.muted.append(tag)
            return
        if (tag=='svg' and not self.code_depth and 'hidden' not in attr and
                (attr.get('aria-hidden') or '').lower()!='true' and not HIDDEN.search(style)):
            self.vector=Vector(attrs)
            self.vector.coord=self.getpos()
            return
        if (tag in OMIT or 'hidden' in attr or (attr.get('aria-hidden') or '').lower()=='true'
                or HIDDEN.search(style)):
            if tag not in VOID:
                self.muted.append(tag)
            return
        if tag in PARA:
            self.flush()
            if tag == 'figcaption':
                self.caption = True
            if tag in {'h1','h2','h3','h4','h5','h6'}:
                self.heading = int(tag[1])
        if tag in ('td','th'):
            self.fragment.append('  ')
        if self.structure:
            self.structure.open(tag,attr,self.fragment)
        if tag in ('pre','code'):
            self.code_depth+=1
        if tag=='img' and not self.code_depth:
            self.picture(attr.get('src') or attr.get('data-src') or '')

    def handle_endtag(self, tag):
        if self.vector:
            self.vector.end(tag)
            if tag=='svg':
                self.vector.depth-=1
                if not self.vector.depth:
                    raw=self.vector.finish()
                    if raw and not SECRETS.search(raw.decode()):
                        self.add_static(VECTOR,raw)
                    self.vector=None
            return
        if self.muted:
            if tag == self.muted[-1]:
                self.muted.pop()
        else:
            if tag in ('pre','code'):
                self.code_depth=max(0,self.code_depth-1)
            if tag in PARA:
                self.flush()
            if self.structure:
                self.structure.close(tag,self.fragment)
            if tag == 'figcaption':
                self.caption = False

    def handle_data(self, text):
        if self.vector:
            self.vector.text(text)
        elif not self.muted:
            self.fragment.append(text)


def markdown_body(text,desktop=False):
    if text.lstrip().startswith('---'):
        lines = text.lstrip().split('\n')
        if lines[0].strip() == '---':
            end = next((i for i,line in enumerate(lines[1:],1) if line.strip() in ('---','...')),None)
            if end is None or not desktop and PRIVATE.search('\n'.join(lines[1:end])):
                raise SourceIssue('private')
            text = '\n'.join(lines[end+1:])
    return text


def markdown(reader,text,desktop=False):
    text=markdown_body(text,desktop)
    text = re.sub(r'(?s)%%.*?(?:%%|\Z)','',text)
    # Only the inert parser may authorize an image. Converting visible embeds
    # to tokens first lets it reject those inside muted HTML on the same line.
    def image(value):
        return '<img src="'+html.escape(value,quote=True)+'">'
    def embed(m):
        return image(m[2]) if m[1] else ''
    def link(m):
        if m[1]:
            return image(m[3])
        return m[2]
    fence = ''
    for line in text.splitlines():
        # A code sample containing image markup is not a grant to read a file.
        marker=re.match(r'^\s*(`{3,}|~{3,})',line)
        if marker:
            if not fence:
                fence=marker[1]
                if reader.structure:
                    reader.structure.start_pre=True
                    reader.structure.blank=0
            elif marker[1].startswith(fence):
                fence=''
            continue
        if fence or re.match(r'^(?:    |\t)',line):
            reader.flush()
            if not reader.muted and reader.structure:
                reader.structure.code(len(reader.blocks),line,bool(fence))
            if not reader.muted and clean(line):
                reader.blocks.append(dict(type='p',text=clean(line)))
                reader.layout.append('0')
            continue
        if reader.muted or reader.rawdata:
            reader.feed(line+'\n')
            reader.flush()
            continue
        if re.match(r'^\s*(?:\[[^\]]+\]:|`{3,}|~~~)', line):
            continue
        heading = re.match(r'^#{1,6}\s+',line)
        if heading:
            reader.heading = len(heading[0].rstrip())
            line = line[heading.end():]
        # Keep inline code, escaped text and HTML comments inert. Leave HTML
        # comments to the HTML parser even when they span several lines.
        def prose(m):
            chunk=m[0]
            if chunk.startswith('<!--'):
                return chunk
            if chunk.startswith(('`','\\')):
                return html.escape(chunk)
            return LINK.sub(link,WIKI.sub(embed,chunk))
        line=re.sub(r'<!--.*?(?:-->|$)|`[^`]*`|\\!|(?:(?!<!--)[^`\\])+|.',prose,line)
        line = re.sub(r'!?\[[^\[\]\n]{0,512}\]\[[^\[\]\n]{0,512}\]','',line)
        if reader.structure and not heading:
            reader.structure.item(line)
        line = re.sub(r'^(?:[-*+] )','• ',line)
        reader.feed(line.replace('**','').replace('==','')+'\n')
        reader.flush()


def extract(path, kind, raw, *, inline=None, resolve=None, desktop=False, coords=None, typeset=False, formats=None):
    try:
        text=raw.decode('utf-8-sig').replace('\r\n','\n').replace('\r','\n')
    except UnicodeError:
        raise SourceIssue('format') from None
    if '\0' in text:
        raise SourceIssue('format')
    if NOTE.search(text) or not desktop and (SECRETS.search(text) or (kind=='html' and DENIED_HTML.search(text))):
        raise SourceIssue('private')
    reader=Plain(path,inline,resolve,coords)
    if formats is not None:
        reader.structure=Structure(clean)
    try:
        if kind=='html':
            reader.feed(text)
        else:
            markdown(reader,text,desktop)
        reader.close()
        reader.flush()
    except (AssertionError, RecursionError, OverflowError):
        raise SourceIssue('format') from None
    if len(reader.blocks)>20000 or sum(len(b["text"]) for b in reader.blocks)>1_500_000:
        raise SourceIssue('large')
    if not reader.blocks and not reader.images:
        raise SourceIssue('empty')
    title=reader.title or clean(PurePosixPath(path).stem)[:180]
    if not title:
        raise SourceIssue('empty')
    drop_title=len(reader.blocks)>1 and reader.blocks[0]['text']==title
    if drop_title:
        reader.blocks.pop(0)
        reader.layout.pop(0)
        reader.images=[(ref,max(0,index-1)) for ref,index in reader.images]
    body = dict(blocks=reader.blocks or [dict(type='p',text=title)], images=reader.images)
    if typeset:
        body['layout'] = ''.join(reader.layout) or '0'
    if formats is not None:
        formats.update(reader.structure.finish(body['blocks'],drop_title,kind=='md'))
    return title, body
