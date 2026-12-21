"""Read-through, in-memory index. Never store a copy of the corpus on disk."""
import re, time, stat, posixpath, threading, unicodedata
from pathlib import Path, PurePosixPath
from urllib.parse import unquote
from collections import Counter, defaultdict
from datetime import datetime
from storage import StoreError, allow_download, cloud_blocked
import htmlpreview, retrieval, hashlib

KINDS={'md':'md','pdf':'pdf','html':'html','htm':'html',**{s:'image' for s in 'jpg jpeg webp png gif avif bmp svg tiff tif heic heif'.split()}}
def norm(s):
    return unicodedata.normalize('NFC',s).casefold()
def label(path):
    p=PurePosixPath(path)
    name=p.stem
    if path.startswith('Learning/reading-notes/topic-miner/reports/'):
        return '选题日报 · '+name
    if path.startswith('Learning/reading-notes/'):
        name=re.sub(r'_[0-9a-f]{8}$','',re.sub(r'^\d{8}_(x_articles|wechat_articles|articles|research|papers|Youtube|podcasts)_','',name))
    if p.parent.name and re.fullmatch(r'(?:article(?:[._-].*)?|translation|index|summary|README|reading-guide|transcript|enriched|解读)',p.stem,re.I):
        name=p.parent.name
    return re.sub(r'^(?:\d{8,14}|\d{4}-\d\d-\d\d)[-_ ]+','',name).replace('_',' ').strip() or p.stem

def zone(p):
    for name,prefixes in (
        ('阅读笔记',('Learning/reading-notes/',)),
        ('网页收藏',('Learning/web/',)),
        ('研究与课程',('Learning/research/','Learning/papers/','Learning/AgentEngineering/','Learning/ai/','Learning/tutorials/','Learning/认知边界/')),
        ('播客与视频',('Learning/podcasts/','Learning/Youtube/')),
        ('工作与创作',('Work/',)),
        ('生活与随记',('Life/','Speech Notes/','Reference/inbox/'))):
        if p.startswith(prefixes):return name
    return '其他资料'

def extract(raw):
    # Avoid filling search results with base64 image payloads.
    return norm(re.sub(r'data:image/\S{1,32};base64,[A-Za-z0-9+/=]{256,}','',raw))

# Cloud-only article names are often just a slug. Fetch titles for small,
# recent Chinese reading copies only. Other documents keep lazy loading.
_ARCHIVE_COPY = re.compile(
    r'Learning/(?:Youtube|web/articles)/[^/]+/article\.zh-CN(?:\.edited)?\.md', re.I)
_TITLE_LIMIT = 512 * 1024
_TITLE_BATCH = 4


class Index:
    def __init__(self,store):
        self.store=store
        self.data=({}, {}, {}, {}, Counter(), Counter())
        self.full={}
        self.fields={}
        self.groups={}
        self.failed_signatures={}
        self.deferred_titles=set()
        self.busy=True
        self.generation=0
        self.last=0
        self.indexed=0
        self.failures=0
        self.last_touch=time.monotonic()
        self.wake=threading.Event()
        self.ready=threading.Event()
        self.thread=threading.Thread(target=self.worker,daemon=True)
        self.thread.start()

    def touch(self):
        self.last_touch=time.monotonic()
        if not self.busy and time.time()-self.last>=16:self.wake.set()

    def worker(self):
        while True:
            self.busy=True
            try:self.scan()
            except Exception:self.failures+=1
            finally:
                self.last=time.time()
                self.busy=False
                self.ready.set()
            self.wake.wait()
            self.wake.clear()

    def scan(self):
        old=self.data[0]; new={}; paths={}; base=defaultdict(list); siblings=defaultdict(list)
        todo=[]; full={}; bad=0;failed={}
        stack=['']
        while stack:
            folder=stack.pop()
            try:
                entries,errors=self.store.entries(folder)
            except (OSError,StoreError):
                bad+=1
                continue
            bad+=errors
            for path,st in entries:
                if stat.S_ISDIR(st.st_mode):
                    stack.append(path)
                    continue
                if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1:continue
                name=posixpath.basename(path)
                kind=KINDS.get(name.rsplit('.',1)[-1].lower()) if '.' in name else None
                if not kind:continue
                sig=(st.st_size,st.st_mtime_ns,st.st_ino)
                doc=old.get(path)
                if not doc or doc['sig']!=sig:
                    title=label(path)
                    doc=dict(path=path,title=title,kind=kind,zone=zone(path),size=st.st_size,
                             time=st.st_mtime_ns//1000000,sig=sig,key=norm(title+' '+path))
                elif path in self.full:full[path]=self.full[path]
                if kind in ('md','html') and path not in full:
                    if self.failed_signatures.get(path)==sig:
                        failed[path]=sig
                        bad+=1
                    else:todo.append(doc)
                new[path]=doc;paths[norm(path)]=path;base[norm(name)].append(path);siblings[folder].append(path)
        if old and not new and bad:raise RuntimeError('库临时不可用')
        changed=(len(old)!=len(new) or any(old.get(k) is not v for k,v in new.items()))
        if changed or not self.generation:
            self.groups={p:retrieval.group(p) for p in new}
            self.fields={p:v for p,v in self.fields.items() if p in full}
            self.data=(dict(sorted(new.items(),key=lambda d:(-d[1]['time'],d[0]))),paths,base,siblings,
                       Counter(d['kind']for d in new.values()),Counter(d['zone'] for d in new.values()))
            self.generation+=1
        self.full=full
        self.ready.set()
        midnight=datetime.now().replace(hour=0,minute=0,second=0,microsecond=0).timestamp()*1000
        remaining=_TITLE_BATCH
        # Skip unsuccessful title downloads for one pass so other new arrivals
        # can still use the bounded batch while a provider is offline.
        previous,self.deferred_titles=self.deferred_titles,set()
        for d in sorted(todo,key=lambda d:-d['time']):
            p=d['path']
            try:
                if d['kind']=='md':
                    try:
                        txt=self.store.read(p)['text']
                    except (StoreError, OSError) as exc:
                        if not (remaining and p not in previous and cloud_blocked(exc)
                                and midnight<=d['time']<=time.time()*1000
                                and 0<d['size']<=_TITLE_LIMIT and _ARCHIVE_COPY.fullmatch(p)):
                            raise
                        remaining-=1
                        self.deferred_titles.add(p)
                        with allow_download():
                            txt=self.store.read(p,limit=_TITLE_LIMIT)['text']
                        self.deferred_titles.discard(p)
                    self.fields[p]=retrieval.describe(p,txt)
                    if self.fields[p][1]:
                        # Anchor metadata includes unselected context, not a reader's quote.
                        txt=re.sub(r'^- (?:qingyue_anchor|html_anchor|qingyue_unlocated):.*$', '',txt,flags=re.M)
                    title=self.fields[p][0]
                    if title:
                        d['title']=title
                        d['key']=norm(title+' '+p)
                else:txt=htmlpreview.plain_text(self.store.asset(p)[0])
                full[p]=extract(txt).encode('utf8')
            except StoreError as e:
                if e.status in (413,415):failed[p]=d['sig']
                bad+=1
            except (UnicodeError,OSError,ValueError,RecursionError):bad+=1
        self.failed_signatures=failed
        self.indexed=len(full)
        self.failures=bad
        if todo:self.generation+=1

    def status(self):
        docs,_,_,_,counts,zones=self.data
        return dict(total=len(docs),counts=counts,zones=zones,indexed=len(self.full),
                    busy=self.busy,gen=self.generation,last=int(self.last),failures=self.failures)

    def resolve(self,source,target):
        if not isinstance(target,str) or not isinstance(source,str) or len(target)>4096:return []
        docs,paths,base,*_=self.data
        for raw in dict.fromkeys([target,unquote(target),unquote(target.split('#')[0].split('?')[0])]):
            if not raw or raw.startswith('//') or re.match('^[a-zA-Z][a-zA-Z0-9+.-]*:',raw):continue
            opts=[raw,raw+'.md'] if not raw.lower().endswith('.md') else [raw]
            for loc in (posixpath.dirname(source),''):
                for part in opts:
                    p=norm(posixpath.normpath(posixpath.join(loc,part)).lstrip('/'))
                    if p in paths:return [paths[p]]
            for part in opts:
                v=norm(part);c=base.get(posixpath.basename(v),[])
                matches=[p for p in c if norm(p).endswith('/'+v) or norm(p)==v]
                if matches:return matches
        return []

    @staticmethod
    def public(d):
        return {k:d[k] for k in ('path','title','time','kind','zone','size')}

    def detail(self,path):
        docs,_,_,siblings,*_=self.data
        if path not in docs:raise StoreError(404,'这份资料暂时不可用，请刷新或确认同步状态。')
        d=docs[path]
        item=self.public(d)
        item['related']=[]
        folder=posixpath.dirname(path)
        if folder:
            others=sorted((docs[x] for x in siblings[folder] if x!=path),key=lambda f:(f['kind']=='image',-f['time']))
            item['related']=[self.public(o) for o in others[:60]]
        if d['kind']=='md':item.update(self.store.read(path))
        if d['kind']=='html':
            raw=self.store.asset(path)[0]
            item['rev']=hashlib.sha256(raw).hexdigest()
            from minutes import eligible
            item['minutes']=eligible(docs,path,raw)
            links=htmlpreview.links(raw);valid=[]
            for title,href in links[:120]:
                hits=self.resolve(path,href)
                if len(hits)==1 and hits[0]!=path and hits[0] in docs:
                    valid.append(dict(title=title or docs[hits[0]]['title'],path=hits[0]))
            item['links']=valid
        return item

    def search(self,args,hidden=frozenset()):
        if args.get("phase")==1:
            result=retrieval.find(self,args,hidden)
            if result['state']['busy'] and result['items']:
                first=result['items'][0]
                # A filename can be indexed before its actual Markdown title.
                result['pendingPreview']=first['kind']=='md' and first['path'] not in self.fields
            if hidden:
                docs=self.data[0]
                counts=result['state']['zones'].copy()
                counts.subtract(docs[p]['zone'] for p in hidden if p in docs)
                result['browseZones']=counts
            return result
        docs=self.data[0];full=self.full
        words=norm(str(args.get('q',''))[:200]).split()[:10]
        parts=[w.encode() for w in words];fmt=args.get('kind');area=args.get('area')
        saved=args.get('saved');limit=max(1,min(len(docs),int(args.get('limit',30))))
        hits=[];grouped=set()
        source=(docs.get(k) for k in saved if isinstance(k,str)) if isinstance(saved,list) else docs.values()
        for d in source:
            if not d or (fmt and d['kind']!=fmt) or (area and area!=d['zone']):continue
            if not words and not isinstance(saved,list) and d['path'] in hidden:continue
            p=d['path'];match=0;pos=-1;body=None
            if words:
                for w,part in zip(words,parts):
                    if w in d['key']:match+=1;continue
                    if args.get('names'):break
                    body=full.get(p,b'')
                    j=body.find(part)
                    if j<0:break
                    if pos<0:pos=j
                else:
                    hits.append((match,d,pos));continue
                continue
            hits.append((0,d,pos))
        if words:hits.sort(key=lambda h:-h[0])
        if args.get('order')=='old':hits.sort(key=lambda h:h[1]['time'])
        if args.get('order')=='name':hits.sort(key=lambda h:h[1]['title'].casefold())
        results=[];groups={};n=0
        for _,d,pos in hits:
            path=d['path']
            group=(not fmt and saved is None and not words and path.startswith('Learning/web/')
                   and d['kind']!='image' and re.fullmatch(r'(?:article(?:[._-].*)?|translation|enriched)',PurePosixPath(path).stem,re.I))
            if group:
                f=posixpath.dirname(path)
                if f in groups:
                    if groups[f] is not None:groups[f]['versions'].append(self.public(d))
                    continue
            n+=1
            obj=None
            if n<=limit:
                obj=self.public(d)
                if pos>=0:
                    obj['snippet']=' '.join(full[path][max(0,pos-70):pos+138].decode('utf8',errors='ignore').split())
                if group:obj['versions']=[]
                results.append(obj)
            if group:groups[f]=obj
        return dict(items=results,total=n,**{'state':self.status()})
