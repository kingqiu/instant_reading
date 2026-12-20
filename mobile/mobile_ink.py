"""Personal underlines. This controller sees only previously published text.
No filesystem path, raw archive block, neighbor or account is a reader argument.
All methods are serialized by Cabinet.lock, including the desktop handoff.
"""
import copy
import json
import os
import secrets

from ink_text import Text, MAX_IDEA, shareable, thought
from mobile_store import atomic_write, private_file, hex_id, DAY, REMEMBER_DAYS
from star_source import nfc, TEXT
from transport import Refusal, encode, require
from vault_source import key

LIMIT = 24 << 20
MAX_MARKS = 1500
MAX_OUTBOX = 400
FIELDS = {
    'list': set(), 'idea': {'mark','seal'}, 'create': {'event','start','end'},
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
        pos=text.locate(a['exact'],a)
        if pos:
            yield dict(mark=uid,start=pos[0],end=pos[1],hasIdea=bool(item['idea']),
                       remove=item['remove'] and not item['idea'],seal=item.get('ticket',item['seal']))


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
        if view is None:
            return
        stars=getattr(view,'stars',None)
        directory=getattr(view,'directory',view)
        def register(path,row):
            uid=row['id']
            if uid in view.lookup and row['spec']['kind'] in TEXT:
                self.books[uid]=(edition(path),row['copies'][0])
                self.allowed.setdefault(self.books[uid],uid)
        if stars and stars.vault:
            self.vault=stars.vault['id']
            for path,row in stars.rows.items():
                register(path,row)
        if directory:
            vid=directory.manifest['vault']['id']
            if self.vault and vid!=self.vault:
                self.vault=''
                self.books={}
                self.allowed={}
                return
            self.vault=vid
            for path,row in directory.manifest['rows'].items():
                register(path,row)

    def options(self):
        self.mount()
        current=self.store.data.get('writer')
        return dict(available=bool(self.vault),selected=current['id'] if current else '',
                    fence=key('ink-setting',self.vault,current))

    def configure(self,args):
        require(args.keys()=={'id','enabled','fence'} and type(args['enabled']) is bool and
                hex_id(args['id'],24))
        state=self.options()
        uid=args['id']
        require(args['fence']==state['fence'] and uid in self.store.data['records'],409,'stale')
        if args['enabled']:
            require(self.vault and self.store.data['enabled'],409,'stale')
            self.load()
            if self.access(uid):
                return dict(ok=True)
            setting=dict(id=uid,vault=self.vault,epoch=secrets.token_hex(16))
        else:
            require(uid==state['selected'],409,'stale')
            setting=None
        self.store.commit(writer=setting)
        return dict(ok=True)

    def access(self,uid=None):
        self.mount()
        writer=self.store.data.get('writer')
        if not writer or writer['vault']!=self.vault or not self.store.data['enabled']:
            return ''
        row=self.store.data['records'].get(writer['id'])
        now=self.store.clock()
        if (not row or (uid is not None and writer['id']!=uid) or row['locked'] or
            not 0<=now-row['seen']<REMEMBER_DAYS*DAY or row['key'] and now-row['verified']>=30*DAY):
            return ''
        return writer['epoch']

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
        pair=self.books[uid]
        if not self.cached or self.cached[0]!=pair:
            value=self.view.fetch('book',uid)['book']
            self.cached=(pair,Text(value['blocks']))
        return self.cached[1]

    @staticmethod
    def summary(text,page,**fields):
        return dict(lines=list(visible(text,page)),notice=page['notice'],rev=page['rev'],**fields)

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
        if op=='list':
            return self.summary(text,page)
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
            require(previous['op']!='blocked' and previous['signature']==signature,409,'already')
            return self.summary(text,page,mark=previous['mark'],duplicate=previous['op']=='duplicate')
        stamp=int(self.store.clock())
        action=dict(op=op,event=event,time=stamp,body=body,destination=self.destination())
        if op=='create':
            anchor=text.anchor(args['start'],args['end'])
            match=next((m for m in visible(text,page) if m['start']==args['start'] and m['end']==args['end']),None)
            if match:
                # A lost reply retried after the original line was removed
                # must never create a replacement or make it undoable.
                page['receipts'][event]=dict(signature=signature,mark=match['mark'],time=stamp,op='duplicate')
                self.save(code,page)
                return self.summary(text,page,mark=match['mark'],duplicate=True)
            target=event
            require(target not in apply(page),409,'already')
            action['anchor']=anchor
        elif op=='undo':
            creation=args['creation']
            require(hex_id(creation,32) and creation!=event)
            added=page['receipts'].get(creation)
            if not added:
                # A lossy connection can deliver undo before create.
                page['receipts'][creation]=dict(op='blocked',time=stamp)
                action=None
                target=creation
            else:
                require(added['op']=='create' and 0<=stamp-added['time']<=10,409,'elapsed')
                target=added['mark']
                current=apply(page).get(target)
                require(current and current['seal']==added.get('seal',creation)
                        and current['remove'] and not current['idea'] and
                        any(m['mark']==target for m in visible(text,page)),409,'changed')
                action.update(op='remove',base=current['seal'])
        else:
            item=self.identify(text,page,args)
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
        page['receipts'][event]=dict(signature=signature,mark=target,time=stamp,op=op)
        self.save(code,page)
        return self.summary(text,page,mark=target,duplicate=False)

    @staticmethod
    def identify(text,page,args):
        require(hex_id(args['mark'],32) and hex_id(args['seal'],32))
        item=next((m for m in visible(text,page) if m['mark']==args['mark']),None)
        require(item and item['seal']==args['seal'],409,'changed')
        return item

    def destination(self):
        peer=self.peer()
        return key('archive',peer['secret']) if peer else ''

    def ticket(self,code,body,page):
        return key('ink',self.access(),code,body,page['rev'],(code,body) in self.allowed)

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
            draft=dict(quote=anchor['exact'] if anchor else '',
                       values=[e['value'] for e in page['queue']
                               if e['mark']==op['mark'] and e['op']=='append'])
        return dict(code=code,body=body,ticket=self.ticket(code,body,page),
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
            self.cursor+=256
            ready=[p for p in slots if self.pages.get(p[0],{}).get('queue')]
            # Removing the last reading grant immediately removes the book,
            # but must not strand confirmed edits made while the laptop slept.
            # Only the original paired computer can finish that handoff.
            visible_codes={code for code,_ in slots}
            ready.extend((code,page['queue'][0]['body']) for code,page in self.pages.items()
                         if page['queue'] and code not in visible_codes)
            keys=dict.fromkeys(ready+slots[start:start+256])
            result=[]
            size=0
            for code,body in keys:
                task=self.task(code,body)
                if not task.get('ticket'):continue
                size+=len(encode(task))
                if size>1<<20:break
                result.append(task)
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
            require(report['result'] in (('ok','changed') if queue else ('snapshot',)) and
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
            for item in report['records']:
                require(type(item) is dict and item.keys()=={'mark','seal','start','end','idea','remove'}
                        and hex_id(item['mark'],32) and item['mark'] not in marks and
                        hex_id(item['seal'],32) and shareable(item['idea']) and type(item['remove']) is bool)
                marks[item['mark']]=dict(idea=item['idea'],seal=item['seal'],remove=item['remove'],
                                         anchor=text.anchor(item['start'],item['end']))
                old=page['records'].get(item['mark'])
                if old and old['seal']==item['seal'] and 'ticket' in old:
                    marks[item['mark']]['ticket']=old['ticket']
            if queue:
                op=queue.pop(0)
                target=op['mark']
                row=marks.get(target)
                if report['result']=='ok':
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
            return self.task(code,body)
