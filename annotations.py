"""Read existing Reading Capture records. Append only within one verified block."""
import re, hashlib, json
from datetime import datetime
from storage import StoreError, picture_path
from retrieval import describe

BLOCK = re.compile(r'^### (ann_[^\r\n]*)\r?\n(.*?)(?=^## |^### ann_|\Z)',re.M|re.S)
META = re.compile(r'^-\s+([^:]+):\s*(.*)$')
def guard(ok,message='记录结构不明确，未保存。请复制草稿并核对原记录。'):
    if not ok: raise StoreError(409,message)

def marked_picture(block,quote):
    """Recognize only new, self-consistent Qingyue records, never plugin media by itself."""
    fields=[m.groups() for line in block.splitlines() if (m:=META.match(line))]
    attrs=dict(fields)
    if (len(attrs)!=len(fields) or attrs.get('type')!='image-note' or
            attrs.get('capture_source')!='qingyue' or attrs.get('media_type')!='image'):
        return
    try:
        value=json.loads(attrs['qingyue_picture'])
        if (isinstance(value,dict) and value.keys()=={'version','kind','picture','snapshot'} and
                value['version']==1 and value['kind']=='image' and isinstance(value['picture'],str) and
                re.fullmatch('[0-9a-f]{32}',value['picture'])):
            src=picture_path(value['snapshot'])
            if quote=='![['+src+']]' and json.loads(attrs['media_src'])==src:
                return value
    except (KeyError,ValueError,RecursionError,StoreError):
        pass


def parse(text):
    """Mirror the quote/note transitions in Reading Capture parseAnnotationsFromReadingNote."""
    for m in BLOCK.finditer(text):
        quote=[]; notes=[]; mode=''; marker=0; stamp=''; safe=True
        anchor=None; unlocated=False
        for line in m[2].splitlines():
            field=META.match(line)
            if field:
                if field[1]=='time':stamp=field[2]
                if field[1] in ('html_anchor','qingyue_anchor'):
                    try:
                        candidate=json.loads(field[2])
                        if isinstance(candidate,dict) and candidate.get('kind')=='text':
                            # Old plugin anchors can split an emoji at the 64-code-unit edge.
                            anchor={k:v for k,v in candidate.items()
                                    if k in ('version','kind','exact','prefix','suffix','documentHash',
                                             'start','end','occurrences') and isinstance(v,(str,int))}
                            for k,v in list(anchor.items()):
                                if isinstance(v,str):anchor[k]=v.encode('utf-8','ignore').decode()
                    except (ValueError,RecursionError):pass
                if field[1]=='qingyue_unlocated':unlocated=field[2].strip()=='true'
                if marker:safe=False
                mode=''
            elif line.startswith('>'):
                if marker:safe=False
                quote.append(re.sub(r'^>\s?','',line));mode='quote'
            elif line.startswith('我的想法：'):
                marker+=1;mode='note'
                notes.append(line[5:].strip())
            elif mode=='note':notes.append(line)
            elif line.strip():safe=False
            elif mode=='quote':quote.append('')
        q=re.sub(r'^=+\s*|\s*=+$','','\n'.join(quote).strip())
        n='\n'.join(notes).strip()
        extra={}
        if '- qingyue_picture:' in m[2]:
            image=marked_picture(m[2],q)
            if image and not anchor and not unlocated:
                extra['picture']=image
            else:
                safe=False
        yield dict(id=m[1],quote=q,idea=n,time=stamp,marker=marker,
                   safe=bool(safe and marker<=1 and (q or n) and re.fullmatch(r'ann_[\w-]+',m[1])),
                   anchor=anchor,unlocated=unlocated,end=m.end(),**extra)

def record(index,path):
    docs,paths,*_=index.data
    guard((path in docs and docs[path]['kind']=='md') or path in getattr(index,'capture_pending',{}))
    doc=index.store.read(path)
    text=doc['text']
    _,source,_=describe(path,text)
    header=text.split('\n---',1)[0]
    guard(source and len(re.findall('^source_vault_path:',header,re.M))==1 and len(re.findall('^type:',header,re.M))==1)
    origin=source if source in docs else None
    if origin==path:origin=None
    rows=list(parse(text))
    ids=[row['id'] for row in rows]
    if (len(ids)!=len(set(ids)) or text.count('\x00') or re.search(r'\r(?!\n)',text)
        or len(re.findall('^### ann_',text,re.M))!=len(ids)):
        for r in rows:r['safe']=False
    return doc,origin,rows

def version(index,path):
    if not path:return ''
    try:
        if index.data[0][path]['kind']=='md':return index.store.read(path)['rev']
        stream,_=index.store.open_asset(path)
        with stream:
            digest=hashlib.sha256()
            for chunk in iter(lambda:stream.read(128<<10),b''):
                digest.update(chunk)
            return digest.hexdigest()
    except (KeyError,StoreError,OSError):return ''

def listing(index,path):
    docs,paths,*_=index.data
    pending=getattr(index,'capture_pending',{})
    guard(path in docs or path in pending)
    fields=index.fields
    if pending:
        # Local writes can precede the next asynchronous index refresh.
        fields={**fields,**{p:('',src,[]) for p,src in pending.items() if p not in fields}}
    own=fields.get(path,('', '', []))[1]
    wanted=(own if own in docs else None) if own else path
    group=index.groups.get(wanted)
    results=[];errors=0
    for p,(_,src,_) in list(fields.items()):
        if not src:continue
        related=src if src in docs else None
        if p!=path and (not group or index.groups.get(related)!=group):continue
        try:doc,origin,rows=record(index,p)
        except StoreError:
            errors+=1;continue
        if origin!=related:continue
        rev=version(index,origin)
        for row in rows:
            results.append(dict(row,path=p,rev=doc['rev'],source=origin or '',sourceRev=rev,
                title=docs[origin]['title'] if origin else docs.get(p,{}).get('title',p),
                current=origin==wanted if wanted else p==path))
    return dict(items=results,errors=errors)

def submit(index,a,write):
    path=a.get('path')
    doc,origin,rows=record(index,path)
    guard(doc['rev']==a.get('rev'),'阅读记录已变化，未重复追加。请复制草稿后重新核对。')
    guard(origin and origin==a.get('source') and a.get('sourceRev') and version(index,origin)==a['sourceRev'],
          '来源已变化或不可用。请先核对版本。')
    target=next((r for r in rows if r['id']==a.get('id')),None)
    guard(target and target['safe'])
    value=a.get('value')
    guard(isinstance(value,str) and 0<len(value.strip())<=8000 and '\x00' not in value,'请输入 1 至 8000 字。')
    value=value.strip().replace('\r\n','\n')
    guard(not any(line.startswith(('## ','### ann_','>','我的想法：')) or META.match(line) for line in value.splitlines()),
          '这段内容可能被知见录识别成标题、引文或属性。请改用普通段落。')
    stamp=a.get('stamp') if write else datetime.now().astimezone().isoformat(timespec='seconds')
    guard(isinstance(stamp,str) and re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d',stamp))
    addition=stamp[:16].replace('T',' ')+' 补充\n'+value
    old=doc['text'];pos=len(old[:target['end']].rstrip('\r\n'))
    nl='\r\n' if old[pos:].startswith('\r\n') else '\n'
    insert='\n\n'+('' if target['marker'] else '我的想法：\n')+addition
    new=old[:pos]+insert.replace('\n',nl)+old[pos:]
    after=list(parse(new))
    guard(len(rows)==len(after))
    for before,result in zip(rows,after):
        expected=before['idea']
        if before is target:expected=(expected+'\n\n'+addition).strip()
        guard(result['id']==before['id'] and result['quote']==before['quote'] and result['idea']==expected)
    proof=hashlib.sha256(new.encode()).hexdigest()
    if not write:return dict(stamp=stamp,proof=proof,addition=addition)
    guard(a.get('proof')==proof,'预览已失效，请重新预览。')
    saved=index.store.save(path,new,doc['rev'],exact=True)
    index.wake.set()
    guard(saved['text']==new and index.store.read(path)['text']==new,'写入后内容发生变化，请先核对记录，勿重复追加。')
    return dict(ok=True)
