"""Build read-only star editions off the request thread; no raw source on the reader."""
import base64
from collections import defaultdict
import errno
import json
import os
import secrets
import time

from mobile_store import hex_id
from reader_service import fold, summary
from shelf_raster import Rasterizer
from shelf_snapshot import check_limits, check_path, edition, frames_for
from star_source import StarVault, TEXT, chinese, illustration, nfc, paragraph_match, sha, work
from transport import MAX_MESSAGE, encode, require
from vault_source import SourceIssue, allow_materialize, anchor, key

# Missing metadata during sync is not a deletion. Only count independent,
# complete checks of the original, healthy library with the same parent.
MISSING_GRACE = 24 * 3600
RECHECK_MISSING = 300


def forget(table,uid):
    item=table['stars'].pop(uid)
    table['rev']+=1
    table['removed'][key(nfc(item['path']))]=table['rev']


def trim(table):
    """Revoke immediately, without waiting for cloud I/O or a background job."""
    active=table['stars']
    rows=table['rows']
    groups=[]
    keep=set()
    for g in table['groups']:
        members=[uid for uid in g['members'] if uid in active]
        if not members:
            continue
        paths={active[i]['path'] for i in members}
        allowed=[p for p in [g['path']]+g['previous'] if p in paths or work(p)[1]]
        if not allowed:
            # A different original in the same family still needs a fresh check.
            continue
        groups.append(group(active,members,allowed[0],allowed[1:]))
        keep.update(allowed)
        for p in allowed:
            keep.update(rows[p].get('links',[]))
    table['groups']=sorted(groups,key=lambda g:g['order'],reverse=True)
    table['rows']={p:r for p,r in rows.items() if p in keep}


def group(stars,members,path,previous):
    order=max([stars[uid]['at'],stars[uid]['rev']] for uid in members)
    return dict(members=members,path=path,previous=previous,order=order)


def resolve_moves(vault,table,now,stop):
    missing={}
    for uid,item in table['stars'].items():
        if not item.get('identity'):
            continue
        try:
            if vault.spec(item['path'])['identity']==item['identity']:
                item.pop('absent',None)
                continue
        except (OSError,SourceIssue) as exc:
            # A cloud placeholder is not a move. Let identify retry the exact
            # granted path, without walking the library to look for a rename.
            if isinstance(exc,OSError) and exc.errno==errno.EDEADLK:
                continue
        if now>=item.get('absent',{}).get('next',0):
            missing[item['identity']]=uid
    if not missing:
        return
    try:
        found={identity:p for p,identity in vault.walk(stop) if identity in missing}
    except (OSError,SourceIssue):
        return
    for identity,uid in missing.items():
        item=table['stars'][uid]
        old=item['path']
        try:
            if identity in found:
                new=found[identity]
                spec=vault.spec(new)
                if spec['identity']!=identity or spec['kind']!=item['kind']:
                    continue
                item.pop('absent',None)
                if old!=new:
                    if any(nfc(s['path'])==nfc(new) and k!=uid for k,s in table['stars'].items()):
                        continue
                    table['rev']+=1
                    table['removed'][key(nfc(old))]=table['rev']
                    item.update(path=new)
                continue
            # File Provider can make a parent unavailable. Only ENOENT or an
            # unrelated, verified replacement at a still healthy parent counts.
            with vault.root() as root,vault.directory(root,old.rpartition('/')[0]) as (fd,_):
                if anchor(os.fstat(fd))!=item['parent']:
                    continue
                try:
                    info=os.stat(old.rpartition('/')[2],dir_fd=fd,follow_symlinks=False)
                except FileNotFoundError:
                    pass
                else:
                    if anchor(info)==identity:
                        continue
            absent=item.setdefault('absent',dict(since=now))
            absent['next']=now+RECHECK_MISSING
            if now-absent['since']>=MISSING_GRACE:
                forget(table,uid)
        except (OSError,SourceIssue):
            continue


class Export:
    def __init__(self,table,copies,registry,stop,now):
        self.vault=StarVault(table['vault'],registry)
        self.table,self.copies,self.stop,self.now=table,copies,stop,now
        self.raster=Rasterizer()
        self.cache={}
        self.current={}
        self.originals={}
        self.raw_bytes=0
        self.related={}

    def _metadata(self,check,*args):
        # A dataless ancestor can block a lookup before read_checked runs.
        # Retry one exact, authorized path, including all root and link checks.
        # Never enable downloads during listing, pairing or version discovery.
        try:
            return check(*args)
        except OSError as exc:
            if exc.errno!=errno.EDEADLK:
                raise
        if self.stop():
            raise SourceIssue('cancelled')
        with allow_materialize():
            return check(*args)

    def material(self,path,spec=None):
        check_path(path)
        if self.stop():
            raise SourceIssue('cancelled')
        if path in self.cache:
            return self.cache[path]
        spec=spec or self._metadata(self.vault.spec,path)
        old=self.table['rows'].get(path)
        if old and old.get('pictureFormat') and old['spec']==spec and (old.get('screened') or spec['kind'] not in TEXT):
            # A missing or partially written blob never counts as ready.
            try:
                for digest in old['copies']:
                    self.copies.load(digest)
                row=self.copies.with_layout(path,dict(old),lambda: self.vault.read_star(path,spec))
            except (OSError,SourceIssue):
                old=None
        if not old or not old.get('pictureFormat') or old['spec']!=spec or (not old.get('screened') and spec['kind'] in TEXT):
            original=self.originals.pop(path,None)
            if original and original[0]==spec['stamp']:
                raw=original[1]
            else:
                raw=self.vault.read_star(path,spec)
            row=self.copies.render(path,spec,raw,self.raster,self.stop)
            row['hash']=sha(raw)
            if old and old['spec']['identity']==spec['identity']:
                row['id']=old['id']
                if old['copies']==row['copies'] or old.get('hash')==row['hash']:
                    row['seed']=old['seed']
        self.cache[path]=row
        return row

    def ready(self,path):
        def checked(p):
            # Automatic editions and inline images are also file-bound. Keep
            # the pin across a missing-file scan, even after the copy is gone.
            if p in self.clicked:
                return self.material(p)
            spec=self._metadata(self.vault.spec,p)
            name=key(nfc(p))
            if self.related.get(name,spec['identity'])!=spec['identity']:
                raise SourceIssue('changed')
            row=self.material(p,spec)
            if row['spec']!=spec:
                raise SourceIssue('stale')
            self.related[name]=spec['identity']
            return row
        row=checked(path)
        if row['spec']['kind'] in TEXT:
            text=json.loads(self.copies.load(row['copies'][0]))
            if path not in self.clicked and not chinese(text):
                raise SourceIssue('format')
            links=[]
            for ref,_ in text['images']:
                if ref in links or not illustration(path,ref):
                    continue
                try:
                    checked(ref)
                    links.append(ref)
                except (OSError,SourceIssue):
                    # A broken illustration cannot grant another file by basename.
                    continue
            if (text['images'] and not links and not row.get('inline') and len(text['blocks'])==1
                    and text['blocks'][0]['text']==row['title']):
                raise SourceIssue('empty')
            row['links']=links
        return row

    def identify(self,item):
        path=item['path']
        spec=self._metadata(self.vault.spec,path)
        if item.get('identity') and spec['identity']!=item['identity']:
            raise SourceIssue('changed')
        if item.get('blocked')==spec['stamp'] and item.get('issue') in ('private','different','format'):
            raise SourceIssue(item['issue'])
        if item.get('stamp')!=spec['stamp']:
            try:
                raw=self.vault.read_star(path,spec)
            except SourceIssue as exc:
                if exc.reason in ('private','format'):
                    item['blocked']=spec['stamp']
                raise
            digest=sha(raw)
            if not item.get('identity') and digest!=item['hash']:
                item['blocked']=spec['stamp']
                raise SourceIssue('different')
            # Check private markers even for a clicked source which will be
            # superseded by a translation, never just the replacement.
            if spec['kind'] in TEXT:
                from shelf_text import extract
                extract(path,spec['kind'],raw)
            item.update(identity=spec['identity'],kind=spec['kind'],parent=spec['parent'],
                        stamp=spec['stamp'],hash=digest)
            item.pop('blocked',None)
            if len(raw)+self.raw_bytes<=8<<20:
                self.originals[path]=(spec['stamp'],raw)
                self.raw_bytes+=len(raw)
        return spec

    def choose(self,uids,old):
        stars=self.table['stars']
        clicked=[stars[u]['path'] for u in uids]
        self.clicked=set(clicked)
        self.related={}
        for u in uids:
            self.related.update(stars[u].get('related',{}))
        family=work(clicked[0])[0]
        candidates=defaultdict(list)
        previous=[] if not old else [old['path']]+old['previous']
        # Only keep a former edition when still eligible and still the same file.
        retained=[]
        for p in previous:
            if work(p)[0]!=family or (p not in clicked and not work(p)[1]):
                continue
            try:
                if self.vault.spec(p)['identity']==self.table['rows'][p]['spec']['identity']:
                    self.ready(p)
                    retained.append(p)
            except (OSError,SourceIssue):
                continue
        try:
            options=self.vault.versions(clicked[0])
        except OSError:
            options=[]
        for p,rank in options:
            candidates[rank].append(p)
        choice=None
        for rank in (2,1):
            paths=candidates[rank]
            if len(paths)>1:
                choice=retained[0] if retained else None
                break
            if not paths:
                continue
            p=paths[0]
            try:
                oldrow=self.table['rows'].get(p)
                spec=self.vault.spec(p)
                if (oldrow and p not in clicked and
                        spec['identity']!=oldrow['spec']['identity']):
                    continue
                row=self.ready(p)
                if chinese(json.loads(self.copies.load(row['copies'][0]))):
                    choice=p
                    break
            except (OSError,SourceIssue,ValueError):
                continue
        if choice is None:
            for p in retained+clicked:
                try:
                    self.ready(p)
                    choice=p
                    break
                except (OSError,SourceIssue):
                    continue
        if not choice:
            raise SourceIssue('pending')
        # At most one earlier edition per rank. Other drafts are never offered.
        older=[]
        ranks={work(choice)[1]}
        for p in retained:
            rank=work(p)[1]
            if rank not in ranks:
                ranks.add(rank)
                older.append(p)
        for p in [choice]+older:
            self.current[p]=self.cache[p]
            for img in self.cache[p].get('links',[]):
                self.current[img]=self.cache[img]
        for u in uids:
            stars[u]['related']=self.related
        return group(stars,uids,choice,older)

    def run(self):
        table=self.table
        with self.vault.root():
            pass
        resolve_moves(self.vault,table,self.now,self.stop)
        stars=table['stars']
        by_work=defaultdict(list)
        specs={}
        existing={uid:g for g in table['groups'] for uid in g['members']}
        for uid,item in stars.items():
            if self.stop():
                raise SourceIssue('cancelled')
            try:
                specs[item['path']]=self.identify(item)
                by_work[work(item['path'])[0]].append(uid)
                item.pop('issue',None)
            except (OSError,SourceIssue) as exc:
                item['issue']='missing' if isinstance(exc,FileNotFoundError) else getattr(exc,'reason','pending')
        groups=[]
        try:
            for members in by_work.values():
                try:
                    old=next((existing[u] for u in members if u in existing),None)
                    groups.append(self.choose(members,old))
                except (OSError,SourceIssue) as exc:
                    for u in members:
                        stars[u]['issue']=getattr(exc,'reason','pending')
            check_limits(self.current)
            for p,spec in specs.items():
                self._metadata(self.vault.verify_one,p,spec)
            for path,row in self.current.items():
                if self.stop():
                    raise SourceIssue('cancelled')
                self._metadata(self.vault.verify_one,path,row['spec'])
            table.update(groups=sorted(groups,key=lambda g:g['order'],reverse=True),rows=self.current)
        finally:
            self.raster.close()


class StarPublication:
    def __init__(self,table,copies):
        self.vault=table.get('vault')
        self.rows=table['rows']
        self.copies=copies
        self.books=[]
        self.lookup={}
        self.assets={}
        self.pictures={}
        self.search={}
        self.entries={}
        self.ready=set()
        check_limits(self.rows)
        for g in table['groups']:
            paths=[g['path']]+g['previous']
            editions=[]
            for p in paths:
                row=self.rows[p]
                # Resolve media only within this edition's own approval list.
                allowed={ref:self.rows[ref] for ref in row.get('links',[])}
                allowed[p]=row
                book=edition(allowed,p,copies,self.pictures)
                main=book['id']
                if main in self.lookup or not hex_id(main,24):
                    raise SourceIssue('corrupt')
                if row['spec']['kind'] in TEXT:
                    book['label']+=('',' · 中译',' · 修订中译')[work(p)[1]]
                book['starred']=True
                brief=dict(summary(book),starred=True)
                self.lookup[main]=brief
                self.entries[main]=(book,editions)
                editions.append(main)
                for img in allowed.values():
                    for asset,digest in frames_for(img):
                        self.assets['/media/'+asset]=digest
                if p==g['path']:
                    self.books.append(brief)
                    text=' '.join(b['text'] for b in book['blocks'])
                    self.search[main]=fold(' '.join((book['title'],book['label'],text)))
            self.books[-1]['editions']=[dict(id=uid,version=self.lookup[uid]['version']) for uid in editions[1:]]
            self.ready.update(g['members'])

    def detail(self,identifier,points):
        item,editions=self.entries[identifier]
        book=dict(item)
        def point(uid):
            p=points.get(uid)
            if p and p['version']==self.lookup[uid]['version']:
                return p
        own=point(identifier)
        if own:
            book['start']=own['position']
        if len(editions)>1:
            first=editions[0]
            others=[i for i in editions if i!=identifier]
            prior=max(others,key=lambda i:(point(i) or {}).get('rev',0))
            other=prior if identifier==first else first
            p=point(other)
            if identifier==first and p and not own:
                matched=paragraph_match(self.entries[other][0]['blocks'],book['blocks'],p['position'])
                if matched is not None:
                    book['start']=matched
            book['alternate']=dict(id=other,version=self.lookup[other]['version'],
                                   label='阅读新版' if other==first else
                                   ('继续读原文' if p else '阅读原文') if '中译' not in self.lookup[other]['label']
                                   else ('继续读上一版' if p else '阅读上一版'))
        return book


class Combined:
    """Only brief public summaries and opaque IDs cross the sandbox boundary."""
    def __init__(self,stars,directory,store):
        from reading_points import peers
        self.stars,self.directory,self.store=stars,directory,store
        self.twins=peers(stars,directory)
        self.revision=secrets.token_hex(12)
        self.books=stars.books+(directory.books if directory else [])
        self.lookup={**stars.lookup,**(directory.lookup if directory else {})}
        self.aliases=[s for uid,s in stars.lookup.items() if uid not in stars.search]
        if (len(self.lookup)!=len(self.books)+len(self.aliases) or
                len(encode([self.books,self.aliases]))>MAX_MESSAGE-(1<<16)):
            raise SourceIssue('capacity')

    def fetch(self,kind,identifier):
        require(type(identifier) is str)
        if kind=='search':
            require(len(identifier)<=100)
            terms=fold(identifier).split()
            found=[uid for uid,text in self.stars.search.items() if all(t in text for t in terms)]
            return dict(ids=found+(self.directory.fetch(kind,identifier)['ids'] if self.directory else []))
        if kind=='book' and identifier in self.stars.lookup:
            return dict(book=self.stars.detail(identifier,self.store.data.get('starPoints',{})))
        if kind=='media' and identifier in self.stars.assets:
            try:
                image=self.stars.copies.load(self.stars.assets[identifier],6<<20)
                return dict(image=base64.b64encode(image).decode('ascii'))
            except (OSError,ValueError):
                require(False,404,'missing')
        require(self.directory,404,'missing')
        return self.directory.fetch(kind,identifier)
