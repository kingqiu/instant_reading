"""Private computer star ledger, projection scheduling and local controls."""
import copy
import json
import secrets
import threading
import time
from pathlib import Path

from mobile_store import hex_id
from shelf_snapshot import Copies,MAX_MANIFEST
from star_publication import Export,StarPublication,forget,trim
from star_source import StarVault,nfc,sha,work
from transport import encode,require,Refusal
from vault_source import SourceIssue,key,parts,TYPES
from star_wire import ComputerLink

MAX_STARS=4000
INTERVAL=30


def fresh(record):
    return dict(vault=record,rev=0,stars={},removed={},rows={},groups=[],peer=None)


def apply(table,ops,now):
    """Each add observes a server revision. A later tombstone defeats that add,
    even if the request is re-signed or the machine clock is fast.
    """
    require(type(ops) is list and len(ops)<=64)
    stars=table['stars']
    receipt={}
    for op in ops:
        require(type(op) is dict and op.keys()-{'previous','replace'}=={'path','on','base','at','hash','id'})
        path=op['path']
        parts(path)
        require(type(op['on']) is bool and type(op['base']) is int and 0<=op['base']<=table['rev']
                and type(op['at']) is int and 0<op['at']<10**14
                and (hex_id(op['id'],24) or op['id']=='')
                and (hex_id(op['hash'],64) or (not op['on'] and op['hash']=='')))
        name=key(nfc(path))
        previous=op.get('previous',[])
        require(type(previous) is list and len(previous)<=32 and
                all(hex_id(k,32) and op['on'] for k in previous))
        # A rename must not bypass an intervening cancellation or duplicate an
        # add whose acknowledgement was lost. Only path digests are needed.
        if previous and (any(table['removed'].get(k,-1)>op['base'] for k in previous)
                         or any(key(nfc(s['path'])) in previous for s in stars.values())):
            continue
        if (table['removed'].get(name,-1)>op['base'] and
                not (not op['on'] and op['id'] in stars)):
            continue
        existing=next((uid for uid,s in stars.items() if nfc(s['path'])==nfc(path)),None)
        if 'replace' in op:
            # Update the *same unconfirmed* grant only. A later withdrawal,
            # move, successful match or different target wins over this edit.
            require(op['on'] and op['id'] and type(op['replace']) is int and not previous)
            uid=op['id']
            old=stars.get(uid)
            if (not old or old.get('identity') or old['rev']!=op['replace']
                    or existing not in (None,uid)
                    or TYPES.get(Path(path).suffix.lower())!=TYPES.get(Path(old['path']).suffix.lower())):
                continue
            if old['path']!=path or old['hash']!=op['hash']:
                table['rev']+=1
                if nfc(old['path'])!=nfc(path):
                    table['removed'][key(nfc(old['path']))]=table['rev']
                old.update(path=path,hash=op['hash'],rev=table['rev'])
                old.pop('issue',None)
                old.pop('blocked',None)
            receipt[name]=dict(added=uid)
        elif not op['on']:
            if op['id']:
                existing=op['id'] if op['id'] in stars else None
                if not existing:
                    continue
            if existing:
                forget(table,existing)
            else:
                table['rev']+=1
                table['removed'][name]=table['rev']
            receipt[name]=dict(removed=table['rev'])
        elif not existing:
            require(len(stars)<MAX_STARS,409,'capacity')
            table['rev']+=1
            uid=secrets.token_hex(12)
            stars[uid]=dict(path=path,hash=op['hash'],rev=table['rev'],at=min(op['at'],int(now*1000)))
            receipt[name]=dict(added=uid)
    trim(table)
    return receipt


class StarShelf:
    def __init__(self,app):
        self.app=app
        self.copies=Copies(app.store.root,'favorites')
        self.table=None
        self.published=None
        self.suspended=False
        self.worker=None
        self.collect=False
        self.next_check=0
        self.epoch=0
        self.clock=time.time
        self.link=ComputerLink(self)
        self.problem=''
        self.catalog=None

    @property
    def active(self):
        return bool(self.app.store.data.get('starTable'))

    @property
    def vault(self):
        return self.table['vault'] if self.table else None

    def source(self,record=None):
        return StarVault(record or self.vault,self.app.folders.registry)

    def restore(self):
        self.collect=True
        if not self.active:
            return
        # Verify sources before exposing even the names of recovered copies.
        try:
            data=self.copies.load(self.app.store.data['starTable'],MAX_MANIFEST)
            table=json.loads(data)
            if not isinstance(table,dict) or table.keys()!=fresh(None).keys():
                raise SourceIssue('corrupt')
            if self.app.folders.current and self.app.folders.current['vault']!=table['vault']:
                raise SourceIssue('different-vault')
            self.table=table
        except (OSError,ValueError,KeyError,TypeError):
            self.collect=False
            self.problem='corrupt'
        self.suspended=True
        self.published=StarPublication(fresh(None),self.copies)
        # Do not reset saved points until a verified version is available.
        self.app.store.published=self.empty_view()
        self.app.command('replace',directory=True,stars=True,revision=self.app.store.published.revision,
                         books=[],aliases=[],media={})

    def empty_view(self):
        from star_publication import Combined
        return Combined(self.published,None,self.app.store)

    def status(self):
        table=self.table
        ready=self.published.ready if self.published else set()
        return dict(rev=table['rev'],syncVersion=2,items=[
            dict(id=uid,path=item['path'],at=item['at'],hash=item['hash'],
                 initial=not item.get('identity'),revision=item['rev'],
                 state='ready' if uid in ready else item.get('issue','pending'))
            for uid,item in table['stars'].items()])

    def phone_position(self):
        """Only disclose a position for an edition that is still on the star shelf.
        No directory-only positions, text, device names or local absolute paths.
        """
        from reading_points import latest_star
        data=self.app.store.data
        uid=latest_star(data)
        if not uid or self.suspended or not self.published:
            return None
        point=dict(data['starPoints'][uid],id=uid)
        book=self.published.lookup.get(point['id'])
        if not book or book['version']!=point['version'] or point['position']>=book['count']:
            return None
        for group in self.table['groups']:
            for path in [group['path']]+group['previous']:
                edition=self.table['rows'][path]
                if edition['id']==point['id']:
                    return dict(grant=group['members'][0],edition=key('edition',nfc(path)),
                                hash=edition['hash'],kind=book['kind'],rev=point['rev'],
                                position=point['position'],version=point['version'])
        return None

    def state(self):
        return dict(active=self.active,vault=self.vault['id'] if self.vault else '',
                    name=Path(self.vault['path']).name if self.vault else '',
                    count=len(self.published.books) if self.published else 0,
                    total=len(self.table['stars']) if self.table else 0,
                    connected=bool(self.table and self.table['peer']),problem=self.problem,
                    rev=self.table['rev'] if self.table else 0,**self.link.public_state())

    def save(self,table,*,refresh=False):
        """Commit the registry and the capability set at one serialization point."""
        a=self.app
        raw=encode(table)
        require(len(raw)<=MAX_MANIFEST,409,'capacity')
        digest=self.copies.save(raw)
        change=(not self.table or self.table['groups']!=table['groups'] or
                self.table['rows']!=table['rows'] or (self.suspended and refresh))
        if change:
            publication=StarPublication(table,self.copies) if refresh or not self.suspended else self.published
            if refresh:
                self.suspended=False
            a.display(a.folders.published,publication,starTable=digest)
            self.published=publication
        elif a.store.data.get('starTable')!=digest:
            a.store.commit(starTable=digest)
        self.table=table
        self.collect=True
        self.epoch+=1
        if refresh:
            self.problem=''

    def change(self,ops,*,peer=None):
        require(self.table and not self.app.stop.is_set(),409,'unavailable')
        table=copy.deepcopy(self.table)
        if peer is not None:
            table['peer']=peer
        receipt=apply(table,ops,self.clock())
        # Include only the remaining ways to read the work just withdrawn.
        # A receipt is committed atomically with the sequence it acknowledges.
        if any(not op['on'] for op in ops):
            groups={work(s['path'])[0] for s in table['stars'].values()}
            folder=self.app.folders.published
            directories={work(p)[0] for p in folder.paths.values()} if folder else set()
            for op in ops:
                row=receipt.get(key(nfc(op['path'])))
                if row and 'removed' in row:
                    path=self.table['stars'].get(op['id'],op)['path']
                    family=work(path)[0]
                    row.update(sibling=family in groups,directory=family in directories)
        if peer is not None:
            peer['receipt']=receipt
        self.save(table)
        self.next_check=0
        result=self.status()
        if peer is None and len(ops)==1 and not ops[0]['on']:
            result['withdrawn']=receipt.get(key(nfc(ops[0]['path'])),{})
        return result

    def enable(self,record):
        a=self.app
        require(not self.active and not a.folders.job,409,'stale')
        require(not a.folders.active or (a.folders.current and a.folders.current['vault']==record),
                409,'different-vault')
        with self.source(record).root():
            pass
        self.save(fresh(record),refresh=True)
        a.revision=secrets.token_hex(12)
        self.next_check=0
        return self.state()

    def disable(self):
        self.epoch+=1
        self.link.clear()
        self.app.desk.reset()
        self.app.display(self.app.folders.published,None,starTable=None)
        self.table=self.published=self.catalog=None
        self.app.revision=secrets.token_hex(12)
        self.collect=True
        self.problem=''
        self.suspended=False

    def tick(self):
        if self.worker and self.worker.is_alive() or self.app.stop.is_set():
            return
        due=bool(self.table and time.monotonic()>=self.next_check)
        if not due and not self.collect:
            return
        if self.collect:
            self.collect=False
            # Cleanup uses only local app files. Serialize it with commits.
            try:
                self.copies.collect(self.app.store.data.get('starTable'),self.table['rows'] if self.table else {})
            except OSError:
                self.collect=True
        if due:
            self.worker=threading.Thread(target=self.refresh,args=(self.epoch,copy.deepcopy(self.table)),daemon=True)
            self.worker.start()

    def refresh(self,epoch,table):
        a=self.app
        def obsolete():
            return a.stop.is_set() or self.epoch!=epoch
        try:
            Export(table,self.copies,a.folders.registry,obsolete,int(self.clock())).run()
            with a.lock:
                if obsolete():
                    return
                if table!=self.table or self.suspended:
                    self.save(table,refresh=True)
                self.next_check=time.monotonic()+INTERVAL
        except Exception as exc:
            with a.lock:
                if not obsolete():
                    self.problem=getattr(exc,'reason','unavailable')
                    self.collect=True
                    self.suspended=True
                    self.published=StarPublication(fresh(None),self.copies)
                    a.display(a.folders.published,self.published)
                    self.next_check=time.monotonic()+INTERVAL

    def finish(self):
        if self.worker:
            self.worker.join(timeout=3)

    def post(self,action,args,token,*,desk=False):
        a=self.app
        owner=a.desk if desk else self
        def check():
            require(not a.stop.is_set() and not a.store.failed.is_set(),503,'unavailable')
            if desk:
                require(action in ('list','browse','add','remove'),404,'missing')
                owner.check(token)
            else:
                require(a.authorized(token),401,'unauthorized')
        with a.lock:
            check()
            if action=='enable' and args.keys()=={'vault'}:
                return self.enable(a.folders.record(args['vault']))
            if action=='disable' and not args:
                self.disable()
                return self.state()
            # The setup form lists eligible Macs before any vault is enabled.
            require(self.table or (action=='devices' and not args),409,'unavailable')
            record=self.vault
            if action=='list' and not args:
                return self.status()
            if action=='unpair' and not args:
                self.link.clear()
                self.save(dict(self.table,peer=None))
                return self.state()
            if action=='cancel' and not args:
                self.link.clear()
                return self.state()
            if action=='remove' and args.keys()=={'id'}:
                require(hex_id(args['id'],24) and args['id'] in self.table['stars'],409,'stale')
                s=self.table['stars'][args['id']]
                return self.change([dict(path=s['path'],id=args['id'],on=False,at=s['at'],
                                         hash='',base=self.table['rev'])])
            if action=='add' and args.keys()=={'file'}:
                require(owner.catalog and hex_id(args['file'],32) and args['file'] in owner.catalog,409,'stale')
                path,identity=owner.catalog[args['file']]
                base=self.table['rev']
        if action=='devices' and not args:
            return self.link.list_devices()
        if action=='allow' and args.keys()=={'id','replace'}:
            return self.link.allow(args['id'],record,token=token,replace=args['replace'])
        if action=='browse' and not args:
            salt=secrets.token_hex(16)
            catalog={}
            items=[]
            for p,identity,mtime in self.source(record).walk(a.stop.is_set,modified=True):
                uid=key(salt,p)
                catalog[uid]=(p,identity)
                items.append(dict(id=uid,path=p,modified=mtime))
            with a.lock:
                check()
                require(self.vault==record,409,'stale')
                owner.catalog=catalog
                return dict(items=items)
        if action=='add' and args.keys()=={'file'}:
            v=self.source(record)
            spec=v.spec(path)
            require(spec['identity']==identity,409,'stale')
            digest=sha(v.read_star(path,spec))
            with a.lock:
                check()
                require(self.vault==record,409,'stale')
                return self.change([dict(path=path,hash=digest,id='',on=True,
                                         base=base,at=int(self.clock()*1000))])
        raise Refusal(400,'invalid')
