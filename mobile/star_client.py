"""Desktop-only, per-vault outbox. No shared star is kept in browser storage."""
import copy
import json
import os
from pathlib import Path
import secrets
import ssl
import threading
import time

from mobile_store import private_dir, private_file, atomic_write
from star_source import StarVault, nfc, sha, work, TEXT
import private_link as ts
from star_wire import SAMPLE_COUNT, binder, devices, exchange, select_mac
from transport import Refusal, encode, require
from vault_source import SourceIssue, key, parts, registry_path, vault_record, TYPES

MAX_STATE=24<<20
POLL=12
PAIR_WINDOW=30*60
PROTECTED={'unsafe','private','large','format'}


def computers(target=None):
    if target is None:
        return devices(client=True)
    pin,_,_,_=select_mac(target,client=True)
    return pin


class DesktopStars:
    def __init__(self,root,settings,index,registration='',registry=None):
        self.root=Path(root)
        self.index=index
        self.registry=registry or registry_path()
        self.registration=registration
        self.scope=key('stars',registration,str(root))
        self.file=Path(settings)/'星标连接'/(self.scope+'.json')
        self.review_folder=self.file.parent/('手机划线待核对-'+self.scope)
        self.lock=threading.RLock()
        self.serial=threading.Lock()
        self.wake=threading.Event()
        self.stop=threading.Event()
        self.worker=None
        self.issue=''
        self.data=None
        self.verified={}
        self.problems={}
        self.withdrawn={}
        self.superseded={}
        self.review=None
        self.view=0
        self.session=secrets.token_hex(8)
        self.position=None
        self.intent=None
        self.phase=''
        self.round=0
        self.checks={}
        self.archive=None
        self.ink_issue=False
        try:
            if not self.file.parent.exists():
                return
            private_dir(self.file.parent)
            with os.fdopen(private_file(self.file,os.O_RDONLY),'rb') as handle:
                raw=handle.read(MAX_STATE+1)
            require(len(raw)<=MAX_STATE)
            data=json.loads(raw)
            require(data['scope']==self.scope and data['format']==1)
            if data.get('pairing') is True:
                self.intent=data
                self.phase='starting'
            else:
                self.data=data
            self.start()
        except FileNotFoundError:
            pass
        except (OSError,ValueError,KeyError,TypeError,Refusal):
            self.issue='broken'

    def start(self):
        if not self.worker:
            self.worker=threading.Thread(target=self.background,daemon=True)
            self.worker.start()
        self.wake.set()

    def close(self):
        self.stop.set()
        self.wake.set()
        if self.worker:
            self.worker.join(timeout=1)

    def write(self,data):
        raw=encode(data)
        require(len(raw)<=MAX_STATE,409,'capacity')
        private_dir(self.file.parent)
        atomic_write(self.file,raw)
        self.view+=1
        if data.get('pairing') is True:
            self.intent=data
        else:
            self.data=data
            self.intent=None

    def source(self,record=None):
        return StarVault(record or self.data['vault'],self.registry)

    def samples(self,source,secret):
        samples=[]
        # Use existing local small, readable documents. No path, text or
        # unkeyed content hash from this check crosses the connection.
        files=list(self.index.data[0].items())
        # Spread the probes over the index. The latest docs in a cloud vault
        # can all be absent on the other machine at the same time.
        span=max(1,len(files)//SAMPLE_COUNT)
        offset=self.round%span
        # Rotate past missing cloud placeholders on subsequent attempts.
        indices=(i for j in range(span) for i in range((offset+j)%span,len(files),span))
        seen=set()
        for visit,i in enumerate(indices):
            if len(samples)>=SAMPLE_COUNT or visit>=256 or self.stop.is_set():
                break
            path,doc=files[i]
            if doc['size']>4<<20 or doc['kind'] not in ('md','html','image','pdf') or nfc(path) in seen:
                continue
            try:
                spec=source.spec(path,local_only=True)
                if spec['size']>4<<20:
                    continue
                raw=source.read_star(path,spec)
                samples.append(binder(secret,path,raw))
                seen.add(nfc(path))
            except (OSError,ValueError):
                continue
        self.round+=1
        require(samples and (len(samples)>=2 or len(files)==1),409,'no-sample')
        return samples

    def begin(self,target):
        """A local click selects a *node*, never a user-entered URL or key."""
        require(type(target) is str and len(target)<=24)
        with self.lock:
            require(not self.data and not self.intent and not self.issue,409,'stale')
        choices=computers()
        if not target:
            if len(choices)!=1:
                return dict(choices=choices)
            target=choices[0]['id']
        require(sum(d['id']==target for d in choices)==1,409,'device-changed')
        machine=next(d for d in choices if d['id']==target)
        pin=computers(target)
        record=vault_record(self.root,self.registration)
        with self.lock:
            require(not self.data and not self.intent and not self.stop.is_set(),409,'stale')
            # Save before the first request. Even a power loss after the Mini
            # accepted the key cannot leave the two services out of agreement.
            self.write(dict(format=1,scope=self.scope,pairing=True,vault=record,pin=pin,
                            name=machine['name'],secret=secrets.token_urlsafe(32),started=int(time.time())))
            self.phase='starting'
            self.round=0
            self.start()
            return self.state()

    def pair(self,intent):
        with self.lock:
            if self.intent is not intent or self.stop.is_set():
                return
            if not -90<=time.time()-intent['started']<PAIR_WINDOW:
                self.phase='paused'
                return
        pin,client=intent['pin'],intent['secret']
        step=exchange(pin,client,kind='probe')
        with self.lock:
            if self.intent is not intent or self.stop.is_set():
                return
            if step['state'] not in ('ready','resume'):
                self.phase=step['state']
                return
            self.phase='checking'
        source=self.source(intent['vault'])
        with source.root():
            pass
        if step['state']=='resume':
            reply=exchange(pin,client,kind='sync',seq=0,ops=[])
        else:
            challenge=step['challenge']
            samples=self.samples(source,challenge)
            with self.lock:
                if self.intent is not intent or self.stop.is_set():
                    return
                self.phase='saving'
            reply=exchange(pin,challenge,kind='connect',samples=samples,client=client)
        with self.lock:
            if self.intent is not intent or self.stop.is_set():
                return
            if reply.get('error'):
                self.phase=reply['error']
                return
            self.write(dict(format=1,scope=self.scope,vault=intent['vault'],pin=pin,secret=client,
                            seq=reply['ack'],pending={},items=reply['items'],rev=reply['rev']))
            self.phase=self.issue=''
            self.wake.set()

    def try_pair(self,intent):
        try:
            self.pair(intent)
            return
        except (ts.NotReady,Refusal) as exc:
            reason=str(exc)
            if reason in ('changed','unknown'):
                phase='device-changed'
            elif reason in ('no-sample','capacity','offline','https','unavailable'):
                phase=reason
            else:
                phase='service'
        except ssl.SSLCertVerificationError:
            phase='certificate'
        except SourceIssue:
            phase='vault-wait'
        except Exception:
            # This includes a connection reset by an older Mini or a lost
            # acknowledgement. Probe again with the same device key.
            phase='service'
        with self.lock:
            if self.intent is intent:
                self.phase=phase

    def state(self):
        with self.lock:
            data=self.data
            result=dict(scope=self.scope,connected=bool(data),vault=self.root.name,issue=self.issue,
                        view=self.view,instance=self.session,
                        pending=0,items=[])
            if self.intent:
                result['pairing']=dict(phase=self.phase,name=self.intent['name'])
            if not data:
                return result
            result['inkIssue']=self.ink_issue
            result['inkDrafts']=not self.review_folder.is_symlink() and self.review_folder.is_dir() and any(
                self.review_folder.glob('*.txt'))
            items={}
            withdrawing=[]
            replaced={q['op']['id'] for q in data['pending'].values() if q['op']['id']}
            for s in data['items']:
                if s['id'] in replaced:
                    continue
                verified=self.verified.get(s['id'])
                p=verified[0] if verified and verified[1]==s['hash'] else s['path']
                problem=self.problems.get(s['id'])
                state=s['state'] if s['state'] in PROTECTED else problem or s['state']
                items[nfc(p)]=dict(path=p,visible=bool(verified and verified[1]==s['hash']),
                                   at=s['at'],state=state,review=bool(s.get('initial')
                                   and state in ('different','moved','changed')))
            for q in data['pending'].values():
                op=q['op']
                name=nfc(op['path'])
                if op['on']:
                    items[name]=dict(path=op['path'],visible=q.get('error')!='changed',at=op['at'],
                                     state=q.get('error') or 'queued',review=self.can_review_pending(q))
                else:
                    items.pop(name,None)
                    withdrawing.append(op['path'])
            result.update(pending=len(data['pending']),items=sorted(items.values(),key=lambda i:i['at']),
                          withdrawing=withdrawing,withdrawn=list(self.withdrawn.values()),
                          superseded=list(self.superseded.values()))
            if self.can_resume():
                marker,path=self.position
                result['phone']=dict(position=marker['position'],kind=marker['kind'],rev=marker['rev'],
                                     title=self.index.data[0].get(path,{}).get('title') or Path(path).name)
            return result

    def toggle(self,paths,on):
        require(type(on) is bool and type(paths) is list and 0<len(paths)<=1000)
        with self.lock:
            require(self.data,409,'unpaired')
            data=copy.deepcopy(self.data)
            known={nfc(i['path']):i for i in data['items']}
            source=self.source()
            for path in paths:
                require(type(path) is str and 0<len(path)<=3000)
                name=nfc(path)
                prev=known.get(name)
                prior=data['pending'].get(name,{})
                in_flight=name in data.get('flight',{}) or prior.get('sent',False)
                self.withdrawn.pop(name,None)
                self.superseded.pop(name,None)
                if not on:
                    require(prev or name in data['pending'],409,'stale')
                    if not prev and not in_flight and not prior.get('op',{}).get('id'):
                        # No add ever left this machine. In particular never
                        # transmit the filename of a rejected private note.
                        del data['pending'][name]
                        self.record_removal(path,{})
                        continue
                else:
                    require(path in self.index.data[0],409,'stale')
                op=dict(base=data['rev'],on=on,path=path,at=int(time.time()*1000),hash='',
                        id=prev['id'] if prev else prior.get('op',{}).get('id',''))
                item=dict(op=op,ticket=secrets.token_hex(12))
                if in_flight:
                    item['sent']=True
                if on:
                    try:
                        parts(path)
                        spec=source.spec(path,intent=True)
                        # Pin intent before the first potentially slow download.
                        item['identity']=spec['identity']
                        item['inode']=spec['inode']
                        item['kind']=spec['kind']
                    except SourceIssue as exc:
                        item['error']=exc.reason
                    except OSError:
                        # Never bind a file that appeared after the click.
                        sig=self.index.data[0].get(path,{}).get('sig')
                        require(sig,409,'unavailable')
                        item['inode']=sig[2]
                data['pending'][name]=item
            require(len(data['pending'])<=4000,409,'capacity')
            self.write(data)
            self.wake.set()
            return self.state()

    def can_resume(self):
        if not self.position or self.issue or not self.data:
            return False
        marker,path=self.position
        return marker['grant'] in self.verified and not any(
            not q['op']['on'] and (q['op']['id']==marker['grant'] or work(q['op']['path'])[0]==work(path)[0])
            for q in self.data['pending'].values())

    def match_position(self,result,visible,source):
        marker=result.get('reading')
        if not marker or marker['grant'] not in visible:
            return None
        primary=visible[marker['grant']][0]
        try:
            names=[primary]
            if key('edition',nfc(primary))!=marker['edition']:
                # A translation or an earlier, explicitly starred original.
                names.extend(p for p,_ in source.versions(primary))
                names.extend(p for p,_ in visible.values() if work(p)[0]==work(primary)[0])
            for path in names:
                if key('edition',nfc(path))==marker['edition'] and path in self.index.data[0]:
                    return marker,path
        except (OSError,SourceIssue):
            pass
        return None

    def resume(self,args):
        # A separate fresh, authenticated read. Never consume a sequence or
        # replay the outbox just because a user opened the resume menu.
        with self.lock:
            require(args['scope']==self.scope and self.can_resume(),409,'stale')
            marker,path=self.position
            require(marker['rev']==args['rev'],409,'stale')
            source=self.source()
            data=self.data
        spec=source.spec(path)
        raw=source.read_star(path,spec)
        require(spec['kind']==marker['kind'] and sha(raw)==marker['hash'],409,'different')
        result=dict(path=path,position=marker['position'],digest=marker['hash'])
        if spec['kind'] in TEXT:
            from shelf_text import extract
            blocks=extract(path,spec['kind'],raw)[1]['blocks']
            i=marker['position']
            require(0<=i<len(blocks),409,'different')
            # These snippets are derived locally only, and only on request.
            result.update(quote=blocks[i]['text'][:600],
                          before=blocks[i-1]['text'][-100:] if i else '',
                          after=blocks[i+1]['text'][:100] if i+1<len(blocks) else '')
        current=exchange(data['pin'],data['secret'],kind='sync',seq=0,ops=[])
        with self.lock:
            require(self.can_resume() and self.data['secret']==data['secret']
                    and self.position==(marker,path) and current.get('reading')==marker,409,'stale')
        source.verify_one(path,spec)
        return result

    @staticmethod
    def can_review_pending(q):
        return (q['op']['on'] and not q.get('sent') and q.get('error')=='changed'
                and (not q['op']['id'] or 'replace' in q['op']))

    def review_subject(self,path):
        """Bind a preview to either an unsent click or a specific unconfirmed grant."""
        require(self.data and not self.issue,409,self.issue or 'stale')
        name=nfc(path)
        row=next((i for i in self.data['items'] if nfc(i['path'])==name),None)
        q=self.data['pending'].get(name)
        if q:
            require(self.can_review_pending(q) and name not in self.data.get('flight',{}),409,'stale')
            op=q['op']
            if 'replace' in op:
                require(not row or row['id']==op['id'],409,'stale')
                require(any(i['id']==op['id'] and i.get('initial') and i['revision']==op['replace']
                            and i['state'] not in PROTECTED for i in self.data['items']),409,'stale')
            else:
                require(not row,409,'stale')
            return dict(op,local=q['ticket'])
        require(row and row.get('initial') and row['state'] not in PROTECTED,409,'stale')
        return row

    def review_file(self,args):
        """Preview a local version without sending any file or changing a grant."""
        path,target=args['path'],args['target']
        require(isinstance(path,str) and isinstance(target,str) and len(path)<=3000)
        with self.lock:
            require(self.data and args['scope']==self.scope,409,'stale')
            row=self.review_subject(path)
            doc=self.index.data[0].get(target)
            require(doc,409,'moved')
            parts(target)
            require(not any(nfc(i['path'])==nfc(target) and i['id']!=row['id']
                            for i in self.data['items']),409,'stale')
            source=self.source()
            base=self.data['rev']
        spec=source.spec(target)
        require(spec['kind']==TYPES.get(Path(path).suffix.lower()),409,'format')
        digest=sha(source.read_star(target,spec))
        if 'local' in row:
            # Preserve the original clock and every prior name. A stale
            # offline click must not supersede another Mac's cancellation.
            op={k:v for k,v in row.items() if k!='local'}
            op.update(path=target,hash=digest)
            if 'replace' not in op and nfc(path)!=nfc(target):
                require(len(op.get('previous',[]))<32,409,'capacity')
                op['previous']=op.get('previous',[])+[key(nfc(path))]
            item=dict(op=op,ticket=secrets.token_hex(12),identity=spec['identity'],
                      inode=spec['inode'],kind=spec['kind'])
        else:
            item=self.replacement(row,target,spec,digest,base)
        item['reviewed']=spec['stamp']
        with self.lock:
            require(self.review_subject(path)==row,409,'stale')
            self.review=(time.monotonic()+180,row,item)
            return dict(ticket=item['ticket'],path=target,title=doc.get('title') or Path(target).name,
                        size=spec['size'],modified=spec['modified']//1000000)

    def confirm_file(self,args):
        with self.lock:
            require(self.data and args['scope']==self.scope and self.review,409,'stale')
            until,row,item=self.review
            require(args['ticket']==item['ticket'] and time.monotonic()<until,409,'stale')
            source=self.source()
            self.review=None
        target=item['op']['path']
        spec=source.spec(target)
        require(spec['stamp']==item['reviewed'] and sha(source.read_star(target,spec))==item['op']['hash'],
                409,'changed')
        with self.lock:
            require(self.review_subject(row['path'])==row,409,'stale')
            data=copy.deepcopy(self.data)
            if 'local' in row:
                del data['pending'][nfc(row['path'])]
            require(not any(nfc(i['path'])==nfc(target) and i['id']!=row['id'] for i in data['items'])
                    and not any((row['id'] and q['op']['id']==row['id']) or name in (nfc(row['path']),nfc(target))
                            for name,q in data['pending'].items()),409,'stale')
            data['pending'][nfc(target)]=item
            self.write(data)
            self.wake.set()
            return self.state()

    def handle(self,args):
        try:
            action=args.get('action')
            if action=='status' and args.keys()=={'action'}:
                return self.state()
            if action=='resume' and args.keys()=={'action','scope','rev'}:
                try:
                    return self.resume(args)
                finally:
                    self.wake.set()
            if action=='review' and args.keys()=={'action','scope','path','target'}:
                return self.review_file(args)
            if action=='confirm' and args.keys()=={'action','scope','ticket'}:
                return self.confirm_file(args)
            if action=='preview' and args.keys()=={'action','paths','scope'}:
                paths=args['paths']
                require(self.data and args['scope']==self.scope and isinstance(paths,list)
                        and len(paths)<=4000,409,'capacity')
                index=self.index.data[0]
                rows=[]
                for path in paths:
                    require(type(path) is str)
                    try:
                        parts(path)
                        doc=index.get(path)
                        rows.append(dict(title=doc['title']) if doc else dict(error='missing'))
                    except SourceIssue:
                        rows.append(dict(error='unsafe'))
                return dict(rows=rows)
            if action=='connect' and args.keys()=={'action','target','scope'}:
                require(args['scope']==self.scope,409,'stale')
                return self.begin(args['target'])
            if action in ('cancel','retry') and args.keys()=={'action','scope'}:
                with self.lock:
                    require(args['scope']==self.scope and self.intent,409,'stale')
                    require(self.phase!='saving',409,'finishing')
                    if action=='cancel':
                        self.file.unlink()
                        self.intent=None
                        self.phase=''
                    else:
                        self.write(dict(self.intent,started=int(time.time())))
                        self.phase='starting'
                        self.start()
                    return self.state()
            if action=='set' and args.keys()=={'action','paths','on','scope'}:
                require(args['scope']==self.scope,409,'changed')
                return self.toggle(args['paths'],args['on'])
            if action=='leave' and args.keys()=={'action','scope'}:
                with self.lock:
                    require(args['scope']==self.scope and self.data,409,'stale')
                    # Detach only the local outbox. No implicit remote withdrawal.
                    self.file.unlink()
                    self.data=None
                    self.view+=1
                    self.verified={}
                    self.problems.clear()
                    self.withdrawn.clear()
                    self.superseded.clear()
                    self.review=None
                    self.position=None
                    self.checks.clear()
                    self.issue=''
                    return self.state()
            raise Refusal(400,'invalid')
        except ts.NotReady as exc:
            raise Refusal(409,'device-changed' if str(exc)=='changed' else 'offline') from None
        except SourceIssue as exc:
            raise Refusal(409,exc.reason) from None
        except FileNotFoundError:
            raise Refusal(409,'moved') from None
        except Refusal:
            raise
        except Exception:
            raise Refusal(409,'offline') from None

    def background(self):
        while not self.stop.is_set():
            self.wake.wait(min(POLL,4) if self.intent and self.phase in ('waiting','starting','replace','renew') else POLL)
            self.wake.clear()
            if self.stop.is_set():
                break
            try:
                self.sync()
            except Exception as exc:
                with self.lock:
                    if self.data:
                        self.issue=('closed' if isinstance(exc,Refusal) and exc.status==403
                                    else 'changed' if isinstance(exc,SourceIssue) and exc.reason=='moved'
                                    else 'offline')

    def follow_moves(self,source,snapshot):
        """Rebind only a provable rename before the first acknowledgement.

        The desktop index nominates files by inode. A fresh, confined stat
        must also match the device and birth time. Never look up by title.
        """
        index=self.index.data[0]
        interested={}
        for name,item in snapshot['pending'].items():
            op=item['op']
            if (not op['on'] or op.get('id') or item.get('error') in PROTECTED
                    or not item.get('identity') or not item.get('inode')):
                continue
            sig=index.get(op['path'],{}).get('sig')
            if not sig or sig[2]!=item['inode']:
                interested[item['inode']]=(name,item)
        if not interested:
            return
        moves=[]
        for path,doc in index.items():
            sig=doc.get('sig')
            if not sig or sig[2] not in interested:
                continue
            name,item=interested[sig[2]]
            new=nfc(path)
            if new==name:
                continue
            try:
                spec=source.spec(path,intent=True)
            except (OSError,SourceIssue):
                continue
            if spec['identity']==item['identity'] and spec['kind']==item['kind']:
                moves.append((name,new,path,item['ticket']))
        if not moves:
            return
        with self.lock:
            if not self.data or self.data['secret']!=snapshot['secret']:
                return
            data=copy.deepcopy(self.data)
            pending=data['pending']
            for name,new,path,ticket in moves:
                if pending.get(name,{}).get('ticket')!=ticket or new in pending:
                    continue
                item=pending[name]
                previous=item['op'].get('previous',[])
                if len(previous)>=32:
                    continue
                item['op'].update(path=path,previous=previous+[key(name)])
                item['ticket']=secrets.token_hex(12)
                pending[new]=pending.pop(name)
            if data!=self.data:
                self.write(data)

    def prepare(self,source,item):
        op=item['op']
        if not op['on']:
            return
        if item.get('error') in PROTECTED:
            # Only a fresh user action may retry a protected upload.
            raise SourceIssue(item['error'])
        spec=source.spec(op['path'])
        if item.get('reviewed') and item['reviewed']!=spec['stamp']:
            raise SourceIssue('changed')
        if item.get('identity'):
            if item['identity']!=spec['identity']:
                raise SourceIssue('changed')
        elif item.get('inode'):
            doc=self.index.data[0].get(op['path'])
            if not doc or item['inode']!=doc['sig'][2]:
                raise SourceIssue('changed')
        else:
            raise SourceIssue(item.get('error','changed'))
        if op['hash'] and self.checks.get(nfc(op['path']))==(spec['stamp'],op['hash']):
            item.pop('error',None)
            return
        raw=source.read_star(op['path'],spec)
        op['hash']=sha(raw)
        item.pop('error',None)
        self.checks[nfc(op['path'])]=(spec['stamp'],op['hash'])

    def record_removal(self,path,effect):
        self.withdrawn[nfc(path)]=dict(path=path,sibling=bool(effect.get('sibling')),
                                       directory=bool(effect.get('directory')))
        if len(self.withdrawn)>64:
            del self.withdrawn[next(iter(self.withdrawn))]

    def verify_items(self,items,source,pins):
        visible={}
        problems={}
        fixes={}
        by_inode=None
        for row in items:
            if self.stop.is_set():
                break
            uid=row['id']
            pin=pins.get(uid) if row.get('initial') else None
            try:
                path=row['path']
                if pin:
                    sig=self.index.data[0].get(path,{}).get('sig')
                    if not sig or sig[2]!=pin['inode']:
                        if by_inode is None:
                            by_inode={}
                            for p,doc in self.index.data[0].items():
                                if doc.get('sig'):
                                    by_inode.setdefault(doc['sig'][2],[]).append(p)
                        matches=by_inode.get(pin['inode'],[])
                        if len(matches)==1:
                            path=matches[0]
                spec=source.spec(path)
                if pin and (spec['identity']!=pin['identity'] or spec['kind']!=pin['kind']):
                    raise SourceIssue('changed')
                name=nfc(path)
                checked=self.checks.get(name)
                if not checked or checked[0]!=spec['stamp']:
                    checked=(spec['stamp'],sha(source.read_star(path,spec)))
                    self.checks[name]=checked
                if row['hash']==checked[1] and row['path']==path:
                    visible[uid]=(path,row['hash'])
                elif pin and row['state'] not in PROTECTED:
                    fixes[uid]=self.replacement(row,path,spec,checked[1],pin['base'])
                else:
                    problems[uid]='different'
            except (SourceIssue,OSError) as exc:
                problems[uid]=getattr(exc,'reason','moved' if isinstance(exc,FileNotFoundError) else 'pending')
        return visible,problems,fixes

    @staticmethod
    def replacement(row,path,spec,digest,base):
        op=dict(base=base,on=True,path=path,at=row['at'],hash=digest,id=row['id'],
                replace=row['revision'])
        return dict(op=op,ticket=secrets.token_hex(12),identity=spec['identity'],
                    inode=spec['inode'],kind=spec['kind'])

    def accept(self,data,result,source):
        """Reconcile one signed snapshot. An ACK belongs to the sent copy only."""
        seq=data['seq']
        flight=data.get('flight',{})
        applied=flight if result['ack']==seq else {}
        receipt=result.get('receipt',{}) if applied else {}
        pins=dict(data.get('pins',{}))
        for name,item in applied.items():
            op=item['op']
            uid=receipt.get(key(name),{}).get('added')
            if uid and item.get('identity'):
                pins[uid]=dict(identity=item['identity'],inode=item['inode'],kind=item['kind'],base=op['base'])
            elif 'replace' in op:
                # A conditional edit was declined. Never keep resubmitting it.
                pins.pop(op['id'],None)
        rows=result['items']
        ids={s['id'] for s in rows if s.get('initial')}
        pins={uid:pin for uid,pin in pins.items() if uid in ids}
        # A lost add reply may precede an urgent removal. Reconcile its
        # receipt first without opening the whole cloud library.
        urgent=any(not i['op']['on'] for name,i in data['pending'].items()
                   if applied.get(name,{}).get('ticket')!=i['ticket'])
        if urgent:
            visible={s['id']:(s['path'],s['hash']) for s in rows
                     if self.verified.get(s['id'])==(s['path'],s['hash'])}
            problems,fixes={},{}
        else:
            visible,problems,fixes=self.verify_items(rows,source,pins)
        position=self.match_position(result,visible,source)
        with self.lock:
            if not self.data or self.data['secret']!=data['secret'] or self.stop.is_set():
                return
            updated=copy.deepcopy(self.data)
            pending=updated['pending']
            updated.pop('flight',None)
            for name,item in flight.items():
                local=pending.get(name)
                if not local:
                    continue
                if name not in applied:
                    if result.get('syncVersion')==2 and result['ack']<seq:
                        local.pop('sent',None)
                    continue
                effect=receipt.get(key(name),{})
                if local['ticket']==item['ticket']:
                    del pending[name]
                    if not item['op']['on']:
                        self.record_removal(item['op']['path'],effect)
                    elif not any(nfc(row['path'])==name for row in rows):
                        self.superseded[name]=item['op']['path']
                        if len(self.superseded)>64:
                            del self.superseded[next(iter(self.superseded))]
                elif item['op']['on'] and not local['op']['on'] and effect.get('added'):
                    # Withdraw by opaque grant ID even if it was renamed.
                    local['op']['id']=effect['added']
                elif not item['op']['on'] and local['op']['on'] and effect.get('removed'):
                    # Observe our exact withdrawal, never another Mac's later one.
                    local['op'].update(base=effect['removed'],id='')
                    local.pop('sent',None)
            # An unsent correction is valid only until that exact initial
            # version is withdrawn, replaced, or matched on the Mini.
            initial={r['id']:r.get('revision') for r in rows if r.get('initial')}
            for name,q in list(pending.items()):
                op=q['op']
                if 'replace' in op and not q.get('sent') and initial.get(op['id'])!=op['replace']:
                    del pending[name]
                    pins.pop(op['id'],None)
                    fixes.pop(op['id'],None)
            busy={q['op']['id'] for q in pending.values()}
            taken={nfc(s['path']):s['id'] for s in rows}
            for row in rows:
                uid=row['id']
                if uid not in fixes or uid in busy or nfc(row['path']) in pending:
                    continue
                fix=fixes[uid]
                target=nfc(fix['op']['path'])
                if target not in pending and taken.get(target,uid)==uid:
                    pending[target]=fix
                    self.wake.set()
            updated.update(rev=result['rev'],items=rows,seq=max(seq,result['ack']),pins=pins)
            if self.data!=updated:
                self.write(updated)
            self.issue=''
            self.verified=visible
            self.problems=problems
            self.position=position
            self.view+=1
            if len(flight)>=32 or (flight and pending and any(not i['op']['on'] for i in flight.values())):
                self.wake.set()

    def sync(self):
        with self.serial:
            with self.lock:
                intent=self.intent
            if intent:
                return self.try_pair(intent)
            with self.lock:
                if not self.data:
                    return
                copydata=copy.deepcopy(self.data)
                source=self.source()
            if copydata.get('flight'):
                # After a transport failure or restart, first learn whether the
                # Mini committed the outstanding packet. Never replay it blind.
                result=exchange(copydata['pin'],copydata['secret'],kind='sync',seq=copydata['seq'],ops=[])
                self.accept(copydata,result,source)
                with self.lock:
                    if not self.data or self.data['secret']!=copydata['secret'] or self.stop.is_set():
                        return
                    copydata=copy.deepcopy(self.data)
                    if not copydata['pending']:
                        return
            withdrawing=any(not q['op']['on'] for q in copydata['pending'].values())
            if not withdrawing:
                try:
                    with source.root():
                        pass
                except (OSError,SourceIssue):
                    with self.lock:
                        self.verified={}
                    raise
                self.follow_moves(source,copydata)
                with self.lock:
                    if not self.data or self.data['secret']!=copydata['secret']:
                        return
                    copydata=copy.deepcopy(self.data)
            elif not self.data:
                return
            # A withdrawal is authorized by the saved star, even when the
            # cloud volume cannot be opened. Never wait for a pending upload.
            pending=copydata['pending']
            withdrawals={name:i for name,i in pending.items() if not i['op']['on']}
            batch={}
            for name,item in (withdrawals or pending).items():
                if self.stop.is_set():
                    return
                if item.get('error') in PROTECTED:
                    continue
                try:
                    self.prepare(source,item)
                    batch[name]=item
                    item['sent']=True
                except (OSError,SourceIssue) as exc:
                    item['error']=getattr(exc,'reason','pending')
                if len(batch)>=32:
                    break
            # A later local click supersedes any unsent operation. Never
            # acknowledge a new intent using an older request's response.
            with self.lock:
                if not self.data or self.data['secret']!=copydata['secret'] or self.stop.is_set():
                    return
                data=copy.deepcopy(self.data)
                for name,item in pending.items():
                    if data['pending'].get(name,{}).get('ticket')!=item['ticket']:
                        batch.pop(name,None)
                    else:
                        data['pending'][name]=item
                if batch:
                    data['seq']+=1
                    data['flight']=copy.deepcopy(batch)
                if data!=self.data:
                    self.write(data)
            try:
                result=exchange(data['pin'],data['secret'],kind='sync',seq=data['seq'],
                                ops=[item['op'] for item in batch.values()])
            except Exception:
                verified,problems,_=self.verify_items(data['items'],source,data.get('pins',{}))
                with self.lock:
                    if self.data and self.data['secret']==data['secret']:
                        self.verified=verified
                        self.problems=problems
                raise
            require(not batch or result['ack']==data['seq'],409,'stale')
            self.accept(data,result,source)
            if not result.get('ink'):
                self.ink_issue=False
            if result.get('ink') and not withdrawing and not self.stop.is_set():
                # An unavailable annotation record must never block new stars
                # or be mistaken for a disconnected private link.
                try:
                    from ink_archive import Archive
                    if self.archive is None:
                        self.archive=Archive(self)
                    self.ink_issue=not self.archive.sync(data,source,result['ink'],exchange)
                except Exception:
                    self.ink_issue=True
