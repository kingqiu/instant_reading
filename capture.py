"""Create version-specific Reading Capture annotations. No writes to the source."""
import json
import os
import re
import secrets
import threading
import time
import unicodedata
from datetime import datetime
from pathlib import PurePosixPath

import annotations
from annotations import guard
from retrieval import fold
from storage import StoreError, allowed, picture_path

ROOT = 'Learning/reading-notes'
RECORD = re.compile(re.escape(ROOT) + r'/[0-9]{4}/(?:0[1-9]|1[0-2])/[^/]+\.md')
ROOTS = ('Learning/web/seaart_articles','Learning/web/wechat_articles',
         'Learning/web/x_articles','Learning/web/articles','Learning/research',
         'Learning/papers','Raw')
LOCK = threading.Lock()
CHANGED = '来源或阅读记录已变化。请保留草稿并重新核对。'
UNCLEAR = '来源映射不唯一或与记录不一致，未保存。请保留草稿并核对知见录。'
BROKEN = '知见录索引无法核实，未改写。请先核对索引。'


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _hash(text):
    """reading-core.js calls this sha1, but computes FNV-1a over JS code units."""
    value = 2166136261
    raw = text.encode('utf-16le')
    for i in range(0, len(raw), 2):
        value = ((value ^ (raw[i] | raw[i+1] << 8)) * 16777619) & 0xffffffff
    return f'{value:08x}'


def _header(text):
    match = re.match(r'\A---[ \t]*\r?\n(.*?)\n---[ \t]*(?:\r?\n|$)', text, re.S)
    return match[1] if match else ''


def _field(header, key):
    values = re.findall('^' + key + r':[ \t]*([^\n]*)', header, re.M)
    guard(len(values) <= 1)
    value = values[0].strip() if values else ''
    if value.startswith('"'):
        try:
            result = json.loads(value)
            return result if isinstance(result,str) else ''
        except ValueError:
            return ''
    return value.strip("'")


def _source(index, path):
    guard(isinstance(path,str) and allowed(path) and
          not fold(path).startswith(fold(ROOT + '/')), '请在来源文章中添加标注。')
    doc = index.data[0].get(path)
    guard(doc and doc['kind'] in ('md','html'), '请选择 Markdown 或 HTML 文章。')
    title = ''
    if doc['kind'] == 'md':
        raw = index.store.read(path)
        header = _header(raw['text'])
        guard(_field(header,'type') != 'reading-note' and not _field(header,'source_vault_path'),
              '不能在阅读记录中再次标注，请打开原文。')
        title = _field(header,'title')
        rev = raw['rev']
    else:
        rev = annotations.version(index,path)
    guard(rev, CHANGED)
    info = PurePosixPath(path)
    title = ' '.join((title or info.stem).splitlines()).strip() or info.stem
    guard(not re.search(r'[\r\n\x00]',path) and len(title)<=4096)
    root = next((r for r in ROOTS if path.startswith(r+'/')), '/'.join(info.parts[:2]))
    mtime = datetime.fromtimestamp(doc['time']/1000).astimezone().isoformat(timespec='milliseconds')
    source = dict(source_id=_hash(path),source_vault_path=path,
                  source_abs_path=str(index.store.root/path),source_title=title,
                  source_file_name=info.name,source_root=root,
                  source_kind='markdown' if doc['kind']=='md' else 'html',
                  source_mtime=mtime,source_size=doc['size'],source_content_hash='',source_aliases=[])
    return source,rev


def _path(source,stamp):
    title = unicodedata.normalize('NFKD',source['source_title'])
    title = re.sub(r'[\u0300-\u036f]','',title)
    slug = re.sub(r'[\W_]+','-',title).strip('-')[:72].rstrip('-') or 'untitled'
    root = re.sub(r'[^\w-]+','_',source['source_root'].split('/')[-1]).strip('_')[:32] or 'source'
    prefix = stamp[:10].replace('-','')+'_'+root+'_'
    suffix = '_'+source['source_id']+'.md'
    while len((prefix+slug+suffix).encode())>255:
        slug=slug[:-1]
    return f'{ROOT}/{stamp[:4]}/{stamp[5:7]}/{prefix}{slug}{suffix}'


def _template(source,stamp):
    meta = dict(type='reading-note',schema_version=1,**source,status='reading',
                codex_status='pending_summary',publish_intent=[],created=stamp,updated=stamp)
    header = '\n'.join(k+': '+(_json(v) if v!='' else '') for k,v in meta.items())
    return (f"---\n{header}\n---\n\n# 阅读记录：{source['source_title']}\n\n## 源文档\n\n"
            f"- 来源：[[{source['source_vault_path']}]]\n- 类型：{source['source_kind']}\n- 首次记录：{stamp}\n\n"
            "## 一句话判断\n\n\n## 标注记录\n\n\n## 创作灵感\n\n\n## 事实待核查\n\n\n## AI 汇总\n\n"
            "> 等待你或自动化工具写入。\n\n## 内容转化记录\n\n- 微信公众号：\n- 小红书：\n- 视频号：\n")


def _load_index(store):
    data = store.capture_read_index()
    if not data['rev']:
        return {'schema_version':1,'sources':{},'aliases':{}},''
    def unique(pairs):
        result = dict(pairs)
        guard(len(result)==len(pairs),BROKEN)
        return result
    try:
        obj = json.loads(data['text'],object_pairs_hook=unique,parse_constant=lambda _:guard(False,BROKEN))
    except (ValueError,RecursionError):
        raise StoreError(409,BROKEN) from None
    guard(isinstance(obj,dict) and obj.get('schema_version',1)==1
          and isinstance(obj.get('sources'),dict) and isinstance(obj.get('aliases',{}),dict),BROKEN)
    obj.setdefault('aliases',{})
    return obj,data['rev']


def _on_disk(store):
    """Recheck monthly folders independently of the asynchronous search scan."""
    try:
        with store._parent(ROOT+'/.reading-index.json') as (root,_):
            for year in os.listdir(root):
                if not re.fullmatch(r'[0-9]{4}',year):continue
                with store._parent(f'{ROOT}/{year}/_') as (yd,_):
                    for month in os.listdir(yd):
                        if not re.fullmatch(r'0[1-9]|1[0-2]',month):continue
                        folder = f'{ROOT}/{year}/{month}'
                        with store._parent(folder+'/_') as (md,_):
                            for name in os.listdir(md):
                                if name.endswith('.md') and not name.startswith('.'):
                                    stat = os.stat(name,dir_fd=md,follow_symlinks=False)
                                    yield folder+'/'+name,(stat.st_size,stat.st_mtime_ns,stat.st_ino)
    except StoreError as exc:
        if exc.status!=404:raise
        if (store.root/ROOT).exists():raise StoreError(409,CHANGED) from None


def _resolve(index,source,db):
    """Use only exact article versions. An index row alone cannot prove ownership."""
    path = source['source_vault_path']
    lookup = fold(path)
    sources = db['sources']
    guard(all(isinstance(row,dict) for row in sources.values()),BROKEN)
    keys = [k for k in sources if fold(k)==lookup]
    guard(len(keys)<=1,UNCLEAR)
    # The plugin keys by exact path. Case folding can collapse different articles.
    guard(not keys or keys==[path],UNCLEAR)
    key = path
    entry = sources.get(key,{})
    mapped = entry.get('reading_note_path')
    if keys:
        guard(isinstance(mapped,str) and RECORD.fullmatch(mapped)
              and entry.get('source_vault_path',key)==key,UNCLEAR)
    candidates = {p for p,(_,src,_) in list(index.fields.items()) if isinstance(src,str) and src and fold(src)==lookup}
    # A fresh on-disk check catches newly created records, even across month boundaries.
    docs=index.data[0]
    for p,sig in _on_disk(index.store):
        if p in candidates:continue
        # Only examine unindexed or changed records. The chosen record is
        # always read again below, including when metadata did not change.
        if p in index.fields and docs.get(p,{}).get('sig')==sig:continue
        raw = index.store.read(p)
        src = _field(_header(raw['text']),'source_vault_path')
        if src and fold(src)==lookup:
            candidates.add(p)
    if mapped:candidates.add(mapped)
    guard(len(candidates)<=1,UNCLEAR)
    if not candidates:return None,[],key
    record = next(iter(candidates))
    guard(RECORD.fullmatch(record) and allowed(record),UNCLEAR)
    guard(not any(k!=key and fold(str(v.get('reading_note_path','')))==fold(record)
                  for k,v in sources.items()),UNCLEAR)
    try:
        doc = index.store.read(record)
    except StoreError as exc:
        if exc.status==404:raise StoreError(409,UNCLEAR) from None
        raise
    header = _header(doc['text'])
    guard(_field(header,'type')=='reading-note' and _field(header,'source_vault_path')==path,UNCLEAR)
    guard(_field(header,'source_kind') in ('',source['source_kind']),UNCLEAR)
    sid = _field(header,'source_id')
    if sid and entry.get('source_id'):guard(sid==entry['source_id'],UNCLEAR)
    source['source_id'] = sid or entry.get('source_id') or source['source_id']
    guard(isinstance(source['source_id'],str) and re.fullmatch(r'[\w-]+',source['source_id']),UNCLEAR)
    rows = list(annotations.parse(doc['text']))
    guard(len({r['id'] for r in rows})==len(rows)==len(re.findall('^### ann_',doc['text'],re.M))
          and not re.search(r'\r(?!\n)',doc['text']))
    return doc,rows,key


def _items(index,source,rev,doc,rows):
    path = source['source_vault_path']
    return [dict(row,path=doc['path'],rev=doc['rev'],source=path,sourceRev=rev,
                 current=True,title=index.data[0][path]['title']) for row in rows]


def context(index,path):
    with LOCK:
        source,rev = _source(index,path)
        db,_ = _load_index(index.store)
        doc,rows,_ = _resolve(index,source,db)
        return dict(sourceRev=rev,recordRev=doc['rev'] if doc else '',
                    recordPath=doc['path'] if doc else '',items=_items(index,source,rev,doc,rows))


def _compact(s):
    return ''.join(s.split())


def _selection(a,html):
    quote = a.get('quote')
    idea = a.get('idea','')
    guard(isinstance(quote,str) and 0<len(quote.strip())<=64000 and isinstance(idea,str) and len(idea)<=8000,
          '请选择不超过 64000 字的原文，备注最多 8000 字。')
    quote,idea = (s.replace('\r\n','\n').replace('\r','\n').strip() for s in (quote,idea))
    guard(not re.search(r'[\x00\ud800-\udfff]',quote+idea))
    guard(not any(line.startswith(('## ','### ann_','>','我的想法：')) or annotations.META.match(line)
                  for line in idea.splitlines()), '备注可能被识别成标题、引文或属性，请改用普通段落。')
    guard(not quote.startswith('=') and not quote.endswith('='),
          '知见录会删掉引文首尾的等号，请调整选区。')
    if html and a.get('unlocated') is True:
        return quote,idea,None
    anchor = a.get('anchor')
    message = '选区已失效，请重新选择原文。'
    guard(isinstance(anchor,dict) and anchor.get('kind')=='text' and anchor.get('version')==1,message)
    for field in ('start','end','occurrences'):
        guard(type(anchor.get(field)) is int and 0<=anchor[field]<2**31,message)
    for field in ('exact','prefix','suffix','documentHash'):
        value = anchor.get(field)
        guard(isinstance(value,str) and len(value)<=(128000 if field=='exact' else 128)
              and not re.search(r'[\x00\ud800-\udfff]',value),message)
    exact = anchor['exact']
    guard(re.fullmatch('[0-9a-f]{64}',anchor['documentHash']) and anchor['occurrences']>=1
          and _compact(exact)==_compact(quote) and anchor['end']-anchor['start']==len(exact.encode('utf-16le'))//2,
          message)
    return quote,idea,{k:anchor[k] for k in ('version','kind','occurrences','exact','prefix','suffix','start','end','documentHash')}


def _duplicate(items,quote,anchor,force):
    ambiguous = None
    for item in items:
        if _compact(item['quote'])!=_compact(quote):continue
        old = item['anchor']
        if anchor and old and old.get('documentHash')==anchor['documentHash']:
            if old.get('start')==anchor['start'] and old.get('end')==anchor['end']:
                return dict(duplicate=True,item=item)
            continue
        if anchor and not item['unlocated'] and anchor['occurrences']==1 and (not old or old.get('occurrences')==1):
            return dict(duplicate=True,item=item)
        if not force:ambiguous=dict(ambiguous=True,item=item)
    return ambiguous


def _append(original,rows,quote,idea,anchor,html,stamp,*,mobile_id=None,picture=None):
    """Insert before the next section. Keep the surrounding text and line endings."""
    headings = list(re.finditer(r'^## 标注记录[ \t]*\r?$',original,re.M))
    guard(len(headings)==1)
    end = re.compile(r'^## ',re.M).search(original,headings[0].end())
    pos = end.start() if end else len(original)
    style = 'highlight-with-note' if idea else 'highlight'
    if picture:
        style='image-note'
    digest = _hash(f'{stamp}:{quote}:{idea}:{style}:')
    ident = 'ann_'+stamp[:10].replace('-','')+'_'+stamp[11:19].replace(':','')+'_'+digest[:4]
    if mobile_id is not None:
        guard(re.fullmatch(r'[0-9a-f]{32}',mobile_id))
        ident='ann_qym_'+mobile_id
        guard(not any(row['id']==ident for row in rows))
    while any(row['id']==ident for row in rows):
        ident = ident.rsplit('_',1)[0]+'_'+secrets.token_hex(4)
    lines = ['### '+ident,'','- time: '+stamp,'- capture_source: qingyue',
             '- type: '+style,'- quote_hash: q_'+_hash(quote),'- location_hint: ',
             '- confidence: '+('high' if anchor or picture else 'low')]
    if picture:
        src=picture_path(picture['snapshot'])
        guard(not anchor and quote=='![['+src+']]')
        lines.extend(['- media_type: image','- media_src: '+_json(src),
                      '- media_alt: "正文配图"','- media_index: ', '- media_hash: m_'+_hash(src),
                      '- qingyue_picture: '+_json(picture)])
        if html:
            lines.append('- html_anchor: '+_json(dict(kind='image',version=1,hash=picture['snapshot'],
                         context='',source='embedded-image',snapshot=src)))
    elif anchor:
        lines.append(('- html_anchor: ' if html else '- qingyue_anchor: ')+_json(anchor))
    else:
        lines.append('- qingyue_unlocated: true')
    lines.append('')
    lines.extend('> '+line for line in quote.split('\n'))
    if idea:lines.extend(['','我的想法：',idea])
    nl = '\r\n' if headings[0][0].endswith('\r') else '\n'
    before = original[:pos]
    pad = '' if before.endswith(nl*2) else nl if before.endswith(nl) else nl*2
    block = pad+'\n'.join(lines).replace('\n',nl)+nl*2
    text = before+block+original[pos:]
    header = _header(original)
    _field(header,'updated')
    updated = re.sub(r'^updated:[^\r\n]*','updated: '+_json(stamp),header,count=1,flags=re.M)
    if updated!=header:
        text = text.replace(header,updated,1)
    result = list(annotations.parse(text))
    keep = lambda row: {k:v for k,v in row.items() if k!='end'}
    guard([keep(row) for row in result if row['id']!=ident]==[keep(row) for row in rows])
    created = [row for row in result if row['id']==ident]
    guard(len(created)==1 and created[0]['quote']==quote and created[0]['idea']==idea
          and created[0]['anchor']==anchor and created[0].get('picture')==picture and created[0]['safe'],
          '无法完整保留引文或备注，请调整选区或改用普通段落。')
    return text,created[0]


def _update(db,source,key,path,count,stamp):
    sid = source['source_id']
    guard(db['aliases'].get(sid,key)==key,UNCLEAR)
    guard(not any(k!=key and v.get('source_id')==sid for k,v in db['sources'].items()),UNCLEAR)
    guard(not any(k!=key and fold(str(v.get('reading_note_path','')))==fold(path)
                  for k,v in db['sources'].items()),UNCLEAR)
    row = db['sources'].get(key)
    if row is None:
        row = {k:source[k] for k in ('source_title','source_kind','source_root')}
        row.update(created=stamp,status='reading',codex_status='pending_summary')
    row.update(source_id=sid,source_vault_path=key,reading_note_path=path,
               annotation_count=count,updated=stamp,last_capture_source='qingyue')
    db['sources'][key] = row
    db['aliases'][sid] = key
    db['updated'] = stamp
    return json.dumps(db,ensure_ascii=False,indent=2)+'\n'


def _commit(index,path,rev,text,index_rev,index_text,origin,source_rev):
    guard(annotations.version(index,origin)==source_rev,CHANGED)
    saved = index.store.capture_commit(path,rev,text,index_rev,index_text)
    guard(index.store.read(path)['rev']==saved['rev'] and saved['text']==text
          and index.store.capture_read_index()['rev']==saved['indexRev'],
          '保存后文件又有变化，请核对记录，勿重复提交。')
    recent = {p:s for p,s in getattr(index,'capture_pending',{}).items() if p not in index.fields}
    recent[path]=origin
    index.capture_pending = recent
    index.wake.set()
    return saved


def _prune(index):
    now = time.monotonic()
    undo = {k:v for k,v in getattr(index,'capture_undo',{}).items() if now<v['expires']}
    requests = {k:v for k,v in getattr(index,'capture_requests',{}).items() if now<v}
    index.capture_undo,index.capture_requests = undo,requests


def save(index,a):
    with LOCK:
        _prune(index)
        request = a.get('requestId')
        guard(isinstance(request,str) and 0<len(request)<=128 and request not in index.capture_requests,
              '该请求已提交或无效，请核对现有记录。')
        origin = a.get('path')
        source,rev = _source(index,origin)
        guard(rev==a.get('sourceRev'),CHANGED)
        html = source['source_kind']=='html'
        quote,idea,anchor = _selection(a,html)
        db,index_rev = _load_index(index.store)
        doc,rows,key = _resolve(index,source,db)
        record_rev = doc['rev'] if doc else ''
        guard(a.get('recordRev')==record_rev,CHANGED)
        if 'recordPath' in a:guard(a['recordPath']==(doc['path'] if doc else ''),CHANGED)
        duplicate = _duplicate(_items(index,source,rev,doc,rows),quote,anchor,a.get('force') is True)
        if duplicate:return duplicate
        stamp = datetime.now().astimezone().isoformat(timespec='seconds')
        path = doc['path'] if doc else _path(source,stamp)
        original = doc['text'] if doc else _template(source,stamp)
        new,item = _append(original,rows,quote,idea,anchor,html,stamp)
        updated = _update(db,source,key,path,len(rows)+1,stamp)
        saved = _commit(index,path,record_rev,new,index_rev,updated,origin,rev)
        token = secrets.token_urlsafe(24)
        index.capture_requests[request] = time.monotonic()+300
        index.capture_undo[token] = dict(expires=time.monotonic()+10,origin=origin,sourceRev=rev,
                                       recordRev=saved['rev'],path=path,previous=original,
                                       entry=db['sources'][key],ident=item['id'])
        return dict(ok=True,id=item['id'],path=path,undo=token,
                    item=_items(index,source,rev,saved,[item])[0])


def undo(index,a):
    with LOCK:
        _prune(index)
        token = a.get('undo')
        guard(isinstance(token,str) and token in index.capture_undo,'撤销时间已过或已撤销。')
        state = index.capture_undo[token]
        origin = state['origin']
        source,rev = _source(index,origin)
        guard(rev==state['sourceRev'],CHANGED)
        db,index_rev = _load_index(index.store)
        doc,rows,key = _resolve(index,source,db)
        guard(doc and doc['path']==state['path'] and doc['rev']==state['recordRev']
              and db['sources'].get(key)==state['entry'] and any(r['id']==state['ident'] for r in rows), CHANGED)
        stamp = datetime.now().astimezone().isoformat(timespec='seconds')
        updated = _update(db,source,key,doc['path'],len(rows)-1,stamp)
        _commit(index,doc['path'],doc['rev'],state['previous'],index_rev,updated,origin,rev)
        del index.capture_undo[token]
        return dict(ok=True)
