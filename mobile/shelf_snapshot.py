"""Owner-only read copies and the projection accessible to an approved reader."""
from collections import Counter
import base64
import hashlib
import json
import os
from pathlib import PurePosixPath
import secrets
import shutil
import time

from mobile_store import atomic_write, private_dir, private_file, hex_id
from reader_service import fold, summary
from shelf_raster import Rasterizer
from shelf_text import extract, clean
from transport import encode, require, MAX_MESSAGE
from vault_source import SourceIssue, Vault, owner, key, normalized, parts

MAX_ITEMS = 12000
MAX_TOTAL = 3 << 30
MAX_TEXT = 96 << 20
MAX_MANIFEST = 32 << 20
LABELS = {'md':'Markdown','html':'HTML · 纯文字','gallery':'图片','pdf':'PDF'}


def check_path(path):
    # The annotation archive (including its attachments) is never an
    # article directory. A broad ancestor approval cannot publish it.
    if 'reading-notes' in normalized(path).split('/')[:-1]:
        raise SourceIssue('private')


class Copies:
    def __init__(self,root,subdir='published'):
        self.root=private_dir(root/subdir)

    def load(self, digest, limit=MAX_MESSAGE):
        if not hex_id(digest,64):
            raise SourceIssue('corrupt')
        with os.fdopen(private_file(self.root/digest,os.O_RDONLY),'rb') as stream:
            data=stream.read(limit+1)
        if len(data)>limit or hashlib.sha256(data).hexdigest()!=digest:
            raise SourceIssue('corrupt')
        return data

    def save(self, data):
        name=hashlib.sha256(data).hexdigest()
        try:
            self.load(name,MAX_MANIFEST)
        except (FileNotFoundError,SourceIssue):
            # A plain owner-only blob can be recreated from verified source
            # bytes. Permissions, symlink and hard-link errors still fail shut.
            if shutil.disk_usage(self.root).free < len(data)+(512<<20):
                raise SourceIssue('space')
            atomic_write(self.root/name,data)
        return name

    def collect(self, manifest, entries):
        # Called only when no exporter is writing and no draft uses other blobs.
        keep={manifest}
        for row in entries.values():
            keep.update(row['copies'])
        for name in os.listdir(self.root):
            if hex_id(name,64) and name not in keep:
                (self.root/name).unlink(missing_ok=True)

    def convert(self,vault,path,spec,rules,raster,stop):
        check_path(path)
        raw=vault.read(path,spec,rules)
        return self.render(path,spec,raw,raster,stop)

    def render(self,path,spec,raw,raster,stop):
        check_path(path)
        kind=spec['kind']
        saved=[]
        size=0
        if kind in ('md','html'):
            title,body=extract(path,kind,raw)
            encoded=encode(body)
            if len(encoded)>8<<20:
                raise SourceIssue('large')
            size=len(encoded)
            saved.append(self.save(encoded))
            count=len(body['blocks'])
        else:
            title=clean(PurePosixPath(path).stem)[:180]
            for frame in raster.frames(kind,raw):
                if stop():
                    raise SourceIssue('cancelled')
                size+=len(frame)
                if size>MAX_TOTAL:
                    raise SourceIssue('capacity')
                saved.append(self.save(frame))
            count=len(saved)
        if not title or not count:
            raise SourceIssue('format')
        return dict(id=secrets.token_hex(12),seed=secrets.token_hex(16),spec=spec,title=title,
                    count=count,copies=saved,bytes=size,screened=True)


def check_limits(rows):
    if (len(rows)>MAX_ITEMS or sum(r['bytes'] for r in rows.values())>MAX_TOTAL or
            sum(r['bytes'] for r in rows.values() if r['spec']['kind'] in ('md','html'))>MAX_TEXT):
        raise SourceIssue('capacity')


def project(copies,record,rules,previous,automatic,registry,stop,progress):
    """A full preview or a refresh confined to the explicitly automated scopes."""
    vault=Vault(record,registry)
    entries=previous.get('rows',{})
    excluded={p:uid for p,uid in previous.get('excluded',{}).items() if owner(rules,p)}
    paths={normalized(p) for p in excluded}
    identities=set(excluded.values())
    pins=vault.boundaries(rules,previous)
    incoming,issues=vault.inventory(rules,stop,automatic,pins.values())
    rows={}
    def reuse(path,row):
        check_path(path)
        spec=row['spec']
        if not row.get('screened') and spec['kind'] in ('md','html'):
            # Before R8 the folder exporter stripped front matter, so a
            # cached copy alone cannot tell an article from a personal record.
            # Only recheck that exact approved file, never update a manual
            # publication with different content or change its reader ID.
            title,body=extract(path,spec['kind'],vault.read(path,spec,rules))
            if title!=row['title'] or [hashlib.sha256(encode(body)).hexdigest()]!=row['copies']:
                raise SourceIssue('stale')
            return dict(row,screened=True)
        return row
    if automatic:
        # No newly added or changed manual material can ride along on a sync.
        # A disappeared or changed source loses its old publication.
        with vault.root() as root:
            for path,row in entries.items():
                if stop():
                    raise SourceIssue('cancelled')
                folder=owner(rules,path)
                if folder and not rules[folder]['auto']:
                    try:
                        vault.check(path,row['spec'],root,folder,rules[folder]['id'])
                        rows[path]=reuse(path,row)
                    except (OSError,SourceIssue):
                        issues[path]='manual'
    if len(incoming)>MAX_ITEMS:
        raise SourceIssue('capacity')
    raster=Rasterizer()
    size=sum(row['bytes'] for row in rows.values())
    try:
        for index,(path,spec) in enumerate(incoming.items(),1):
            if stop():
                raise SourceIssue('cancelled')
            progress(index,len(incoming))
            if normalized(path) in paths or spec['identity'] in identities:
                if automatic:
                    continue
                # Show moved or renamed exclusions unchecked on a fresh preview.
                excluded[path]=spec['identity']
            old = entries.get(path)
            try:
                if old and old['spec']==spec:
                    rows[path]=reuse(path,old)
                else:
                    rows[path]=copies.convert(vault,path,spec,rules,raster,stop)
            except SourceIssue as exc:
                if exc.reason in ('cancelled','space','capacity','corrupt'):
                    raise
                issues[path]=exc.reason
                continue
            except OSError:
                issues[path]='unavailable'
                continue
            size+=rows[path]['bytes']
            if size>MAX_TOTAL:
                raise SourceIssue('capacity')
    finally:
        raster.close()
    check_limits(rows)
    vault.verify(rows,rules,stop)
    return dict(vault=record,rules=rules,rows=rows,pins=pins,excluded=excluded),issues


def page_id(row,i):
    return key('img',row['seed'],i)


def edition(rows,path,copies):
    r=rows[path]
    kind=r['spec']['kind']
    book=dict(id=r['id'],kind=kind,title=r['title'],label=LABELS[kind],
              count=r['count'],blocks=[],marks=[],media=[],summary='')
    linked=[]
    if kind in ('md','html'):
        text=json.loads(copies.load(r['copies'][0]))
        book['blocks']=text['blocks']
        book['summary']=next((b['text'][:108] for b in book['blocks'] if b['type']=='p'),'')
        for ref,place in text['images']:
            image=rows.get(ref)
            if image and image['spec']['kind']=='gallery':
                linked.append(image['seed'])
                book['media'].append(dict(url='/media/'+page_id(image,0),caption='',after=place))
    else:
        for i in range(r['count']):
            m=dict(url='/media/'+page_id(r,i),caption=r['title'])
            if kind=='pdf':
                m.update(page=i+1,caption=f'第 {i+1} 页')
            book['media'].append(m)
        if kind=='gallery':
            book['cover']=book['media'][0]['url']
    book['version']=key('view',r['seed'],linked)
    return book


def ordering(rows):
    return sorted(rows,key=lambda p:(-rows[p]['spec']['modified'],p))


def admin_rows(manifest,issues,existing):
    entries=manifest['rows']
    excluded=set(manifest['excluded'])
    return [dict(id=entries[p]['id'],path=p,title=entries[p]['title'],kind=entries[p]['spec']['kind'],
                 count=entries[p]['count'],selected=p not in excluded,
                 change='same' if existing.get(p)==entries[p] else 'edited' if p in existing else 'new')
            for p in ordering(entries)]


class Publication:
    """The RPC boundary accepts only opaque identifiers in the current snapshot.
    No registry, original file, caller-provided pathname or URL is resolved here.
    """
    def __init__(self,manifest,copies):
        self.manifest=manifest
        self.copies=copies
        self.revision=secrets.token_hex(12)
        self.assets={}
        self.lookup={}
        self.books=[]
        self.search={}
        self.paths={}
        self.scopes=Counter()
        rows,rules=manifest['rows'],manifest['rules']
        check_limits(rows)
        labels=Counter(PurePosixPath(p).name for p,r in rules.items() if r['include'])
        titles={}
        for path in sorted(rules):
            if rules[path]['include']:
                name=PurePosixPath(path).name
                titles[path]=name if labels[name]==1 else name+' · '+str(len(titles)+1)
        for path in ordering(rows):
            parts(path)
            scope=owner(rules,path)
            if not scope:
                raise SourceIssue('unsafe')
            r=rows[path]
            book=edition(rows,path,copies)
            uid=book['id']
            if uid in self.paths or not hex_id(uid,24):
                raise SourceIssue('corrupt')
            self.paths[uid]=path
            self.scopes[scope]+=1
            brief=summary(book)
            brief['section']=titles[scope]
            self.books.append(brief)
            self.lookup[uid]=brief
            text=' '.join(b['text'] for b in book['blocks'])
            self.search[uid]=fold(' '.join((book['title'],book['label'],brief['section'],text)))
            if book['kind'] in ('pdf','gallery'):
                for i,digest in enumerate(r['copies']):
                    self.assets['/media/'+page_id(r,i)]=digest
        if len(encode(self.books))>MAX_MESSAGE-(1<<16):
            raise SourceIssue('capacity')

    def fetch(self,kind,identifier):
        require(type(identifier) is str)
        if kind=='search':
            require(len(identifier)<=100)
            terms=fold(identifier).split()
            return dict(ids=[k for k,v in self.search.items() if all(t in v for t in terms)])
        try:
            if kind=='media':
                digest=self.assets.get(identifier)
                require(digest,404,'missing')
                raw=self.copies.load(digest,6<<20)
                return dict(image=base64.b64encode(raw).decode('ascii'))
            require(kind=='book' and identifier in self.paths,404,'missing')
            book=edition(self.manifest['rows'],self.paths[identifier],self.copies)
            require(book['version']==self.lookup[identifier]['version'],404,'missing')
            return dict(book=book)
        except (ValueError,OSError,KeyError):
            require(False,404,'missing')
