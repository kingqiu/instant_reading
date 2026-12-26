"""Personal marks. This controller sees only previously published text and frames.
No filesystem path, raw archive block, neighbor or account is a reader argument.
All methods are serialized by Cabinet.lock, including the desktop handoff.
"""
import base64
import copy
import json
import os
import secrets

from ink_text import Text, MAX_IDEA, shareable, thought
from mobile_store import atomic_write, private_file, hex_id, DAY, REMEMBER_DAYS
from star_source import nfc, TEXT, work
from transport import Refusal, encode, require
from vault_source import key, SourceIssue
from shelf_snapshot import Copies

LIMIT = 24 << 20
MAX_MARKS = 1500
MAX_OUTBOX = 400
FIELDS = {
    'picture': {'event','picture'},
    'receipt': {'event'}, 'list': set(), 'shelf': {'entry'}, 'idea': {'mark','seal'}, 'create': {'event','start','end'},
    'append': {'event','mark','seal','value'}, 'remove': {'event','mark','seal'},
    'undo': {'event','creation'}, 'dismiss': {'notice'}
}


def edition(path):
    return key('edition',nfc(path))


def fresh():
    return dict(rev='',records={},queue=[],receipts={},notice='',source='')


def apply(page):
    """Overlay the durable outbox. A delayed archive snapshot cannot erase
    an optimistic line, duplicate it or resurrect a canceled one.
    """
    marks=page['records'].copy()
    for event in page['queue']:
        uid=event['mark']
        op=event['op']
        if op=='create':
            marks[uid]=dict(anchor=event['anchor'],idea='',remove=True,seal=event['event'])
        elif uid in marks:
            if op=='remove':
                del marks[uid]
            else:
                old=marks[uid]
                marks[uid]=dict(old,idea=(old['idea']+'\n\n'+event['value']).strip(),
                                remove=False,seal=event['event'],ticket=event['event'])
    return marks


def visible(text,page):
    for uid,item in apply(page).items():
        a=item['anchor']
        if a.get('kind')=='image':
            if a['picture'] not in getattr(text,'pictures',()):
                continue
            position=dict(picture=a['picture'])
        else:
            pos=text.locate(a['exact'],a)
            if not pos:
                continue
            position=dict(start=pos[0],end=pos[1])
        yield dict(mark=uid,hasIdea=bool(item['idea']),remove=item['remove'] and not item['idea'],
                   seal=item.get('ticket',item['seal']),**position)


class InkShelf:
    def __init__(self,store,peer=lambda:None):
        self.store=store
        self.peer=peer
        self.loaded=None
        self.pages={}
        self.view=None
        self.vault=''
        self.books={}
        self.allowed={}
        self.cursor=0
        self.cached=None

    def mount(self):
        view=self.store.published
        if view is self.view:
            return
        self.view=view
        self.vault=''
        self.books={}
        self.allowed={}
        self.cached=None
        self.pictures={}
        self.authorized={}
        self.prior_zh={}
        self.prior_check={}
        if view is None:
            return
        stars=getattr(view,'stars',None)
        directory=getattr(view,'directory',view)
        def register(path,row,publication):
            uid=row['id']
            if uid in view.lookup and row['spec']['kind'] in TEXT:
                self.books[uid]=(edition(path),row['copies'][0])
                self.allowed.setdefault(self.books[uid],uid)
                ids=getattr(publication,'pictures',{}).get(uid,[])
                self.pictures[uid]=ids
                self.authorized.setdefault(self.books[uid],set()).update(i for i in ids if i)
        if stars and stars.vault:
            self.vault=stars.vault['id']
            ranks={}
            for path,row in stars.rows.items():
                register(path,row,stars)
                if row['id'] in self.books:
                    ranks[row['id']]=work(path)[1]
            # Only already-published translations in the very same star group.
            # A directory entry, title match or English source never qualifies.
            for main in stars.books:
                if ranks.get(main['id'])!=2:
                    continue
                prior=[e['id'] for e in main.get('editions',[]) if ranks.get(e['id'])==1]
                if len(prior)==1:
                    self.prior_zh[main['id']]=prior[0]
        if directory:
            vid=directory.manifest['vault']['id']
            if self.vault and vid!=self.vault:
                self.vault=''
                self.books={}
                self.allowed={}
                return
            self.vault=vid
            for path,row in directory.manifest['rows'].items():
                register(path,row,directory)

    def options(self):
        self.mount()
        writers=self.store.data["writers"]
        return dict(available=bool(self.vault),
                    selected=[uid for uid,w in writers.items() if w["vault"]==self.vault],
                    fence=key("ink-setting",self.vault,writers))

    def configure(self,args):
        require(args.keys()=={'id','enabled','fence'} and type(args['enabled']) is bool and
                hex_id(args['id'],24))
        state=self.options()
        uid=args['id']
        require(args['fence']==state['fence'] and uid in self.store.data['records'],409,'stale')
        writers=dict(self.store.data["writers"])
        if args['enabled']:
            require(self.vault and self.store.data['enabled'],409,'stale')
            self.load()
            if uid in state['selected']:
                return dict(ok=True)
            writers[uid]=dict(vault=self.vault,epoch=secrets.token_hex(16))
        else:
            require(uid in state["selected"],409,"stale")
            del writers[uid]
        self.store.commit(writers=writers)
        return dict(ok=True)

    def access(self,uid=None):
        self.mount()
        data=self.store.data
        if not data["enabled"] or not self.vault:
            return ""
        now=self.store.clock()
        live={}
        for browser,writer in data["writers"].items():
            row=data["records"].get(browser)
            if (writer["vault"]==self.vault and row and not row["locked"]
                    and 0<=now-row["seen"]<REMEMBER_DAYS*DAY
                    and (not row["key"] or now-row["verified"]<30*DAY)):
                live[browser]=writer["epoch"]
        if uid is not None:
            return live.get(uid,"")
        # Only desktop archive work uses a collective permission stamp.
        return key("archive-writers",sorted(live.items())) if live else ""

    def load(self):
        if self.loaded==self.vault:
            return
        require(hex_id(self.vault,32),403,'denied')
        file=self.store.root/('underlines-'+self.vault+'.json')
        try:
            with os.fdopen(private_file(file,os.O_RDONLY),'rb') as handle:
                raw=handle.read(LIMIT+1)
            pages=json.loads(raw)
            require(len(raw)<=LIMIT and encode(pages)==raw and type(pages) is dict and
                    all(hex_id(k,32) and type(p) is dict and p.keys()==fresh().keys()
                        for k,p in pages.items()),503,'ink-storage')
        except FileNotFoundError:
            pages={}
        except (ValueError,OSError,RecursionError):
            raise Refusal(503,'ink-storage') from None
        self.pages=pages
        self.file=file
        self.loaded=self.vault

    def save(self,code,page):
        require(len(page['queue'])<=MAX_OUTBOX and len(apply(page))<=MAX_MARKS,409,'full')
        page['rev']=secrets.token_hex(16)
        pages={**self.pages,code:page}
        raw=encode(pages)
        require(len(raw)<=LIMIT,409,'full')
        try:
            atomic_write(self.file,raw)
        except OSError:
            self.loaded=None
            raise Refusal(503,'ink-storage') from None
        self.pages=pages

    def text(self,uid):
        if not self.cached or self.cached[0]!=uid:
            value=self.view.fetch('book',uid)['book']
            text=Text(value['blocks'])
            text.pictures=self.pictures.get(uid,[])
            self.cached=(uid,text)
        return self.cached[1]

    @staticmethod
    def summary(text,page,**fields):
        if getattr(text,'pictures',None):
            fields['pictures']=text.pictures
        return dict(lines=list(visible(text,page)),notice=page['notice'],rev=page['rev'],**fields)

    def marked_prior(self,book):
        prior=self.prior_zh.get(book)
        if not prior:
            return
        page=self.pages.get(self.books[prior][0])
        if not page:
            return
        # Cache only marker presence/type within this immutable publication and page
        # revision. Every call still requires the requesting browser's epoch.
        checked=self.prior_check.get(prior)
        if not checked or checked[0]!=page['rev']:
            row=next(visible(self.text(prior),page),None)
            checked=(page['rev'],row is not None,bool(row and 'picture' in row))
            self.prior_check[prior]=checked
        if checked[1]:
            return prior

    def phone(self,uid,args):
        op=args.get('op')
        require(type(op) is str and op in FIELDS and
                args.keys()=={'op','id','version','epoch','revision'}|FIELDS[op])
        require(self.access(uid) and self.access(uid)==args['epoch'],403,'ink-denied')
        book=args['id']
        require(hex_id(book,24) and book in self.books and self.view.revision==args['revision'] and
                self.view.lookup[book]['version']==args['version'],404,'missing')
        self.load()
        code,body=self.books[book]
        text=self.text(book)
        page=self.pages.get(code,fresh())
        if op=='receipt':
            require(hex_id(args['event'],32))
            old=page['receipts'].get(args['event'])
            if not old or old.get('owner')!=uid or old['op'] not in ('create','duplicate'):
                return dict(received=False)
            return self.summary(text,page,received=True,duplicate=old['op']=='duplicate',mark=old['mark'])
        if op in ('list','shelf'):
            if op=='shelf':
                require(args['entry'] in ('star','resume'))
            result=self.summary(text,page)
            prior=self.marked_prior(book)
            if prior:
                ref=dict(id=prior,version=self.view.lookup[prior]['version'])
                point=self.store.data.get('progress') or {}
                resume_prior=(point.get('id')==prior and point.get('version')==ref['version'])
                if op=='shelf' and (resume_prior if args['entry']=='resume' else not result['lines']):
                    # Serve the original rendition and its own positions as
                    # a unit. Never move old ranges or thoughts to a revision.
                    old=self.pages[self.books[prior][0]]
                    return dict(self.summary(self.text(prior),old),selected=ref)
                result['markedEdition']=ref
                if self.prior_check[prior][2]:
                    result['priorPicture']=True
            return result
        page=copy.deepcopy(page)
        if op=='dismiss':
            require(hex_id(args['notice'],32) and page['notice']==args['notice'],409,'changed')
            page['notice']=''
            self.save(code,page)
            return dict(ok=True)
        if op=='idea':
            self.identify(text,page,args)
            return dict(idea=apply(page)[args['mark']]['idea'])
        event=args['event']
        require(hex_id(event,32))
        signature=key('event',body,op,sorted((k,args[k]) for k in FIELDS[op]))
        previous=page['receipts'].get(event)
        if previous:
            require(previous['op']!='blocked' and previous['signature']==signature and
                    previous.get('owner',uid)==uid,409,'already')
            return self.summary(text,page,mark=previous['mark'],duplicate=previous['op']=='duplicate')
        stamp=int(self.store.clock())
        action=dict(op=op,event=event,time=stamp,body=body,destination=self.destination())
        if op in ('create','picture'):
            if op=='picture':
                token=args['picture']
                require(hex_id(token,32) and text.pictures.count(token)==1,409,'changed')
                anchor=dict(kind='image',version=1,picture=token)
                match=next((m for m in visible(text,page) if m.get('picture')==token),None)
            else:
                anchor=text.anchor(args['start'],args['end'])
                match=next((m for m in visible(text,page)
                            if m.get('start')==args['start'] and m.get('end')==args['end']),None)
            if match:
                # A lost reply retried after the original line was removed
                # must never create a replacement or make it undoable.
                page['receipts'][event]=dict(signature=signature,mark=match['mark'],time=stamp,op='duplicate',owner=uid)
                self.save(code,page)
                return self.summary(text,page,mark=match['mark'],duplicate=True)
            target=event
            require(target not in apply(page),409,'already')
            if op=='picture':
                action['snapshot']=self.pin(book,text.pictures.index(token))
                action['op']=op='create'
            action['anchor']=anchor
        elif op=='undo':
            creation=args['creation']
            require(hex_id(creation,32) and creation!=event)
            added=page['receipts'].get(creation)
            if not added:
                # A lossy connection can deliver undo before create.
                page['receipts'][creation]=dict(op='blocked',time=stamp,owner=uid)
                action=None
                target=creation
            else:
                require(added.get('owner')==uid,409,'changed')
                require(added['op']=='create' and 0<=stamp-added['time']<=10,409,'elapsed')
                target=added['mark']
                current=apply(page).get(target)
                require(current and current['seal']==added.get('seal',creation)
                        and current['remove'] and not current['idea'] and
                        any(m['mark']==target for m in visible(text,page)),409,'changed')
                action.update(op='remove',base=current['seal'])
        else:
            item=self.identify(text,page,args,body if op=="append" else None)
            target=item['mark']
            action.update(base=apply(page)[target]['seal'])
            if op=='append':
                action['value']=thought(args['value'])
                require(len(apply(page)[target]['idea'])+len(action['value'])+32<=MAX_IDEA,409,'full')
            else:
                require(item['remove'] and not item['hasIdea'],409,'changed')
        if action:
            action['mark']=target
            page['queue'].append(action)
        receipt=dict(signature=signature,mark=target,time=stamp,op=op,owner=uid)
        if op=='append':
            receipt.update(parent=item['seal'],body=body)
        page['receipts'][event]=receipt
        self.save(code,page)
        return self.summary(text,page,mark=target,duplicate=False)

    @staticmethod
    def identify(text,page,args,append_body=None):
        require(hex_id(args['mark'],32) and hex_id(args['seal'],32))
        item=next((m for m in visible(text,page) if m['mark']==args['mark']),None)
        require(item,409,"changed")
        # Two composers may have started on the same seal. Rebase only over
        # an uninterrupted chain of acknowledged appends on that exact line.
        # A removal, external edit, edition change or ambiguous anchor stops it.
        latest=item["seal"]
        if append_body:
            seen=set()
            while latest!=args["seal"] and latest not in seen:
                seen.add(latest)
                receipt=page["receipts"].get(latest,{})
                if (receipt.get("op")!="append" or receipt.get("body")!=append_body or
                        receipt.get("mark")!=args["mark"] or "review" in receipt):
                    break
                latest=receipt.get("parent")
        require(latest==args["seal"],409,"changed")
        return item

    def destination(self):
        peer=self.peer()
        return key('archive',peer['secret']) if peer else ''

    def pins(self):
        # Acknowledged but not yet archived. No reader endpoint or media URL
        # can resolve this separate, private, content-addressed store.
        return Copies(self.store.root,'ink-pins-'+self.vault)

    def pin(self,book,slot):
        try:
            media=self.view.fetch('book',book)['book']['media'][slot]
            frame=base64.b64decode(self.view.fetch('media',media['url'])['image'],validate=True)
            require(0<len(frame)<=6<<20 and frame.startswith(b'\xff\xd8\xff') and frame.endswith(b'\xff\xd9'),
                    409,'changed')
            return self.pins().save(frame)
        except (IndexError,KeyError,OSError,ValueError):
            raise Refusal(503,'ink-storage') from None

    def frame(self,vault,query):
        # The sole authenticated desktop peer can request the *current head*
        # by ticket and event. Never accept a digest, URL or path as a selector.
        with self.store.lock:
            require(self.access() and self.vault==vault,403,'ink-denied')
            require(type(query) is dict and query.keys()=={'code','body','event','ticket','offset'})
            self.load()
            code,body,offset=query['code'],query['body'],query['offset']
            require(hex_id(code,32) and hex_id(body,64) and type(offset) is int and
                    0<=offset<6<<20 and offset%(384<<10)==0)
            task=self.task(code,body)
            op=task.get('op')
            require(op and task.get('ticket')==query['ticket'] and op['event']==query['event']
                    and op['op']=='create' and op.get('snapshot') and
                    (not op['destination'] or op['destination']==self.destination()),409,'changed')
            try:
                frame=self.pins().load(op['snapshot'],6<<20)
            except (OSError,ValueError):
                raise Refusal(503,'ink-storage') from None
            require(offset<len(frame))
            return dict(part=base64.b64encode(frame[offset:offset+(384<<10)]).decode('ascii'),size=len(frame))

    def release(self,snapshot):
        if snapshot and not any(i.get('snapshot')==snapshot for p in self.pages.values() for i in p['queue']):
            try:
                if hex_id(snapshot,64):
                    (self.pins().root/snapshot).unlink(missing_ok=True)
            except (OSError,ValueError):
                pass

    def ticket(self,code,body,page):
        return key('ink',self.access(),code,body,page['rev'],(code,body) in self.allowed,
                   sorted(self.authorized.get((code,body),())))

    def task(self,code,body):
        page=self.pages.get(code,fresh())
        op=next(iter(page['queue']),None)
        archive_only=(code,body) not in self.allowed
        if archive_only and (not op or not op['destination'] or op['destination']!=self.destination()
                             or op['body']!=body or any(c==code for c,_ in self.allowed)):
            return dict(op=None)
        draft=None
        if op and op['op']!='remove':
            # The desktop can keep an unplaceable quote for manual review.
            # Never include other records or previously written thoughts.
            anchor=op.get('anchor') or page['records'].get(op['mark'],{}).get('anchor')
            draft=dict(quote=anchor.get('exact','') if anchor else '',
                       values=[e['value'] for e in page['queue']
                               if e['mark']==op['mark'] and e['op']=='append'])
        extra={}
        pictures=self.authorized.get((code,body))
        if pictures:
            extra['pictures']=sorted(pictures)
        if op:
            anchor=op.get('anchor') or page['records'].get(op['mark'],{}).get('anchor',{})
            if anchor.get('kind')=='image':
                extra['archivePicture']=anchor['picture']
        return dict(code=code,body=body,ticket=self.ticket(code,body,page),**extra,
                    known=bool(page['records']),op=op,archiveOnly=archive_only,draft=draft)

    def tasks(self,vault):
        """For the enrolled Mac only. The path never travels with an
        underline. Prioritize receipts, then cycle through the visible set
        so a large directory cannot overflow or starve the control channel.
        """
        with self.store.lock:
            if not self.access() or self.vault!=vault:
                return []
            self.load()
            slots=list(self.allowed)
            start=self.cursor%max(1,len(slots))
            ready=[p for p in slots if self.pages.get(p[0],{}).get('queue')]
            # Removing the last reading grant immediately removes the book,
            # but must not strand confirmed edits made while the laptop slept.
            # Only the original paired computer can finish that handoff.
            visible_codes={code for code,_ in slots}
            ready.extend((code,page['queue'][0]['body']) for code,page in self.pages.items()
                         if page['queue'] and code not in visible_codes)
            # Image positions add variable-size metadata. Advance by the
            # inspected slots, not a fixed stride: never skip the head of a
            # small shelf or starve a full batch's unvisited tail.
            result=[]
            size=0
            priority=set(ready)
            for code,body in dict.fromkeys(ready):
                task=self.task(code,body)
                if not task.get('ticket'):continue
                size+=len(encode(task))
                if size>1<<20:return result
                result.append(task)
            for offset in range(min(256,len(slots))):
                slot=slots[(start+offset)%len(slots)]
                if slot not in priority:
                    task=self.task(*slot)
                    if task.get('ticket'):
                        size+=len(encode(task))
                        if size>1<<20:break
                        result.append(task)
                self.cursor=start+offset+1
            return result

    def accept(self,vault,report):
        """A reply is conditional on the grant, publication, queue head and
        previous receipt. Store the verified replacement and remove its event
        in the same atomic write. Never drop a thought on a conflict.
        """
        with self.store.lock:
            require(self.access() and self.vault==vault,403,'ink-denied')
            require(type(report) is dict and
                    report.keys()=={'code','body','ticket','event','result','records','source'})
            self.load()
            code,body=report['code'],report['body']
            require(hex_id(code,32) and hex_id(body,64),409,'changed')
            expected=self.task(code,body)
            require(expected.get('ticket') and report['ticket']==expected['ticket'],409,'changed')
            page=copy.deepcopy(self.pages.get(code,fresh()))
            queue=page['queue']
            require(report['event']==(queue[0]['event'] if queue else ''),409,'changed')
            require(report['result'] in (('ok','changed','duplicate') if queue else ('snapshot',)) and
                    hex_id(report['source'],32) and type(report['records']) is list and
                    len(report['records'])<=MAX_MARKS)
            if expected['archiveOnly']:
                require(not report['records'] and queue,409,'changed')
                # Only acknowledge the already saved action. No new content
                # or historic thoughts may be sent back for withdrawn books.
                marks=page['records']
                if report['result']=='ok':
                    marks=apply(dict(records=marks,queue=queue[:1]))
                    if queue[0]['mark'] in marks:
                        marks[queue[0]['mark']]['seal']=report['source']
            else:
                text=self.text(self.allowed[code,body])
                marks={}
            eligible=self.authorized.get((code,body),set()).copy()
            if queue:
                head=queue[0]
                anchor=head.get('anchor') or page['records'].get(head['mark'],{}).get('anchor',{})
                if anchor.get('kind')=='image':
                    # The just archived image may have been replaced while the
                    # computer was asleep. Acknowledge only this exact old mark.
                    eligible.add(anchor['picture'])
            for item in report['records']:
                require(type(item) is dict and item.keys() in (
                        {'mark','seal','start','end','idea','remove'},{'mark','seal','picture','idea','remove'})
                        and hex_id(item['mark'],32) and item['mark'] not in marks and
                        hex_id(item['seal'],32) and shareable(item['idea']) and type(item['remove']) is bool)
                if 'picture' in item:
                    require(hex_id(item['picture'],32) and item['picture'] in eligible,409,'changed')
                    anchor=dict(kind='image',version=1,picture=item['picture'])
                else:
                    anchor=text.anchor(item['start'],item['end'])
                marks[item['mark']]=dict(idea=item['idea'],seal=item['seal'],remove=item['remove'],anchor=anchor)
                old=page['records'].get(item['mark'])
                if old and old['seal']==item['seal'] and 'ticket' in old:
                    marks[item['mark']]['ticket']=old['ticket']
            if queue:
                op=queue.pop(0)
                target=op['mark']
                row=marks.get(target)
                if report['result']=='duplicate':
                    # Desktop marked this same image before receiving our
                    # create. Preserve later thoughts, but never let a delayed
                    # undo remove the other device's independent record.
                    require(op.get('snapshot') and not expected['archiveOnly'] and not row,409,'changed')
                    found=[m for m,v in marks.items() if v['anchor']==op['anchor']]
                    require(len(found)==1,409,'changed')
                    other=found[0]
                    receipt=page['receipts'][op['event']]
                    receipt.update(op='duplicate',mark=other)
                    for follower in list(queue):
                        if follower['mark']!=target:continue
                        if follower['op']=='remove':
                            queue.remove(follower)
                            continue
                        follower['mark']=other
                        page['receipts'][follower['event']]['mark']=other
                        if follower.get('base')==op['event']:
                            follower['base']=marks[other]['seal']
                elif report['result']=='ok':
                    require((not row if op['op']=='remove' else
                             row and (op['op']=='create' or row['idea'].endswith(op['value']))),409,'changed')
                    if op['op']=='create':
                        page['receipts'][op['event']]['seal']=row['seal']
                    # Receipt of the exact same edit is not a concurrent edit.
                    # An open phone composer keeps its original handle. The
                    # desktop still has to match the actual latest block seal.
                    if row:
                        row['ticket']=op['event']
                    for follow in queue:
                        if follow.get('base')==op['event'] and follow['mark']==target:
                            require(row,409,'changed')
                            follow['base']=row['seal']
                else:
                    page['notice']=secrets.token_hex(16)
                    for other in [op]+list(queue):
                        if other['mark']==target:
                            if other['op']!='remove':
                                page['receipts'][other['event']]['review']=other
                            if other in queue:queue.remove(other)
            if (report['event'] or marks!=page['records'] or page['source']!=report['source']):
                page.update(records=marks,source=report['source'])
                self.save(code,page)
                if report['event'] and report['result']!='changed':
                    self.release(op.get('snapshot'))
            return self.task(code,body)
