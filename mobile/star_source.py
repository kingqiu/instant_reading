"""Single-file capabilities for computer stars. No directory publication implied."""
import hashlib
import os
from pathlib import PurePosixPath
import re
import stat
import unicodedata

from vault_source import (Vault, SourceIssue, TYPES, MAX_VISITS, parts, public_name, anchor,
                          hidden, nested_vault, opened, fingerprint, verify_regular)
from shelf_text import SECRETS,markdown_body

TEXT = ('md', 'html')
LANG = re.compile(r'^(?P<base>.+?)[._-](?P<lang>zh(?:[-_.](?:cn|hans))?|cn|en|中文(?:版)?|中译稿?)'
                  r'(?:[._-](?P<edit>edited|revised|修订(?:稿|版)?))?$', re.I)
AUX = re.compile(r'(?:^|[._ -])(?:enriched|index|transcript|translation|summary|note[s]?|'
                 r'reading[-_]guide|digest|outline|edited|reading[-_]note|caption[s]?)(?:$|[._ -])'
                 r'|索引|听写稿|解读|增强|个人笔记|批注|摘要', re.I)
ASSET = re.compile(r'(?:images?|imgs?|assets|illustrations|figures?|图片|配图|插图)'
                   r'(?:[._-](?:zh(?:[._-](?:cn|hans))?|cn|en))?$',re.I)
NOTE = re.compile(r'''(?im)^(?:type\s*:\s*["']?reading-note\b|source_vault_path\s*:|###\s+ann_\w+)''')
DENIED_HTML = re.compile(r'''(?is)<meta\b(?=[^>]*\bname\s*=\s*["']?(?:private|sensitive|draft)\b)'''
                         r'''(?=[^>]*\bcontent\s*=\s*["']?(?:true|yes|1)\b)|<meta\b'''
                         r'''(?=[^>]*\bname\s*=\s*["']?(?:publish|mobile|share)\b)'''
                         r'''(?=[^>]*\bcontent\s*=\s*["']?(?:false|no|0)\b)''')
HAN = re.compile(r'[\u3400-\u9fff]')
EN = re.compile(r'[a-zA-Z]{2,}')
DIGEST = re.compile('[a-f0-9]{64}')


def nfc(value):
    return unicodedata.normalize('NFC', value)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def work(path):
    """Only an explicit language suffix relates versions to one source stem.
    Keep case and the parent path. Never use title, recency or list groups.
    """
    f=PurePosixPath(path)
    if TYPES.get(f.suffix.lower()) not in TEXT:
        return ('single',nfc(path)),0
    match=LANG.fullmatch(f.stem)
    base,rank=f.stem,0
    if match:
        base=match['base']
        if match['lang'].lower()!='en':
            rank=2 if match['edit'] else 1
        elif match['edit']:
            return ('single',nfc(path)),0
    if not base.strip() or AUX.search(base) or LANG.fullmatch(base):
        return ('single',nfc(path)),0
    return ('text',nfc(str(f.parent)),nfc(base)),rank


def illustration(article,ref):
    """A literal reference must stay beside the article or in its image subtree."""
    try:
        names=parts(ref)
        directory=parts(article)[:-1]
    except SourceIssue:
        return False
    inside=names[len(directory):-1]
    return (names[:len(directory)]==directory and TYPES.get(PurePosixPath(ref).suffix.lower())=='gallery'
            and (not inside or (ASSET.fullmatch(inside[0]) and len(inside)<=3)))


def allow_text(raw,kind):
    text=raw.decode('utf-8-sig',errors='replace')
    if SECRETS.search(text) or NOTE.search(text) or (kind=='html' and DENIED_HTML.search(text)):
        raise SourceIssue('private')
    if kind=='md':
        markdown_body(text.replace('\r\n','\n').replace('\r','\n'))


def chinese(book):
    # Check the body too. A Chinese headline alone cannot upgrade an English file.
    sample=' '.join(b['text'][:1000] for b in book['blocks'][:40] if b['type']=='p')[:10000]
    count=len(HAN.findall(sample))
    return count>=2 and count*2>=len(EN.findall(sample))


class StarVault(Vault):
    def spec(self,path,*,local_only=False,intent=False):
        segments=parts(path)
        name=segments.pop()
        kind=TYPES.get(PurePosixPath(name).suffix.lower())
        if not kind:
            raise SourceIssue('format')
        directory='/'.join(segments)
        with self.root() as root,self.directory(root,directory) as (fd,uid):
            info=os.stat(name,dir_fd=fd,follow_symlinks=False)
            # An empty cloud stub may be pinned, never read or published.
            verify_regular(info,kind,allow_empty=intent)
            # Never recall an unselected cloud file just to compare two vaults.
            if local_only and getattr(info,'st_flags',0)&getattr(stat,'SF_DATALESS',0x40000000):
                raise SourceIssue('pending')
            return dict(stamp=fingerprint(info),identity=anchor(info),inode=info.st_ino,parent=anchor(os.fstat(fd)),
                        directory=uid,kind=kind,size=info.st_size,modified=info.st_mtime_ns)

    def one(self,path,spec):
        return self.read_checked(path,spec,path.rpartition('/')[0],spec['directory'])

    def read_star(self,path,spec):
        raw=self.one(path,spec)
        if spec['kind'] in TEXT:
            allow_text(raw,spec['kind'])
        return raw

    def verify_one(self,path,spec):
        with self.root() as root:
            self.check(path,spec,root,path.rpartition('/')[0],spec['directory'])

    def versions(self,path):
        group,_=work(path)
        if group[0]!='text':
            return []
        folder=path.rpartition('/')[0]
        with self.root() as root,self.directory(root,folder) as (fd,_):
            candidates=[]
            for name in os.listdir(fd):
                if not public_name(name):
                    continue
                p=folder+'/'+name if folder else name
                key,rank=work(p)
                if group==key and rank:
                    candidates.append((p,rank))
            return sorted(candidates)

    def walk(self,stop=lambda:False,*,modified=False):
        """Bounded metadata only. Used for local discovery and identity recovery.
        An incomplete scan never establishes deletion. Never follow links.
        """
        visited=0
        def descend(fd,path,depth):
            nonlocal visited
            if depth>47:
                raise SourceIssue('large')
            for name in os.listdir(fd):
                visited+=1
                if visited>MAX_VISITS or stop():
                    raise SourceIssue('cancelled')
                if not public_name(name):
                    continue
                p=path+name
                info=os.stat(name,dir_fd=fd,follow_symlinks=False)
                if hidden(info) or stat.S_ISLNK(info.st_mode):
                    continue
                if stat.S_ISDIR(info.st_mode):
                    with opened(fd,name) as sub:
                        if not os.path.samestat(info,os.fstat(sub)):
                            raise SourceIssue('moved')
                        if not nested_vault(sub):
                            yield from descend(sub,p+'/',depth+1)
                elif (stat.S_ISREG(info.st_mode) and info.st_nlink==1 and
                      TYPES.get(PurePosixPath(name).suffix.lower())):
                    if modified:
                        yield p,anchor(info),int(info.st_mtime*1000)
                    else:
                        yield p,anchor(info)
        with self.root() as root:
            yield from descend(root,'',0)


def paragraph_match(left,right,position):
    """Conservative cross-language alignment using two nearby literal anchors."""
    def anchors(blocks):
        unique={}
        for i,b in enumerate(blocks):
            if b['type']!='p':
                continue
            text=' '.join(b['text'].split())
            tokens=re.findall(r'[A-Za-z][A-Za-z0-9_.-]{3,}|[0-9]+(?:\.[0-9]+)?%?',text)
            keys=[('text',text)] if len(text)>=24 else []
            # Translated verbs and adjectives are not anchors. Match the
            # complete sequence of distinct names and identifiers instead.
            names=tuple(t for t in tokens if re.search('[A-Z0-9]',t))
            if (len(set(names))>=3 and sum(bool(re.search('[A-Z]',s)) for s in set(names))>=2
                    and any(re.search('[0-9]',s) for s in names)):
                keys.append(('tokens',names))
            for k in keys:
                unique[k]=None if k in unique else i
        return unique
    a,b=anchors(left),anchors(right)
    pairs=sorted({(i,b[k]) for k,i in a.items() if i is not None and b.get(k) is not None})
    # No crossings, duplicate endpoints or extrapolation by paragraph index.
    before=-1
    maxima=[]
    for _,j in pairs:
        maxima.append(before)
        before=max(before,j)
    after=len(right)
    safe=[]
    for k in reversed(range(len(pairs))):
        i,j=pairs[k]
        if (maxima[k]<j<after and (not k or pairs[k-1][0]!=i)
                and (k+1==len(pairs) or pairs[k+1][0]!=i)):
            safe.append((i,j))
        after=min(after,j)
    for i,j in safe:
        if i==position and any(0<abs(l-i)<=3 and 0<abs(r-j)<=3 and abs((l-i)-(r-j))<=1
                                for l,r in safe):
            return j
    return None
