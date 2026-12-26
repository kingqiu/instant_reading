"""MacBook side of the opt-in handoff. No copy of this module is installed on
the mobile host. Resolve an exact local source, then reuse the desktop capture
lock, mapping checks, pre-write backups, two-file commit and read-back.
"""
from datetime import datetime
import base64
import json
import picture_notes
import os
import re

import annotations
import capture
from annotations import guard
from storage import StoreError
from ink_text import Text, shareable, thought, MAX_IDEA
from mobile_ink import edition, MAX_MARKS
from mobile_store import private_dir, private_file, atomic_write, hex_id
from shelf_text import extract, PRIVATE
from star_source import sha
from transport import encode, Refusal
from vault_source import SourceIssue, key

MOBILE=re.compile(r'ann_qym_([0-9a-f]{32})')
META={'time','capture_source','type','quote_hash','location_hint','confidence','html_anchor','qingyue_anchor'}


def records(doc,rows,text):
    """Export anchored text and verified current picture annotations in the actual annotation section.
    A loose matching heading in a summary or an attachment cannot be deleted.
    Never forward raw Markdown, paths, counters, or unselected context.
    """
    if not doc:
        return {}
    original=doc['text']
    guard(not PRIVATE.search(capture._header(original)) and '\x00' not in original)
    sections=list(re.finditer(r'^## 标注记录[ \t]*\r?$',original,re.M))
    guard(len(sections)==1)
    start=sections[0].end()
    after=re.compile(r'^## ',re.M).search(original,start)
    end=after.start() if after else len(original)
    blocks=list(annotations.BLOCK.finditer(original))
    guard(len(blocks)==len(rows))
    result={}
    for block,row in zip(blocks,rows):
        if (block.start()<start or block.end()>end or row['id']!=block[1] or
                not row['safe'] or not row['quote'] or row['unlocated'] or not shareable(row['idea'])):
            continue
        fields=[m.groups() for t in block[2].splitlines() if (m:=annotations.META.match(t))]
        attrs=dict(fields)
        if row.get('picture'):
            token=row['picture']['picture']
            if token not in getattr(text,'pictures',()) or not attrs.keys()<=picture_notes.META:
                continue
            mobile=MOBILE.fullmatch(row['id'])
            mark=mobile[1] if mobile else key('record',doc['path'],row['id'])
            guard(mark not in result)
            public=dict(mark=mark,seal=key('block',doc['path'],block[0].rstrip('\r\n')),
                        picture=token,idea=row['idea'],remove=picture_notes.removable(row,block))
            result[mark]=(public,block,row)
            continue
        if (len(fields)!=len(attrs) or not attrs.keys()<=META or
            attrs.get('type') not in ('highlight','highlight-with-note') or
            ('html_anchor' in attrs or 'qingyue_anchor' in attrs) and not row['anchor']):
            continue
        pos=text.locate(row['quote'],row['anchor'])
        if not pos:
            continue
        try:
            text.anchor(*pos)
        except Refusal:
            continue
        mobile=MOBILE.fullmatch(row['id'])
        mark=mobile[1] if mobile else key('record',doc['path'],row['id'])
        guard(mark not in result)
        # A "highlight" can have a later appended thought. Even an empty
        # thought marker or unknown type forbids destructive operations.
        pure=(not row['idea'] and not row['marker'] and attrs['type']=='highlight'
              and bool(row['time']) and bool(attrs.get('capture_source')))
        seal=key('block',doc['path'],block[0].rstrip('\r\n'))
        public=dict(mark=mark,seal=seal,start=pos[0],end=pos[1],idea=row['idea'],remove=pure)
        result[mark]=(public,block,row)
    ranges={}
    for item,_,_ in result.values():
        pos=item.get('picture') or (item['start'],item['end'])
        if pos in ranges:
            item['remove']=ranges[pos]['remove']=False
        ranges[pos]=item
    return result


def edit(original,rows,entry,op,stamp):
    """Change exactly one verified block. Check every other parsed field."""
    item,block,row=entry
    nl='\r\n' if '\r\n' in block[0] else '\n'
    if op['op']=='remove':
        guard(item['remove'] and not row['idea'] and not row['marker'])
        changed=original[:block.start()]+original[block.end():]
        keep=[r for r in rows if r is not row]
    else:
        value=thought(op['value'])
        addition=stamp[:16].replace('T',' ')+' 补充\n'+value
        pos=block.start()+len(block[0].rstrip('\r\n'))
        inserted='\n\n'+('' if row['marker'] else '我的想法：\n')+addition
        changed=original[:pos]+inserted.replace('\n',nl)+original[pos:]
        idea=(row['idea']+'\n\n'+addition).strip()
        guard(shareable(idea) and len(idea)<=MAX_IDEA)
        keep=[dict(r,idea=idea,marker=1) if r is row else r for r in rows]
    def fields(items):
        return [{k:v for k,v in r.items() if k!='end'} for r in items]
    guard(fields(annotations.parse(changed))==fields(keep))
    return changed


class Archive:
    def __init__(self,client):
        self.client=client
        self.seen={}
        self.events=client.file.with_suffix('.receipts')

    def check(self,data):
        with self.client.lock:
            guard(self.client.data and self.client.data['secret']==data['secret'] and
                  self.client.data['vault']==data['vault'] and not self.client.stop.is_set())

    def receipts(self):
        try:
            with os.fdopen(private_file(self.events,os.O_RDONLY),'rb') as f:
                value=json.loads(f.read((4<<20)+1))
            guard(type(value) is dict)
            return value
        except FileNotFoundError:
            return {}

    def frame(self,data,task,exchange):
        op=task.get('op') or {}
        if not op.get('snapshot'):
            return
        guard(op['op']=='create' and op['anchor']['kind']=='image' and hex_id(op['snapshot'],64))
        size=None
        frame=bytearray()
        while size is None or len(frame)<size:
            self.check(data)
            query=dict(code=task['code'],body=task['body'],ticket=task['ticket'],
                       event=op['event'],offset=len(frame))
            reply=exchange(data['pin'],data['secret'],kind='ink-frame',query=query)
            if size is None:size=reply['size']
            guard(type(size) is int and 0<size<=6<<20 and size==reply['size'])
            part=base64.b64decode(reply['part'],validate=True)
            guard(len(part)==min(384<<10,size-len(frame)))
            frame.extend(part)
        guard(sha(frame)==op['snapshot'])
        return bytes(frame)

    def apply(self,index,source,rev,db,index_rev,doc,rows,text,task,entries,frame=None):
        op=task['op']
        if not op:
            return 'snapshot',doc,entries
        mark,event=op['mark'],op['event']
        guard(hex_id(mark,32) and hex_id(event,32) and type(op['time']) is int
              and op['op'] in ('create','append','remove'))
        origin=source['source_vault_path']
        stamp=datetime.fromtimestamp(op['time']).astimezone().isoformat(timespec='seconds')
        ident=key(task['code'],event)
        ledger=self.receipts()
        pending=ledger.get(ident)
        old=doc['text'] if doc else ''
        original_rev=doc['rev'] if doc else ''
        if pending:
            # The acknowledgement may have disappeared after a successful
            # disk commit. Only a known postimage authorizes that receipt.
            guard(pending['op']==key(op))
            if key(old)==pending['after']:
                return 'ok',doc,entries
            if original_rev!=pending['before']:
                return 'changed',doc,entries
        if op['op']=='create':
            guard(event==mark)
            anchor=op['anchor']
            html=source['source_kind']=='html'
            original=old if doc else capture._template(source,stamp)
            picture=None
            if anchor.get('kind')=='image':
                token=anchor['picture']
                guard(hex_id(token,32) and token in text.pictures and frame and sha(frame)==op['snapshot'])
                same=[v for v in entries.values() if v[0].get('picture')==token]
                if mark in entries:
                    return 'changed',doc,entries
                if same:
                    if len(same)==1 and not task['archiveOnly']:
                        return 'duplicate',doc,entries
                    return 'changed',doc,entries
                quote,picture=picture_notes.markup(index.store,token,frame)
                exact=None
            else:
                pos=text.locate(anchor['exact'],anchor)
                if mark in entries or not pos or any((v[0].get('start'),v[0].get('end'))==pos for v in entries.values()):
                    return 'changed',doc,entries
                exact=text.anchor(*pos)
                quote,_,exact=capture._selection(dict(quote=exact['exact'],anchor=exact),html)
            new,_=capture._append(original,rows,quote,'',exact,html,stamp,mobile_id=mark,picture=picture)
        else:
            entry=entries.get(mark)
            if (not entry or op['base']!=entry[0]['seal'] or
                    (op['op']=='remove' and not entry[0]['remove'])):
                return 'changed',doc,entries
            new=edit(old,rows,entry,op,stamp)
        path=doc['path'] if doc else capture._path(source,stamp)
        next_rows=list(annotations.parse(new))
        preview=records(dict(path=path,text=new),next_rows,text)
        guard((mark not in preview) if op['op']=='remove' else mark in preview)
        updated=capture._update(db,source,origin,path,len(next_rows),datetime.now().astimezone().isoformat(timespec='seconds'))
        guard(len(ledger)<16000)
        ledger[ident]=dict(op=key(op),before=original_rev,after=key(new))
        atomic_write(self.events,encode(ledger))
        saved=capture._commit(index,path,original_rev,new,index_rev,updated,origin,rev)
        return 'ok',saved,preview

    def process(self,data,vault,path,task,frame=None):
        index=self.client.index
        spec=vault.spec(path)
        raw=vault.read_star(path,spec)
        _,body=extract(path,spec['kind'],raw)
        guard(sha(encode(body))==task['body'])
        text=Text(body['blocks'])
        # Only exchange the tokens selected by the authenticated publication.
        # Never fetch surrounding files to determine visibility on the phone.
        text.pictures=set(task.get('pictures',[]))
        if task.get('archivePicture'):
            text.pictures.add(task['archivePicture'])
        with capture.LOCK:
            self.check(data)
            source,rev=capture._source(index,path)
            guard(sha(raw)==rev)
            db,index_rev=capture._load_index(index.store)
            doc,rows,_=capture._resolve(index,source,db)
            entries=records(doc,rows,text)
            vault.verify_one(path,spec)
            self.check(data)
            result,doc,entries=self.apply(index,source,rev,db,index_rev,doc,rows,text,task,entries,frame)
            guard(len(entries)<=MAX_MARKS)
            if result=='changed' and task['draft']:
                # A quote edited out before the laptop came online, or a
                # concurrent thought, must not be silently dropped or applied
                # to the wrong passage. This private copy never enters a vault.
                draft=task['draft']
                folder=private_dir(self.client.review_folder)
                name=key(task['code'],task['op']['event'])+'.txt'
                value='\n\n'.join([path,draft['quote'],*draft['values']]).strip()+'\n'
                atomic_write(folder/name,value.encode())
            origin=key(doc['rev'] if doc else '')
            rows=[v[0] for v in entries.values()]
            if task['archiveOnly']:
                entry=entries.get(task['op']['mark'])
                origin=entry[0]['seal'] if entry else key('absent')
                rows=[]
            return dict(code=task['code'],body=task['body'],ticket=task['ticket'],
                        event=task['op']['event'] if task['op'] else '',result=result,
                        source=origin,records=rows)

    def sync(self,data,vault,tasks,exchange):
        index=self.client.index
        if not getattr(index,'store',None):
            return False
        index.touch()
        paths={}
        for path,doc in index.data[0].items():
            if doc['kind'] in ('md','html'):
                code=edition(path)
                paths[code]=None if code in paths else path
        notes={src:p for p,(_,src,_) in list(index.fields.items()) if src and type(src) is str}
        notes.update({src:p for p,src in getattr(index,'capture_pending',{}).items()})
        complete=True
        limit=16
        for task in tasks:
            code=task['code']
            path=paths.get(code)
            if not path or not (path in notes or task['op'] or task['known']):
                continue
            sig=index.data[0].get(notes.get(path),{}).get('sig')
            if not task['op'] and sig and self.seen.get(code)==(task['ticket'],sig):
                continue
            try:
                while limit:
                    self.check(data)
                    frame=self.frame(data,task,exchange)
                    report=self.process(data,vault,path,task,frame)
                    self.check(data)
                    limit-=1
                    reply=exchange(data['pin'],data['secret'],kind='ink',report=report)
                    if report['event']:
                        ledger=self.receipts()
                        if ledger.pop(key(code,report['event']),None):
                            atomic_write(self.events,encode(ledger))
                    task=reply['following']
                    if not task['op']:
                        if task.get('ticket'):
                            self.seen[code]=(task['ticket'],sig)
                        else:
                            self.seen.pop(code,None)
                        break
                if not limit:
                    break
            except (Refusal,OSError,SourceIssue,ValueError,KeyError,StoreError):
                complete=False
        return complete
