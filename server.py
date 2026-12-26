"""Personal, loopback-only vault reader. No externally loaded code, no telemetry."""
import errno
import sys, os, json, mimetypes, time, secrets, threading, re, posixpath, shutil, subprocess
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from configure import STATE, VAULT_ID, private_write, registered_vaults
from storage import Storage, StoreError, allow_download as _allow_download, read_cause as _read_cause
from library import Index
from visibility import Visibility
import htmlpreview, annotations, hashlib, hmac, base64, stat, tempfile

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE/'mobile'))
from star_client import DesktopStars
from transport import Refusal
WEB=HERE/'web'
STATIC={'/':'index.html',**{'/web/'+x:x for x in ('style.css','app.js','minutes.js','minutes-people.js','visibility.js','visibility.css','selection.js','quick.js','quick.css','render.js','lake.svg','vendor/marked.umd.js')}}
STATIC['/web/pictures.js']='pictures.js'
STATIC['/web/pictures.css']='pictures.css'
STATIC['/web/resident.js']='resident.js'
STATIC['/web/stars.js']='stars.js'
STATIC['/web/stars.css']='stars.css'
PORT=17839
def production():
    if not VAULT_ID:
        raise RuntimeError('请先运行 python3 configure.py 选择 Obsidian 笔记库。')
    actual=registered_vaults().get(VAULT_ID)
    if actual is None or not (actual/'.obsidian').is_dir():
        raise RuntimeError('已选择的笔记库尚未就绪。')
    return actual

def browser_secret(folder):
    path=folder/'browser.key'
    try:
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    except FileNotFoundError:
        seed=secrets.token_bytes(32)
        private_write(path,seed)
        return seed
    with os.fdopen(fd,'rb') as f:
        st=os.fstat(f.fileno())
        if (not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid()
                or st.st_nlink!=1 or st.st_mode & 0o077 or st.st_size!=32):
            raise PermissionError('请检查轻阅的本机浏览器授权文件。')
        return f.read(32)

def startup_store():
    return Storage(production(),STATE/'保存前备份')

# macOS File Provider exposes filenames before the contents are local.
_RETRY_DELAYS = (0.5, 1, 2, 3)
_TRANSIENT = {errno.EAGAIN, errno.ETIMEDOUT, errno.EBUSY, errno.ENETDOWN,
              errno.ENETUNREACH, errno.ENOTCONN, errno.EINTR, errno.ESTALE}

def cloud_read(store, path, operation):
    # Only called with indexed paths. Keep the store's no-follow checks on every attempt.
    try:
        placeholder = bool((store.root / path).lstat().st_flags & 0x40000000)
    except (AttributeError, OSError):
        placeholder = False
    try:
        return _retry_read(operation, placeholder)
    except (StoreError, OSError) as exc:
        # read(2) and pread(2) report EDEADLK when a launchd service cannot
        # materialize a File Provider placeholder. Sleeping won't change that.
        if sys.platform != 'darwin' or getattr(_read_cause(exc), 'errno', None) != errno.EDEADLK:
            raise
    with _allow_download():
        try:
            return _retry_read(operation, placeholder)
        except (StoreError, OSError) as exc:
            if getattr(_read_cause(exc), 'errno', None) != errno.EDEADLK:
                raise
            raise StoreError(503, '系统暂时无法下载此文件，请检查同步状态后重试。') from None

def _retry_read(operation, placeholder):
    for delay in (*_RETRY_DELAYS, None):
        try:
            return operation()
        except (StoreError, OSError) as exc:
            cause = _read_cause(exc)
            if not isinstance(cause, OSError) or not (cause.errno in _TRANSIENT or
                    (cause.errno == errno.EIO and placeholder)):
                raise
            if delay is None:
                raise StoreError(503, '多次重试后仍无法读取。请检查 Google Drive 和网络，或在访达中将文件设为离线可用后重试。') from None
        time.sleep(delay)

def ready_asset(store, path):
    stream, mime = store.open_asset(path)
    try:
        # Trigger hydration before sending HTTP headers, without changing the range offset.
        os.pread(stream.fileno(), 1, 0)
        return stream, mime
    except BaseException:
        stream.close()
        raise


# Interactive documents have an opaque origin. Never share a reader credential
# or the general /media URL with a document that can execute scripts.
_INTERACTIVE_CSP = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "img-src data:; font-src data:; media-src data:; connect-src 'none'; "
    "object-src 'none'; frame-src 'none'; worker-src 'none'; base-uri 'none'; "
    "form-action 'none'; frame-ancestors 'self'; sandbox allow-scripts"
)


def interactive_bytes(s, path, rev):
    if not isinstance(path,str) or s.index.data[0].get(path,{}).get('kind')!='html':
        raise StoreError(404,'只能打开笔记库中已索引的 HTML 文件。')
    if not isinstance(rev,str) or not re.fullmatch(r'[a-f0-9]{64}',rev):
        raise StoreError(400,'缺少文件版本，请重新打开。')
    with s.gate:
        raw,mime=cloud_read(s.store,path,lambda: s.store.asset(path))
        if mime!='text/html' or hashlib.sha256(raw).hexdigest()!=rev:
            raise StoreError(409,'文件已变化，请重新读取并确认新版本。')
        return raw


class InteractiveTickets:
    # Only metadata lives in memory. Redeem once, then recheck the exact bytes.
    def __init__(self):
        self.lock=threading.Lock()
        self.pending={}

    def issue(self,path,rev):
        with self.lock:
            now=time.monotonic()
            self.pending={k:v for k,v in self.pending.items() if v[0]>now}
            if len(self.pending)>=32:
                raise StoreError(429,'打开次数过多，请稍后再试。')
            url='/interactive/'+secrets.token_urlsafe(32)
            self.pending[url]=(now+30,path,rev)
            return url

    def take(self,url):
        with self.lock:
            item=self.pending.pop(url,None)
        if not item or item[0]<=time.monotonic():
            raise StoreError(403,'本次打开已过期，请退出后重试。')
        return item[1:]


class Local(ThreadingHTTPServer):
    request_queue_size=32
    def __init__(self,store,port,*,resident=False):
        super().__init__(('127.0.0.1',port),Handler)
        self.host='127.0.0.1:'+str(self.server_port)
        self.origin='http://'+self.host
        self.resident=resident
        self.index=None
        self.stop_waiting=threading.Event()
        self.token=secrets.token_urlsafe(32)
        if resident:
            # The launch key changes on every start. Paired browsers derive it
            # locally from a new public nonce and a non-exportable signing key.
            self.seed=browser_secret(STATE)
            self.nonce=secrets.token_urlsafe(32)
            mac=hmac.digest(self.seed,self.nonce.encode('ascii'),'sha256')
            self.token=base64.urlsafe_b64encode(mac).decode('ascii').rstrip('=')
        self.media=secrets.token_urlsafe(32)
        self.interactive=InteractiveTickets()
        self.boot=self.origin+'/#key='+self.token
        self.last_use=time.monotonic()
        self.gate=threading.BoundedSemaphore(3)
        if store is not None:self.attach_store(store)
        else:threading.Thread(target=self.await_vault,daemon=True).start()

    def attach_store(self,store):
        # The registered library keeps its identity if moved to another machine.
        # Standalone and temporary libraries never share its preferences.
        vault=VAULT_ID if VAULT_ID and store.backup.parent==STATE and store.root==production() else hashlib.sha256(os.fsencode(store.root.resolve())).hexdigest()
        self.store=store
        self.visibility=Visibility(store.backup.parent/'浏览偏好'/(vault+'.json'))
        index=Index(store)
        self.stars=DesktopStars(store.root,store.backup.parent,index,VAULT_ID if vault==VAULT_ID else '')
        self.index=index  # Publish last: requests wait for a fully wired store.

    def await_vault(self):
        # At login Google Drive may appear after launchd starts the listener.
        delay=1
        while not self.stop_waiting.is_set():
            try:
                self.attach_store(startup_store())
                return
            except (OSError,RuntimeError,ValueError,KeyError,TypeError,StoreError):
                self.stop_waiting.wait(delay)
                delay=min(15,delay*2)
    def server_close(self):
        if hasattr(self,'stop_waiting'):self.stop_waiting.set()
        if hasattr(self,'stars'):self.stars.close()
        super().server_close()
    def handle_error(self,request,address):pass
    def service_actions(self):
        if not self.resident and time.monotonic()-self.last_use>3600:
            threading.Thread(target=self.shutdown,daemon=True).start()

class Handler(BaseHTTPRequestHandler):
    server_version='LocalReader'
    sys_version=''
    def setup(self):
        super().setup()
        self.connection.settimeout(25)
    def log_message(self,*args):pass
    def headers_for(self,n,mime,code=200,csp=None,extra=None):
        self.send_response(code)
        self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(n))
        self.send_header('Cache-Control','private, no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Frame-Options','SAMEORIGIN')
        self.send_header('Content-Security-Policy',csp or "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-src 'self'; frame-ancestors 'self'; object-src 'none'; form-action 'none'; base-uri 'none'")
        for k,v in (extra or {}).items():self.send_header(k,v)
        self.end_headers()
    def send(self,raw,mime,code=200,csp=None):
        self.headers_for(len(raw),mime,code,csp)
        if self.command!='HEAD':self.wfile.write(raw)
    def result(self,obj,code=200):
        self.send(json.dumps(obj,ensure_ascii=False,separators=(',',':')).encode(),'application/json; charset=utf-8',code)
    def route(self):
        s=self.server
        try:
            if self.headers.get('Host')!=s.host:raise StoreError(403,'仅支持本机访问。')
            url=urlsplit(self.path)
            if self.command=='POST':
                if self.headers.get('Origin')!=s.origin or self.headers.get('Content-Type')!='application/json' or not secrets.compare_digest(self.headers.get('X-Reader',''),s.token):
                    raise StoreError(403,'会话已结束。请双击「打开轻阅」重新进入。')
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=24*1024**2:raise StoreError(413,'请求大小超出限制。')
                data=json.loads(self.rfile.read(size))
                if not isinstance(data,dict):raise ValueError
                s.last_use=time.monotonic()
                return self.api(url.path,data)
            if url.path in STATIC:
                f=WEB/STATIC[url.path]
                return self.send(f.read_bytes(),mimetypes.guess_type(f.name)[0] or 'text/plain')
            if url.path=='/challenge' and s.resident:
                return self.result({'nonce':s.nonce})
            if url.path.startswith('/interactive/'):
                if (self.command!='GET' or url.query or self.headers.get('Sec-Fetch-Dest')!='iframe'
                        or self.headers.get('Sec-Fetch-Site')!='same-origin'):
                    raise StoreError(403,'请从轻阅的交互阅读入口打开。')
                path,rev=s.interactive.take(url.path)
                raw=interactive_bytes(s,path,rev)
                self.headers_for(len(raw),'text/html; charset=utf-8',csp=_INTERACTIVE_CSP,
                    extra={'Permissions-Policy':'camera=(), microphone=(), geolocation=(), display-capture=(), clipboard-read=(), clipboard-write=(), fullscreen=(), payment=()',
                           'X-DNS-Prefetch-Control':'off'})
                self.wfile.write(raw)
                return
            if url.path=='/media':
                args={k:v[0] for k,v in parse_qs(url.query).items()}
                if not secrets.compare_digest(args.get('key',''),s.media):raise StoreError(403,'无访问权限。')
                if s.index is None:raise StoreError(503,'正在等待本机笔记库。')
                return self.media(args)
            raise StoreError(404,'没有找到资源。')
        except StoreError as e:self.result(dict(error=str(e)),e.status)
        except (ValueError,TypeError,KeyError,UnicodeError):self.result(dict(error='无法解析请求或文件内容。'),400)
        except (BrokenPipeError,ConnectionResetError,TimeoutError):pass
        except Exception:self.result(dict(error='读取失败，请确认文件已同步到本机，或重新打开轻阅。'),500)
    do_GET=do_POST=do_HEAD=route
    def api(self,action,a):
        s=self.server;idx=s.index
        if action=='/bye':
            self.result({'ok':True})
            threading.Thread(target=s.shutdown,daemon=True).start()
            return
        if action=='/hello':
            hello=dict(media=s.media,ready=idx is not None and idx.ready.is_set(),
                       waiting=idx is None,resident=s.resident)
            if s.resident and a.get('remember') is True:
                hello['pair']=base64.b64encode(s.seed).decode('ascii')
            return self.result(hello)
        if idx is None:raise StoreError(503,'正在等待本机笔记库，轻阅会自动重试。')
        if action=='/stars':
            try:
                return self.result(s.stars.handle(a))
            except Refusal as exc:
                return self.result(exc.payload,exc.status)
        idx.ready.wait(6)
        p=a.get('path','')
        if action=='/status':
            if a.get('refresh'):idx.wake.set()
            if not a.get('hidden'):idx.touch()
            state=idx.status()
            state['stars']=s.stars.state()
            state['visibilityRevision']=s.visibility.snapshot(idx.data[0])[1]
            if p:state['modified']=idx.data[0].get(p,{}).get('time')
            return self.result(state)
        if action=='/visibility':
            with s.gate:return self.result(s.visibility.handle(idx.data[0],a))
        if action=='/search':
            idx.touch()
            with s.gate:
                hidden,revision,warning=s.visibility.snapshot(idx.data[0])
                result=idx.search(a,hidden)
                result['state']['visibilityRevision']=revision
                if warning:result['visibilityWarning']=warning
                return self.result(result)
        if action=='/interactive-open':
            rev=a.get('rev')
            interactive_bytes(s,p,rev)
            return self.result({'url':s.interactive.issue(p,rev)})
        if action=='/annotation-text':
            if idx.data[0].get(p,{}).get('kind')!='html':raise StoreError(404,'网页不可用。')
            raw=cloud_read(s.store,p,lambda: s.store.asset(p))[0]
            return self.result(dict(text=htmlpreview.plain_text(raw),rev=hashlib.sha256(raw).hexdigest()))
        if action in ('/capture-context','/capture-save','/capture-undo'):
            import capture
            with s.gate:
                if action=='/capture-context':return self.result(capture.context(idx,p))
                if action=='/capture-undo':return self.result(capture.undo(idx,a))
                return self.result(capture.save(idx,a))
        if action in ('/picture-list','/picture-open','/picture-save','/picture-remove'):
            import picture_notes
            with s.gate, _allow_download():
                return self.result(picture_notes.dispatch(idx,action,a))
        if action=='/annotations':return self.result(annotations.listing(idx,p))
        if action in ('/addition-preview','/addition-save'):
            return self.result(annotations.submit(idx,a,action=='/addition-save'))
        if action in ('/minutes-open','/minutes-save'):
            import minutes
            with s.gate:return self.result(minutes.handle(idx,a,action=='/minutes-save'))
        if action=='/read':
            if p not in idx.data[0]:
                raise StoreError(404,'这份资料暂时不可用，请刷新或确认同步状态。')
            def detail():
                doc=idx.detail(p)
                # A gallery only needs metadata. Fetch each tile independently
                # via /media, even if the cover is not available.
                if doc['kind']=='pdf' or (doc['kind']=='image' and a.get('album') is not True):
                    ready_asset(s.store,p)[0].close()
                return doc
            return self.result(cloud_read(s.store,p,detail))
        if action=='/resolve':return self.result({'items':idx.resolve(p,a.get('target',''))})
        if action=='/save':
            if p not in idx.data[0]:raise StoreError(409,'原文件已不在索引中。请保留草稿，确认文件是否已移动。')
            note=s.store.save(p,a.get('text'),a.get('rev'))
            idx.wake.set()
            return self.result(note)
        raise StoreError(404,'找不到操作。')

    def media(self,args):
        s=self.server;idx=s.index
        if 'snapshot' in args:
            with s.gate, _allow_download():
                return self.send(s.store.picture(args['snapshot']),'image/jpeg')
        p=args.get('path','');docs=idx.data[0]
        if 'target' in args:
            matches=idx.resolve(p,args['target'])
            p=matches[0] if len(matches)==1 and docs.get(matches[0],{}).get('kind')=='image' else ''
        if p not in docs or docs[p]['kind']=='md':raise StoreError(404,'未找到附件。')
        kind=docs[p]['kind']
        if kind=='html':
            def url_for(target,image):
                if not image:return ''
                candidates=idx.resolve(p,target)
                if len(candidates)!=1 or docs.get(candidates[0],{}).get('kind')!='image':return ''
                return '/media?'+urlencode(dict(path=candidates[0],key=s.media))
            with s.gate:
                raw=cloud_read(s.store,p,lambda: s.store.asset(p))[0]
                if args.get('rev') and hashlib.sha256(raw).hexdigest()!=args['rev']:
                    raise StoreError(409,'网页已更新，请重新打开。')
                html=htmlpreview.preview(raw,url_for,text_only=args.get('text')=='1',hit=args.get('hit',''))
            csp="default-src 'none'; script-src 'none'; style-src 'unsafe-inline'; img-src data: "+s.origin+"; base-uri 'none'; form-action 'none'; frame-ancestors 'self'; sandbox"
            # Only static, revision-bound previews expose text to the parent reader.
            if args.get('rev') and args.get('select')=='1':csp+=' allow-same-origin'
            return self.send(html,'text/html; charset=utf-8',csp=csp)
        stream,mime=cloud_read(s.store,p,lambda: ready_asset(s.store,p))
        with stream:
            if mime in ('image/heic','image/heif','image/tiff'):
                import tempfile
                with s.gate, tempfile.TemporaryDirectory() as td:
                    src=Path(td)/('image'+Path(p).suffix);dest=Path(td)/'out.png'
                    with src.open('wb') as f:shutil.copyfileobj(stream,f)
                    subprocess.run(['/usr/bin/sips','-s','format','png',str(src),'--out',str(dest)],capture_output=True,timeout=25,check=True)
                    return self.send(dest.read_bytes(),'image/png')
            n=os.fstat(stream.fileno()).st_size
            start=0;end=n-1;code=200
            extra={'Accept-Ranges':'bytes','Content-Disposition':'inline'}
            match=re.fullmatch(r'bytes=(\d*)-(\d*)',self.headers.get('Range',''))
            if match and any(match.groups()):
                x,y=match.groups()
                if x:start=int(x);end=min(int(y),end) if y else end
                else:start=max(0,n-int(y))
                if not 0<=start<=end:raise StoreError(416,'文件范围无效。')
                code=206;extra['Content-Range']=f'bytes {start}-{end}/{n}'
            csp=None
            if mime=='image/svg+xml':csp="default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox; frame-ancestors 'none'"
            self.headers_for(end-start+1,mime,code,csp,extra)
            if self.command=='HEAD':return
            stream.seek(start);left=end-start+1
            while left>0:
                chunk=stream.read(min(left,1024*256))
                if not chunk:break
                self.wfile.write(chunk);left-=len(chunk)

def main(resident=False):
    os.umask(0o077)
    STATE.mkdir(mode=0o700,parents=True,exist_ok=True)
    if STATE.is_symlink() or STATE.stat().st_uid!=os.getuid():
        raise PermissionError('请检查轻阅设置目录。')
    if not VAULT_ID:raise SystemExit('请先运行 python3 configure.py 选择 Obsidian 笔记库。')
    srv=Local(None if resident else startup_store(),PORT,resident=resident)
    info=STATE/'session'
    try:
        private_write(info,srv.boot.encode('ascii'))
        srv.serve_forever()
    finally:
        if not info.is_symlink() and info.is_file() and info.read_text()==srv.boot:info.unlink()
        srv.server_close()

if __name__=='__main__':
    main('--resident' in sys.argv[1:])
