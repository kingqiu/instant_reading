"""Derived, in-memory search fields. Never write to the vault."""
import re, posixpath as pp, json
from pathlib import PurePosixPath
from unicodedata import normalize

def fold(s):
    return normalize('NFC',s).casefold()

def describe(path,text):
    header=re.match(r'^---[ \t]*\r?\n(.*?)\n---[ \t]*\r?\n',text[:24000],re.S)
    meta=header[1] if header else ''
    def field(name):
        m=re.search('^'+name+r':[ \t]*([^\n]+)',meta,re.M)
        if not m:return ''
        value=m[1].strip()
        if value.startswith('"'):
            try:return json.loads(value)
            except ValueError:return ''
        return value.strip("'")
    start=text[header.end() if header else 0:][:6000]
    h=re.search(r'^#\s+(.{2,160})$',start,re.M)
    title=field('title') or (h[1].strip() if h else '')
    if title in ('摘要','正文','示例','总结','目录','引言') or len(title)>180:title=''
    record=field('type')=='reading-note'
    source=field('source_vault_path') if record else ''
    blocks=[]
    if record:
        for b in re.finditer(r'^### (ann_\S+)[^\n]*\n(.*?)(?=^## |^### ann_|\Z)',text,re.M|re.S):
            raw=b[2]
            quote=' '.join(re.findall(r'^> ?(.*)$',raw,re.M))
            marker=re.search(r'^我的想法：',raw,re.M)
            idea=raw[marker.end():].strip() if marker else ''
            blocks.append((b[1],quote,idea))
    return title,source,blocks

def group(path):
    f=PurePosixPath(path)
    folder=str(f.parent)
    stem=fold(f.stem)
    if f.suffix.lower() not in ('.md','.html','.htm','.pdf'):return ('file',path)
    if path.startswith('Learning/web/') and len(f.parts)>=5 and not re.fullmatch(r'digest|\d[\d_-]*|articles|assets|reports|attachments',fold(f.parent.name)) and re.fullmatch(r'article(?:[._-](?:zh|cn|en|edited|full|only|enriched))*|translation|enriched|index|transcript',stem):
        return ('article',folder)
    return ('stem',folder,stem)

# Directory scope is part of every key in find(). Keep the classification
# equivalent to pictureTopic in the browser for sessions started before upgrade.
_DATE=r'20[0-9]{2}[-_.]?[01][0-9][-_.]?[0-3][0-9]'
_ASSETS=re.compile(r'images?|imgs?|assets|infographics|inline-illustrations|illustrations|diagrams|图片|charts|screenshots-raw|cover-options|images-yellow|images[_-]v[0-9]+|inline-illustrations[-_].+|xhs-final|[^/]*界面截图',re.I)
# Localized article assets keep their full directory as the album boundary.
_LOCALIZED_ASSETS=re.compile(r'(?:images?|imgs?|assets)[._-][a-z]{2}(?:[-_][a-z]{4})?(?:[-_](?:[a-z]{2}|[0-9]{3}))?',re.I)
def image_topic(path):
    directory,name=pp.split(path)
    parts=directory.split('/')
    stem=pp.splitext(name)[0]
    if len(parts)>=3 and parts[:2]==['Work','KnowledgeCards']:
        return ('work',)
    if re.search(r'(?:^|[_ .-])'+_DATE+r'$',stem):
        return None
    dated=re.match('^'+_DATE+r'[_ .-]+(.+?)[_ .-]+[0-9]{1,4}(?:[_ .-]|$)',stem)
    if dated and re.search(r'[^0-9_ .-]',dated[1]):
        return ('series',dated[1])
    if any(re.fullmatch(r'cards(?:[-_].*)?|monograph-v[0-9]+',part,re.I) for part in parts):
        return ('cards',)
    if len(parts)>1 and (_ASSETS.fullmatch(parts[-1]) or _LOCALIZED_ASSETS.fullmatch(parts[-1])):
        return ('assets',)
    if re.match('^'+_DATE+r'[_ .-]',parts[-1]) and parts[0] in ('Learning','Work','Life'):
        return ('collection',)
    if directory and (re.fullmatch(r'[0-9]{1,4}|cover',stem,re.I) or re.match(r'(?:article_images|xhs)[_-].+',parts[-1],re.I)):
        return ('pages',)
    if re.match('^'+_DATE+r'[_ .-]',stem):
        return None
    if re.match(r'^[0-9]{1,4}[_ .-]',stem):
        return ('pages',) if directory and re.match('^'+_DATE+r'[_ .-]',parts[-1]) else None
    match=re.fullmatch(r'(.+?)[_ .-]+[0-9]{1,4}(?:[_ .-]+.*)?',stem)
    if not match:
        match=re.fullmatch(r'(.*[^0-9_ .-])[0-9]{1,4}',stem)
    if match and re.search(r'[^0-9_ .-]',match[1]):
        return ('series',match[1].strip())
    return None

def find(index,a,hidden=frozenset()):
    docs,paths,*_=index.data
    full=index.full
    query=fold(str(a.get('q',''))[:200]).strip()
    words=[w for part in re.findall(r'"[^"]+"|[^\s"]+',query) if (w:=part.strip('"').strip())][:10]
    terms=[w.encode() for w in words]
    phrase=' '.join(words)
    requested=[term for term in ('来源索引','来源清单','每日智能报告','睡眠趋势') if term in phrase]
    scope=a.get('channel','all')
    saved=a.get('saved')
    personal=isinstance(saved,list)
    seq=(docs[p] for p in saved if isinstance(p,str) and p in docs) if personal else docs.values()
    files=a.get('files') or personal
    browse=not words and not personal
    hidden_keys=set()
    hits=[];members={}
    reveal=a.get("reveal");target=None
    for d in seq:
        p=d['path']
        # Exclude before building even the non-matching versions and album covers.
        if browse and p in hidden:continue
        if a.get('area') and a['area']!=d['zone']:continue
        title,src,blocks=index.fields.get(p,('', '',[]))
        origin=paths.get(fold(src)) if src else None
        key=p if files else index.groups.get(origin or p,p)
        if a.get('albums') and not files and d['kind']=='image':
            topic=image_topic(p)
            key=('album',pp.dirname(p),topic) if topic else ('image',p)
        if p==reveal:target=key
        if not files:members.setdefault(key,[]).append(d)
        if a.get('kind') and d['kind']!=a['kind']:continue
        name=fold(title or d['title'])
        label='';excerpt='';anchor='';quote=''
        score=0
        if scope=='body' and (src or blocks):continue
        if scope in ('note','idea') or (scope=='all' and words and blocks and not a.get('names')):
            for aid,q,n in blocks:
                value=n if scope=='idea' else q+' '+n
                if value.strip() and all(w in fold(value) for w in words):
                    anchor=aid;quote=q[:300]
                    mine=n and all(w in fold(n) for w in words)
                    label='我的想法' if mine else '标注'
                    excerpt=n if mine else value
                    offset=max(0,fold(excerpt).find(words[0])-22) if words else 0
                    excerpt=excerpt[offset:offset+155]
                    score=65 if mine else 55
                    break
            if not anchor and scope!='all':continue
        if not anchor and words:
            if scope=='all' and all(w in name for w in words):
                score=100 if phrase==name else 85
                label='标题'
            elif scope=='all' and all(w in d['key'] for w in words):
                label='路径';score=110 if phrase==fold(pp.basename(p)) else 10
            else:
                if a.get('names') and scope=='all':continue
                body=full.get(p,b'')
                pos=-1
                for w,t in zip(words,terms):
                    j=body.find(t)
                    if j<0 and (scope!='all' or w not in d['key']):break
                    if pos<0:pos=j
                else:
                    if pos>=0:
                        excerpt=' '.join(body[max(0,pos-60):pos+165].decode(errors='ignore').split())
                        label='正文';score=45 if all(w in excerpt for w in words) else 25
                if not label:continue
        if scope=='body' and p not in full:continue
        tier=0
        if words and p in hidden:
            # Keep normal relevance within each tier. Asking for a specific file
            # or its role outranks ordinary hits; a shared topic alone does not.
            names=(name,fold(pp.basename(p)),fold(p))
            direct=query in names or phrase in names or any(term in name for term in requested)
            tier=1 if direct else -1
            hidden_keys.add(key)
        hits.append(((tier,score),key,d,dict(reason=label,snippet=excerpt,anchor=anchor,origin=origin or '',quote=quote)))
    # Count distinct matching rows before pagination. A mixed group must open
    # its hidden hit when narrowed, even if the usual representative is visible.
    if hidden_keys and a.get('onlyHidden'):
        hits=[hit for hit in hits if hit[2]['path'] in hidden]
    if words:hits.sort(key=lambda x:x[0],reverse=True)
    if a.get('order')=='old':hits.sort(key=lambda x:x[2]['time'])
    if a.get('order')=='name':hits.sort(key=lambda x:x[2]['title'].casefold())
    if not files and not words and scope=='all':
        # A newly saved reading note must not replace or re-sort its article.
        # Keep it as a selectable version when the source passes the same filters.
        eligible={d['path'] for _,_,d,_ in hits}
        hits.sort(key=lambda h:h[3]['origin'] in eligible)
    grouped={}
    for _,key,d,extra in hits:grouped.setdefault(key,[]).append((d,extra))
    limit=max(1,int(a.get('limit',30)))
    if target in grouped:
        # New files may have pushed a previously visible selection across a page.
        rank=list(grouped).index(target)
        if rank>=limit:limit=(rank//30+1)*30
    def public(d,**extra):
        item=dict(index.public(d),**extra)
        if d['path'] in hidden:item['hidden']=True
        return item
    out=[]
    for k,rows in list(grouped.items())[:limit]:
        if k[0]=='album' and len(members[k])>1:
            head=public(rows[0][0],**rows[0][1])
            head['album']=[public(d) for d in members[k]]
            out.append(head)
            continue
        versions=[public(d,**extra) for d,extra in rows]
        # A query may also match the newly quoted text in a reading note.
        # When restoring its source, keep that matching article on the row.
        if reveal and versions[0]['origin']==reveal:
            versions.sort(key=lambda v:v['path']!=reveal)
        head=versions[0]
        seen={v['path'] for v in versions}
        head['versions']=versions[1:]+[public(d,other=True) for d in members.get(k,[]) if d['path'] not in seen]
        out.append(head)
    return dict(items=out,total=len(grouped),state=index.status(),albums='structure1',hiddenCount=len(hidden_keys))
