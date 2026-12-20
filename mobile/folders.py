"""Local-only folder selection, sealed previews, revocation and incremental refresh."""
from collections import Counter
import json
import os
from pathlib import Path
import secrets
import threading
import time

from shelf_snapshot import (Copies, MAX_MANIFEST, Publication, admin_rows, edition,
                            page_id, project)
from transport import Refusal, encode, require
from vault_source import (SourceIssue, Vault, discover, owner, parts, pick_vault, registry_path)

REVIEW_SECONDS = 900
SYNC_SECONDS = 60
FIELDS = {'sources':set(), 'pick':set(), 'list':{'vault','folder'},
          'preview':{'vault','rules','revision'},'job':{'ticket'},
          'book':{'ticket','id'}, 'cancel':{'ticket'},
          'publish':{'ticket','exclude'}, 'remove':{'revision','id'}, 'sync':{'revision'}}


class Folders:
    def __init__(self,app,registry=None):
        self.app = app
        self.registry = registry or registry_path()
        self.copies = Copies(app.store.root)
        self.known, self.branches = {}, {}
        self.current = None
        self.published = None
        self.problem = ''
        self.checked = 0
        self.skipped = {}
        self.next_check = 0
        self.job = None
        self.outcome = None
        self.worker = None
        self.running = False
        self.serial = threading.Lock()
        self.gc_lock = threading.Lock()
        self.collect = False
        self.epoch = 0

    @property
    def active(self):
        return bool(self.app.store.data.get('publication'))

    def restore(self):
        """Do not open any original vault until a folder publication exists."""
        self.collect = True
        if not self.active:
            return
        try:
            manifest=json.loads(self.copies.load(self.app.store.data['publication'],MAX_MANIFEST))
            if not isinstance(manifest,dict):
                raise SourceIssue('corrupt')
            for k in ('vault','rules','rows','excluded','pins'):
                if not isinstance(manifest.get(k),dict):
                    raise SourceIssue('corrupt')
            self.current=manifest
        except (OSError,ValueError,TypeError):
            self.problem='corrupt'
            self.collect=False

    def reset_admin(self):
        self.known, self.branches = {}, {}
        self.outcome=None
        self.cancel()

    def cancel(self):
        if self.job:
            self.job=None
            self.collect=True

    def valid(self,job):
        return (self.job is job and not self.app.stop.is_set() and
                job['revision']==self.app.revision and job['session']==self.app.admin_session
                and time.time()<min(job['expires'],self.app.deadline))

    def ticket(self,ticket,phase=None):
        job=self.job
        require(job and self.valid(job) and job['ticket']==ticket and
                (not phase or job['phase']==phase),409,'stale')
        return job

    def state(self):
        manifest=self.current
        pub=self.published
        scopes=pub.scopes if pub else Counter()
        rules=[] if not manifest else [dict(path=p,count=scopes[p],**r) for p,r in manifest['rules'].items()]
        record=manifest['vault'] if manifest else None
        return dict(active=self.active, vault=record['id'] if record else '',
                    name=Path(record['path']).name if record else '', rules=rules,
                    count=len(pub.books) if pub else 0, problem=self.problem,
                    checked=self.checked, syncing=self.running, skipped=self.skipped,
                    excluded=len(manifest['excluded']) if manifest else 0)

    def _sources(self,action,args,token):
        with self.app.lock:
            existing=self.current
            if action=='list':
                record=self.record(args['vault'])
                uid=args['folder']
                require(type(uid) is str)
                path=self.path(record,uid) if uid else ''
        try:
            if action=='list':
                rows=Vault(record,self.registry).folders(path,uid or None)
            else:
                records=discover(self.registry)
                registered=list(records.values())
                if existing:
                    saved=existing['vault']
                    records[saved['id']]=saved
                if action=='pick':
                    picked=pick_vault()
                    same=next((r for r in registered if r['path']==picked['path']),None)
                    record=same or picked
                    records[record['id']]=record
        except SourceIssue as exc:
            raise Refusal(409,exc.reason) from None
        except (OSError,ValueError):
            raise Refusal(409,'unavailable') from None
        with self.app.lock:
            require(self.app.authorized(token),401,'unauthorized')
            if action=='list':
                self.branches.update({(record['id'],r['id']):r['path'] for r in rows})
                return dict(rows=rows)
            self.known.update(records)
            if existing:
                self.branches.update({(existing['vault']['id'],r['id']):p
                                      for p,r in existing['rules'].items()})
            names=Counter(Path(r['path']).name for r in records.values())
            return dict(vaults=[dict(id=uid,name=Path(r['path']).name,
                                     source=r['path'] if names[Path(r['path']).name]>1 else '')
                                for uid,r in records.items()],
                        chosen=record['id'] if action=='pick' else '')

    def record(self,uid):
        require(type(uid) is str and uid in self.known,409,'unknown')
        return self.known[uid]

    def path(self,record,uid):
        require(type(uid) is str and (record['id'],uid) in self.branches,409,'unknown')
        return self.branches[(record['id'],uid)]

    def rules(self,record,items):
        require(type(items) is list and 0<len(items)<=512)
        rules={}
        for row in items:
            require(type(row) is dict and row.keys()=={'id','deep','auto','include'} and
                    all(type(row[k]) is bool for k in ('deep','auto','include')))
            path=self.path(record,row['id'])
            require(path not in rules and (row['include'] or (not row['deep'] and not row['auto'])))
            parts(path)
            rules[path]=dict(row)
        require(any(r['include'] for r in rules.values()))
        for path in rules:
            for i,c in enumerate(path):
                if c=='/' and path[:i] in rules:
                    require(rules[path[:i]]['include'])
        return rules

    def post(self,action,args,token):
        a=self.app
        with a.lock:
            require(not a.stop.is_set() and not a.store.failed.is_set(),503,'unavailable')
            require(a.authorized(token),401,'unauthorized')
            require(action in FIELDS and args.keys()==FIELDS[action])
            if 'revision' in args:
                require(args['revision']==a.revision,409,'stale')
            if action=='job' and self.outcome and self.outcome[0]==args['ticket']:
                return self.outcome[1]
            if 'ticket' in args:
                job=self.ticket(args['ticket'])
            if action=='cancel':
                self.cancel()
                return {'ok':True}
            if action=='job':
                if job['phase']=='review':
                    return job['result']
                return dict(phase=job['phase'],count=job.get('count',0),
                            total=job.get('total',0),error=job.get('error',''))
            if action=='book':
                return self.preview_book(args)
            if action=='preview':
                record=self.record(args['vault'])
                require(not a.stars.active or record==a.stars.vault,409,'different-vault')
                rules=self.rules(record,args['rules'])
                self.cancel()
                self.outcome=None
                a.preview=None
                job=dict(ticket=secrets.token_urlsafe(24),phase='scanning',session=a.admin_session,
                         expires=a.deadline,revision=a.revision)
                self.job=job
                previous=self.current if self.current and self.current['vault']==record else {}
                self.launch(self.scan,job,record,rules,previous)
                return dict(ticket=job['ticket'])
            if action=='publish':
                job=self.ticket(args['ticket'],'review')
                exclude=args['exclude']
                require(type(exclude) is list and len(exclude)<=len(job['paths']) and
                        all(type(uid) is str and uid in job['paths'] for uid in exclude))
                job['phase']='publishing'
                self.launch(self.publish,job,{job['paths'][uid] for uid in exclude})
                return dict(ticket=job['ticket'])
            if action=='remove':
                self.remove(args['id'])
                return dict(ok=True)
            if action=='sync':
                require(self.current and not self.job,409,'stale')
                self.next_check=0
                self.tick()
                return dict(ok=True)
        return self._sources(action,args,token)

    def launch(self,fn,*args):
        # Serialize exports, never block the app's session or revocation locks
        # while traversing File Provider or converting a PDF.
        def wrapper():
            with self.serial:
                if not self.app.stop.is_set():
                    fn(*args)
        self.worker=threading.Thread(target=wrapper,daemon=True)
        self.worker.start()

    def finish(self):
        if self.worker:
            self.worker.join(timeout=3)

    def scan(self,job,record,rules,old):
        def progress(n,total):
            job.update(count=n,total=total)
        try:
            manifest,issues=project(self.copies,record,rules,old,False,self.registry,
                                    lambda:not self.valid(job),progress)
            rows=manifest['rows']
            assets={page_id(r,i):h for r in rows.values() if r['spec']['kind'] in ('gallery','pdf')
                    for i,h in enumerate(r['copies'])}
            previous=old.get('rows',{})
            result=dict(phase='review',items=admin_rows(manifest,issues,previous),
                        issues=[dict(path=p,reason=v) for p,v in issues.items()],
                        removed=sum(1 for p in previous if p not in rows),
                        scopes=[dict(path=p,**r) for p,r in rules.items()])
            with self.app.lock:
                if self.valid(job):
                    job.update(phase='review',manifest=manifest,result=result,
                               paths={r['id']:p for p,r in rows.items()},assets=assets,
                               expires=time.time()+REVIEW_SECONDS)
        except Exception as exc:
            self.error(job,exc)

    def error(self,job,exc):
        with self.app.lock:
            if self.job is job:
                reason=exc.reason if isinstance(exc,SourceIssue) else 'unavailable'
                self.outcome=(job['ticket'],dict(phase='error',error=reason))
                self.cancel()
            self.collect=True

    def preview_book(self,args):
        job=self.ticket(args['ticket'],'review')
        uid=args['id']
        require(type(uid) is str and uid in job['paths'],404,'missing')
        rows=job['manifest']['rows']
        book=edition(rows,job['paths'][uid],self.copies)
        owners={page_id(r,0):r['id'] for r in rows.values() if r['spec']['kind']=='gallery'}
        book.pop('cover',None)
        for img in book['media']:
            asset=img['url'].split('/')[-1]
            img['url']='/api/admin/folder-media/'+asset
            if asset in owners:
                img['owner']=owners[asset]
        return dict(book=book)

    def media(self,path,token):
        with self.app.lock:
            require(self.app.authorized(token),401,'unauthorized')
            job=self.job
            require(job and self.valid(job) and job['phase']=='review',404,'missing')
            digest=job['assets'].get(path.removeprefix('/api/admin/folder-media/'))
            require(digest,404,'missing')
        def valid():
            with self.app.lock:
                return self.app.authorized(token) and self.valid(job) and job['phase']=='review'
        return 'image/jpeg',self.copies.load(digest,6<<20),valid

    def publish(self,job,excluded):
        try:
            manifest=job['manifest']
            rows={p:r for p,r in manifest['rows'].items() if p not in excluded}
            approved_ids={r['spec']['identity'] for r in rows.values()}
            blocked={p:uid for p,uid in manifest['excluded'].items()
                     if p not in manifest['rows'] and uid not in approved_ids}
            blocked.update({p:manifest['rows'][p]['spec']['identity'] for p in excluded})
            manifest=dict(manifest,rows=rows,excluded=blocked)
            pub,digest=self.prepare(manifest)
            Vault(manifest['vault'],self.registry).verify(rows,manifest['rules'],lambda:not self.valid(job))
            with self.app.lock:
                if self.valid(job):
                    self.activate(pub,digest)
                    self.skipped=dict(Counter(i['reason'] for i in job['result']['issues']))
                    self.outcome=(job['ticket'],dict(phase='published',count=len(rows)))
                    self.cancel()
        except Exception as exc:
            self.error(job,exc)

    def prepare(self,manifest):
        pub=Publication(manifest,self.copies)
        data=encode(manifest)
        if len(data)>MAX_MANIFEST:
            raise SourceIssue('capacity')
        return pub,self.copies.save(data)

    def activate(self,pub,digest):
        # Called with the controller lock. A stale reader revision loses access
        # before swapping the in-memory index. Never hold the broker lock over IPC.
        a=self.app
        require(not pub or not a.stars.active or pub.manifest['vault']==a.stars.vault,409,'different-vault')
        a.display(pub,a.stars.published,publication=digest)
        self.published=pub
        self.epoch+=1
        a.revision=pub.revision if pub else secrets.token_hex(12)
        a.selection,a.grants,a.preview=[],{},None
        self.current=pub.manifest if pub else None
        self.collect=True
        self.checked=int(time.time())
        self.next_check=time.monotonic()+SYNC_SECONDS
        self.problem=''

    def remove(self,uid):
        require(type(uid) is str and self.active,409,'stale')
        self.cancel()
        if uid=='all':
            self.activate(None,None)
            self.skipped={}
            return
        m=self.current
        require(m,409,'unavailable')
        path=next((p for p,r in m['rules'].items() if r['id']==uid and r['include']),None)
        require(path,404,'missing')
        rules={p:r for p,r in m['rules'].items() if not (p==path or p.startswith(path+'/'))}
        if not any(r['include'] for r in rules.values()):
            self.activate(None,None)
            self.skipped={}
            return
        if owner(rules,path+'/item'):
            rules[path]=dict(id=uid,include=False,auto=False,deep=False)
        updated=dict(m,rules=rules,rows={p:r for p,r in m['rows'].items() if owner(rules,p)},
                     pins={p:m['pins'][p] for p in rules},
                     excluded={p:k for p,k in m['excluded'].items() if owner(rules,p)})
        with self.gc_lock:
            if not self.published:
                # Revoking part of a suspended shelf must never make the rest
                # readable before its sources have been revalidated.
                digest=self.copies.save(encode(updated))
                self.app.display(None,self.app.stars.published,publication=digest)
                self.epoch+=1
                self.app.revision=secrets.token_hex(12)
                self.current=updated
                self.collect=True
                self.next_check=0
            else:
                self.activate(*self.prepare(updated))

    def hold(self,problem):
        a=self.app
        self.problem=problem
        if self.published:
            self.published=None
            a.revision=secrets.token_hex(12)
            a.display(None,a.stars.published)

    def tick(self):
        # Caller holds app.lock. Keep the Tailscale health check independent.
        if self.job and not self.valid(self.job):
            self.cancel()
        if self.running or self.app.stop.is_set():
            return
        due=self.current and time.monotonic()>=self.next_check
        # A preview left open on the Mac must not suppress scheduled withdrawal.
        if self.job and (self.job['phase']!='review' or not due):
            return
        if not due and not self.collect:
            return
        self.running=True
        self.launch(self.maintenance,self.epoch,self.current,bool(due))

    def maintenance(self,epoch,current,due):
        a=self.app
        def obsolete():
            job=self.job
            return epoch!=self.epoch or a.stop.is_set() or (job and job['phase']!='review')
        try:
            if obsolete():
                return
            with self.gc_lock:
                if self.collect and not self.job and not obsolete():
                    self.copies.collect(a.store.data.get('publication'),current['rows'] if current else {})
                    self.collect=False
            if not due:
                return
            record=current['vault']
            rules=current['rules']
            result,issues=project(self.copies,record,rules,current,True,self.registry,
                                  obsolete,lambda *_:None)
            if obsolete():
                return
            change=result!=current or not self.published
            if change:
                pub,digest=self.prepare(result)
            with a.lock:
                if not obsolete():
                    if change:
                        self.cancel()
                        self.activate(pub,digest)
                    self.problem=''
                    self.checked=int(time.time())
                    self.skipped=dict(Counter(issues.values()))
                    self.next_check=time.monotonic()+SYNC_SECONDS
        except Exception as exc:
            with a.lock:
                if not obsolete():
                    self.cancel()
                    self.collect=True
                    self.hold(exc.reason if isinstance(exc,SourceIssue) else 'unavailable')
                    self.next_check=time.monotonic()+SYNC_SECONDS
        finally:
            with a.lock:
                self.running=False
