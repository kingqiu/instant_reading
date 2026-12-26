"""Desktop whole-figure annotations. The browser never supplies bytes, a target
filename, or a storage location. Re-derive the exact figure on confirmation.
"""
import base64
import re
import secrets
import time
from datetime import datetime
from urllib.parse import unquote

import annotations
import capture
import htmlpreview
from annotations import guard
from ink_picture import VECTOR, EMBED, identity, digest
from shelf_raster import Rasterizer
from shelf_text import extract
from storage import StoreError, picture_path
from vault_source import SourceIssue

CHANGED = '文章或配图已变化，请重新打开核对。'
UNAVAILABLE = '这张图暂时无法生成安全副本，未添加标记。'
META = {'time','capture_source','type','quote_hash','location_hint','confidence',
        'media_type','media_src','media_alt','media_index','media_hash','html_anchor','qingyue_picture'}


def markup(store, token, jpeg):
    snapshot=store.save_picture(jpeg)
    return ('![['+picture_path(snapshot)+']]',
            dict(version=1,kind='image',picture=token,snapshot=snapshot))


def removable(row, block):
    fields=[m[1] for line in block[2].splitlines() if (m:=annotations.META.match(line))]
    return bool(row.get('picture') and row['safe'] and row['time'] and
                not row['marker'] and not row['idea'] and set(fields)<=META)


class Figures:
    def __init__(self,index,path,rev):
        self.index, self.path = index,path
        self.inline={}
        self.coords=[]
        self.targets=[]
        self.hashes={}
        html=index.data[0][path]['kind']=='html'
        if html:
            raw=index.store.asset(path)[0]
            guard(digest(raw)==rev,CHANGED)
            raw=htmlpreview._decode(raw).encode()
        else:
            note=index.store.read(path)
            guard(note['rev']==rev,CHANGED)
            raw=note['text'].encode()

        def resolve(value):
            clean=value.split('|',1)[0].strip()
            if not html:
                clean=re.sub(r'''\s+(?:"[^"]*"|'[^']*')$''','',clean).strip('<>')
            found=index.resolve(path,clean)
            if len(found)!=1 or index.data[0].get(found[0],{}).get('kind')!='image':
                return ''
            self.targets.append(unquote(clean))
            return found[0]

        _,self.body=extract(path,'html' if html else 'md',raw,inline=self.inline,
                            resolve=resolve,coords=self.coords,desktop=True)

    def figure(self,i):
        guard(type(i) is int and 0<=i<len(self.body['images']),CHANGED)
        ref=self.body['images'][i][0]
        if ref in self.inline:
            return ref,self.inline[ref]
        guard(self.index.data[0].get(ref,{}).get('kind')=='image',CHANGED)
        return ref,self.index.store.asset(ref)[0]

    def listing(self,locate):
        # Initial reading never downloads all images to enable the tool.
        result=[]
        targets=iter(self.targets)
        for i,(ref,_) in enumerate(self.body['images']):
            item=dict(index=i,coord='%d-%d'%self.coords[i],
                      target='' if ref in self.inline else next(targets))
            if locate:
                try:
                    if ref not in self.hashes:
                        self.hashes[ref]=digest(self.figure(i)[1])
                    item['picture']=identity(self.path,self.body,i,self.hashes[ref])
                except (OSError,StoreError):
                    pass
            result.append(item)
        return result

    def render(self,i):
        ref,data=self.figure(i)
        token=identity(self.path,self.body,i,digest(data))
        worker=Rasterizer()
        try:
            frames=list(worker.frames('vector' if ref.startswith(VECTOR) else 'gallery',data))
            guard(len(frames)==1,UNAVAILABLE)
            return token,frames[0]
        finally:
            worker.close()


def dispatch(index,action,a):
    path=a.get('path')
    source,rev=capture._source(index,path)
    guard(a.get('sourceRev')==rev,CHANGED)
    if action=='/picture-remove':
        return remove(index,a)
    try:
        view=Figures(index,path,rev)
        if action=='/picture-list':
            return dict(figures=view.listing(a.get('locate') is True))
        token,jpeg=view.render(a.get('index'))
    except SourceIssue:
        raise StoreError(409,UNAVAILABLE) from None
    if action=='/picture-open':
        return dict(picture=token,image=base64.b64encode(jpeg).decode('ascii'))
    guard(action=='/picture-save' and a.get('picture')==token,CHANGED)
    return create(index,a,token,jpeg)


def create(index,a,token,jpeg):
    origin=a['path']
    with capture.LOCK:
        capture._prune(index)
        source,rev=capture._source(index,origin)
        guard(rev==a['sourceRev'],CHANGED)
        db,index_rev=capture._load_index(index.store)
        doc,rows,key=capture._resolve(index,source,db)
        hits=[r for r in rows if r.get('picture',{}).get('picture')==token]
        guard(len(hits)<=1,'同一处有多条记录，请先核对标注。')
        if hits:
            return dict(duplicate=True,item=capture._items(index,source,rev,doc,hits)[0])
        old_rev=doc['rev'] if doc else ''
        guard(old_rev==a.get('recordRev') and a.get('recordPath')==(doc['path'] if doc else ''),capture.CHANGED)
        idea=a.get('idea','')
        guard(isinstance(idea,str) and len(idea)<=8000 and not re.search(r'[\0\ud800-\udfff]',idea),
              '想法最多 8000 字。')
        idea=idea.replace('\r\n','\n').replace('\r','\n').strip()
        guard(not any(line.startswith(('## ','### ann_','>','我的想法：')) or annotations.META.match(line)
                      for line in idea.splitlines()),'想法含有记录分隔符，请改用普通段落。')
        stamp=datetime.now().astimezone().isoformat(timespec='seconds')
        path=doc['path'] if doc else capture._path(source,stamp)
        original=doc['text'] if doc else capture._template(source,stamp)
        quote,picture=markup(index.store,token,jpeg)
        new,item=capture._append(original,rows,quote,idea,None,source['source_kind']=='html',stamp,picture=picture)
        updated=capture._update(db,source,key,path,len(rows)+1,stamp)
        saved=capture._commit(index,path,old_rev,new,index_rev,updated,origin,rev)
        result=dict(ok=True,item=capture._items(index,source,rev,saved,[item])[0])
        if not idea:
            undo=secrets.token_urlsafe(24)
            index.capture_undo[undo]=dict(expires=time.monotonic()+10,origin=origin,sourceRev=rev,
                recordRev=saved['rev'],path=path,previous=original,entry=db['sources'][key],ident=item['id'])
            result['undo']=undo
        return result


def remove(index,a):
    with capture.LOCK:
        source,rev=capture._source(index,a['path'])
        db,index_rev=capture._load_index(index.store)
        doc,rows,key=capture._resolve(index,source,db)
        guard(doc and doc['rev']==a.get('recordRev') and doc['path']==a.get('recordPath')
              and rev==a['sourceRev'],capture.CHANGED)
        hits=[(r,b) for r,b in zip(rows,annotations.BLOCK.finditer(doc['text']))
              if r.get('picture') and r['picture']['picture']==a.get('picture')]
        guard(len(hits)==1 and hits[0][0]['id']==a.get('id'),capture.CHANGED)
        row,block=hits[0]
        guard(removable(row,block),'这条记录已有想法或格式变化，已保留。')
        sections=list(re.finditer(r'^## 标注记录[ \t]*\r?$',doc['text'],re.M))
        guard(len(sections)==1 and sections[0].end()<block.start() and
              not re.search(r'^## ',doc['text'][sections[0].end():block.start()],re.M))
        new=doc['text'][:block.start()]+doc['text'][block.end():]
        def fields(rows):
            return [{k:v for k,v in r.items() if k!='end'} for r in rows]
        guard(fields(annotations.parse(new))==fields(r for r in rows if r is not row))
        stamp=datetime.now().astimezone().isoformat(timespec='seconds')
        updated=capture._update(db,source,key,doc['path'],len(rows)-1,stamp)
        capture._commit(index,doc['path'],doc['rev'],new,index_rev,updated,a['path'],rev)
        return dict(ok=True)
