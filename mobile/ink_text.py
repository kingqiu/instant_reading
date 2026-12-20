"""The only coordinate space shared by the reader and archive is visible text.
All public offsets are UTF-16 code units. A line break separates two blocks.
"""
from bisect import bisect_left
import hashlib
import re

from shelf_text import SECRETS
from transport import Refusal, require

MAX_QUOTE = 12000
MAX_THOUGHT = 1600
MAX_IDEA = 32000
UNSAFE = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\u0085\u2028\u2029]')
STRUCTURE = re.compile(r'^(?:## |### ann_|>|我的想法：|-\s+[^:]+:)|!\[|<\s*(?:script|iframe|img|audio|video|object|embed)\b',re.M|re.I)
PRIVATE = re.compile(r'(?i)(?:/Users/|/private/|file://|obsidian://|source_(?:vault|abs)_path:|\.obsidian/)')
ASTRAL = re.compile('[\U00010000-\U0010ffff]')


def shareable(value):
    return (type(value) is str and len(value)<=MAX_IDEA and
            not (UNSAFE.search(value) or SECRETS.search(value) or PRIVATE.search(value)))


def thought(value):
    require(type(value) is str and 0 < len(value.strip()) <= MAX_THOUGHT,400,'thought')
    value = value.strip().replace('\r\n','\n')
    require(shareable(value) and not STRUCTURE.search(value),400,'thought')
    return value


def occurrences(text, needle):
    start = 0
    while needle:
        i = text.find(needle,start)
        if i < 0:
            break
        yield i
        start = i + 1


def norm(value):
    return ' '.join(value.split())


class Text:
    def __init__(self, blocks):
        self.value = '\n'.join(b['text'] for b in blocks)
        self.digest = hashlib.sha256(self.value.encode()).hexdigest()
        self.extra = [m.start() for m in ASTRAL.finditer(self.value)]
        self.units = [i+k for k,i in enumerate(self.extra)]
        self.spaces = None

    def js(self, offset):
        return offset + bisect_left(self.extra,offset)

    def py(self, offset):
        require(type(offset) is int and 0<=offset<=len(self.value)+len(self.extra))
        i = offset - bisect_left(self.units,offset)
        require(self.js(i)==offset,400,'selection')
        return i

    def anchor(self, start, end):
        a,b = self.py(start),self.py(end)
        exact = self.value[a:b]
        require(0<len(exact)<=MAX_QUOTE and exact==exact.strip() and
                not UNSAFE.search(exact) and not exact.startswith('=') and not exact.endswith('='),
                400,'selection')
        # Preserve context even for a quote that was initially unique. It
        # can be duplicated after the next edit. Two means "more than one".
        multiple = self.value.find(exact)!=a or self.value.find(exact,a+1)>=0
        return dict(version=1,kind='text',start=start,end=end,exact=exact,
                    documentHash=self.digest,occurrences=2 if multiple else 1,
                    prefix=self.value[max(0,a-64):a],suffix=self.value[b:b+64])

    def locate(self, quote, anchor=None):
        """Never choose the first of several occurrences. An anchor on a
        different rendering (HTML text nodes, Markdown) is evidence only
        when it agrees with the quote and distinguishes exactly one place.
        """
        if not isinstance(quote,str) or not 0<len(quote)<=MAX_QUOTE:
            return
        anchor = anchor or {}
        if (not isinstance(anchor,dict) or anchor.get('kind','text')!='text' or
                any(type(anchor.get(k,'')) is not str for k in ('prefix','suffix','exact')) or
                type(anchor.get('occurrences',1)) is not int):
            return
        exact = anchor.get('exact') or quote
        if ''.join(exact.split())!=''.join(quote.split()):
            return
        if anchor.get('documentHash')==self.digest:
            try:
                a,b = self.py(anchor.get('start')),self.py(anchor.get('end'))
            except (ValueError,Refusal):
                return
            if self.value[a:b]==exact:
                return self.js(a),self.js(b)
            return
        needle = norm(quote)
        if not needle:
            return
        # Match only actual words/punctuation, never fuzzy offsets.
        if self.spaces is None:
            self.spaces=re.sub(r'\s',' ',self.value)
        text=self.spaces
        before=norm(anchor.get('prefix',''))[-64:]
        after=norm(anchor.get('suffix',''))[:64]
        first=match=None
        hits=0
        for a in occurrences(text,needle):
            hits+=1
            b=a+len(needle)
            first=(a,b)
            if not before and not after:
                if hits>1:return
                continue
            left=self.value[max(0,a-130):a]
            right=self.value[b:b+130]
            # Desktop HTML anchors use concatenated text nodes. Try both
            # explicit paragraph boundaries and adjacent text nodes, but
            # never ignore a difference within a word or sentence.
            if any((not before or norm(left.replace('\n',sep)).endswith(before)) and
                   (not after or norm(right.replace('\n',sep)).startswith(after))
                   for sep in (' ','')):
                if match:return
                match=(a,b)
        pos=first if hits==1 and anchor.get('occurrences',1)<=1 else match
        if pos:
            return self.js(pos[0]),self.js(pos[1])
