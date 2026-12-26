"""Optional reading hints. Only roles, counts and UTF-16 offsets are exported.

Never put source fragments, URLs, attributes or hidden text here.  The existing
plain blocks remain authoritative for reading, lookup, progress and ink.
"""
import re


def units(text):
    return len(text.encode('utf-16-le')) // 2


def indentation(text):
    return min(80, len(text[:len(text)-len(text.lstrip(' \t'))].expandtabs(4)))


def pre_lines(raw, text, clean):
    # Restore leading whitespace only when every visible line matches. HTML
    # markup, URLs and folded spaces must not shift the text coordinates.
    cursor = 0
    result = []
    gap = 0
    for line in raw.splitlines():
        part = clean(line)
        if not part:
            gap = min(4, gap+1)
            continue
        if len(result) >= 4096:
            return []
        result.append([cursor, indentation(line), gap])
        cursor += units(part)+1
        gap = 0
    if ' '.join(filter(None, map(clean, raw.splitlines()))) != text:
        return []
    return result


def cells(text):
    line = text[int(text.startswith('|')):len(text)-int(text.endswith('|'))]
    if not line or '|' not in line or '\\|' in line or '`' in line:
        return []
    parts = line.split('|')
    if len(parts) > 48:
        return []
    # Pipe and padding characters remain in the exact original block. Only
    # their display changes. Repeated cell values are resolved positionally.
    pos = int(text.startswith('|'))
    edges = []
    for value in parts:
        left = len(value)-len(value.lstrip())
        edges.append([pos+left, pos+max(left, units(value.rstrip()))])
        pos += units(value)+1
    return edges


def tables(blocks, hints):
    # A single vertical bar in prose is not a table. Require a full header
    # and a matching delimiter row. Unsupported constructs keep their text.
    i = 0
    def candidate(at):
        if at >= len(blocks) or blocks[at]['type']!='p' or hints.get(at,{}).get('kind'):
            return ''
        return blocks[at]['text']
    while i+1 < len(blocks):
        rule = candidate(i+1)
        if '|' not in rule or '---' not in rule:
            i += 1
            continue
        tokens = [p.strip() for p in rule[int(rule.startswith('|')):len(rule)-int(rule.endswith('|'))].split('|')]
        if not 2 <= len(tokens) <= 48 or not all(re.fullmatch(r':?-{3,}:?', p) for p in tokens):
            i += 1
            continue
        first = cells(candidate(i))
        if len(first)!=len(tokens):
            i += 1
            continue
        align = [2 if p.startswith(':') and p.endswith(':') else 1 if p.endswith(':')
                 else -1 if p.startswith(':') else 0 for p in tokens]
        hints[i]=dict(kind='table', cells=first, head=True, start=True, align=align)
        hints[i+1]=dict(kind='rule')
        i += 2
        while i<len(blocks):
            spans = cells(candidate(i))
            if len(spans)!=len(first):
                break
            hints[i]=dict(kind='table', cells=spans)
            i += 1


class Structure:
    def __init__(self,clean):
        self.clean = clean
        self.rows = {}
        self.context = []
        self.lists = []
        self.in_code = None
        self.inline = []
        self.columns = None
        self.md = {}
        self.start_pre = self.start_table = False
        self.li = None
        self.blank = 0

    def open(self,tag,attrs,frag):
        if tag in ('blockquote','ol','ul','pre','table'):
            self.context.append(tag)
            if tag in ('ol','ul'):
                raw = (attrs.get('start') or '1').strip()
                self.lists.append(int(raw) if re.fullmatch('[0-9]{1,6}',raw) else 1)
            if tag=='pre':
                self.start_pre=True
            if tag=='table':
                self.start_table=True
        elif tag=='li' and self.lists:
            # <ol> and <ul> are not paragraph breaks in older publications.
            # Capture the parent item's number before opening a child list.
            self.li=dict(kind='list',level=min(5,len(self.lists)-1),
                         number=self.lists[-1] if self.context[-1]=='ol' else None)
            self.lists[-1]+=1
        elif tag=='code':
            self.in_code=len(frag)
        elif tag=='tr':
            self.columns=[]
        elif tag in ('th','td') and self.columns is not None:
            self.columns.append((len(frag),tag=='th'))

    def close(self,tag,frag):
        if tag=='code' and self.in_code is not None:
            self.inline.append((self.in_code,len(frag)))
            self.in_code=None
        if self.context and tag==self.context[-1]:
            self.context.pop()
            if tag in ('ol','ul'):
                self.lists.pop()
        if tag=='tr':
            self.columns=None
        elif tag=='li':
            self.li=None

    def code(self,index,line,fenced):
        if not self.clean(line):
            self.blank=min(4,self.blank+1)
            return
        if not fenced and self.rows.get(index-1,{}).get('kind')=='list':
            self.item(line)
            if self.md.get('kind')=='list':
                prefix=re.match(r'^(?:[+*-]|[0-9]{1,6}[.)])\s+',self.clean(line))
                self.rows[index]=dict(self.md,skip=prefix.end() if prefix else 0)
                self.md={}
                return
        indent=indentation(line)
        self.rows[index]=dict(kind='pre',lines=[[0,indent if fenced else max(0,indent-4),self.blank]],
                              start=self.start_pre or self.rows.get(index-1,{}).get('kind')!='pre')
        self.blank=0
        self.start_pre=False

    def item(self,line):
        # Recognize structural markers before the original Markdown reader
        # turns top-level bullet markers into the visible bullet.
        bullet=re.match(r'^( *)([-+*]|[0-9]{1,6}[.)])\s+',line)
        if bullet:
            self.md=dict(kind='list',level=min(5,len(bullet[1])//2),
                         number=int(bullet[2][:-1]) if len(bullet[2])>1 else None)
        elif re.match(r'^ {0,3}>',line):
            self.md=dict(kind='quote')

    def flush(self,index,text,frag):
        md,self.md=self.md,{}
        code,self.inline=self.inline,[]
        if not text:
            return
        info={}
        if 'pre' in self.context:
            info=dict(kind='pre',start=self.start_pre,lines=pre_lines(''.join(frag),text,self.clean))
            self.start_pre=False
        elif self.columns:
            columns,self.columns=self.columns,None
            if 1<=len(columns)<=48:
                edges=[i for i,_ in columns]+[len(frag)]
                labels=[self.clean(''.join(frag[a:b])) for a,b in zip(edges,edges[1:])]
                if ' '.join(filter(None,labels))==text:
                    intervals=[]
                    pos=0
                    for value in labels:
                        if value and pos:
                            pos+=1
                        end=pos+units(value)
                        intervals.append([pos,end])
                        pos=end
                    info=dict(kind='table',head=all(h for _,h in columns),cells=intervals,start=self.start_table)
                    self.start_table=False
        elif self.li:
            info,self.li=self.li,None
        elif 'blockquote' in self.context:
            info=dict(kind='quote')
        elif md:
            info=md
            prefix=re.match(r'^(?:[•+*-]|[0-9]{1,6}[.)])\s+' if md['kind']=='list' else r'^(?:>\s*)+',text)
            if prefix:
                info['skip']=prefix.end()
            else:
                info={}
        if info.get('kind') not in ('table','pre') and 0<len(code)<=64 and len(text)<32768:
            ranges=[]
            for left,right in code:
                before=self.clean(''.join(frag[:left]))
                content=self.clean(''.join(frag[left:right]))
                at=len(before)
                if text[at:at+1]==' ':
                    at+=1
                if content and text.startswith(content,at):
                    start=units(text[:at])
                    ranges.append([start,start+units(content)])
            if ranges:
                info['inline']=ranges
        if info:
            self.rows[index]=info

    def finish(self,blocks,drop_title,markdown):
        hints={i-int(drop_title):v for i,v in self.rows.items() if i>=int(drop_title)}
        if markdown:
            tables(blocks,hints)
        return hints
