"""One-click local star view on the Mini. Never a Serve target or admin session."""
import base64
import secrets
import threading
import time

from shelf_raster import Rasterizer
from shelf_text import extract
from star_source import TEXT
from transport import LocalHTTP, Refusal, require
from vault_source import SourceIssue


class MiniDesk:
    def __init__(self,app):
        self.app=app
        self.http=None
        self.worker=None
        self.readers=threading.BoundedSemaphore(2)
        self.reset()

    def reset(self):
        self.ticket=self.session=self.catalog=self.vault=None
        self.due=0

    def launch(self):
        # Called only through the user-only UNIX socket. Launching a second
        # window rotates the short-lived key. No session is stored on disk.
        if not self.app.stars.vault or self.app.stop.is_set():
            return dict(error='inactive')
        if not self.http:
            self.http=LocalHTTP('desk',self)
            self.worker=threading.Thread(target=self.http.serve_forever,args=(.15,),daemon=True)
            self.worker.start()
        self.vault=self.app.stars.vault
        self.ticket=secrets.token_urlsafe(32)
        self.expires=time.monotonic()+60
        return dict(url=self.http.url,ticket=self.ticket)

    def check(self,token):
        require(self.session and type(token) is str and token.isascii()
                and secrets.compare_digest(token,self.session) and time.monotonic()<self.due
                and self.vault and self.vault==self.app.stars.vault and not self.app.stop.is_set()
                and not self.app.store.failed.is_set(),401,'locked')

    def media(self,path,token):
        raise Refusal(404,'missing')

    def post(self,path,args,token):
        require(path.startswith('/api/desk/'),404,'missing')
        action=path[10:]
        with self.app.lock:
            if action=='enter':
                key=args.get('key')
                require(self.ticket and type(key) is str and key.isascii() and
                        secrets.compare_digest(key,self.ticket) and time.monotonic()<self.expires
                        and self.vault and self.vault==self.app.stars.vault,401,'locked')
                self.ticket=None
                self.session=token=secrets.token_urlsafe(32)
                self.due=time.monotonic()+8*3600
                return dict(ok=True),token
            self.check(token)
            if action=='exit':
                self.reset()
                return {},''
            require(action in ('list','browse','add','remove','read'),404,'missing')
        try:
            if action=='read':
                return self.preview(args,token),None
            result=self.app.stars.post(action,args,token,desk=True)
            for row in result['items']:
                row.pop('hash',None)
            return result,None
        except SourceIssue as exc:
            raise Refusal(409,exc.reason) from None
        except (OSError,ValueError):
            raise Refusal(409,'unavailable') from None

    def preview(self,args,token):
        with self.app.lock:
            self.check(token)
            file=args.get('file')
            require(args.keys()=={'file'} and isinstance(file,str) and self.catalog and file in self.catalog,
                    409,'stale')
            path,identity=self.catalog[file]
            source=self.app.stars.source(self.vault)
        require(self.readers.acquire(False),429,'busy')
        try:
            spec=source.spec(path)
            require(identity==spec['identity'],409,'stale')
            raw=source.read_star(path,spec)
            kind=spec['kind']
            if kind in TEXT:
                title,body=extract(path,kind,raw)
                result=dict(title=title,blocks=body['blocks'],kind=kind)
            else:
                raster=Rasterizer()
                try:
                    image=next(raster.frames(kind,raw))
                    result=dict(kind=kind,image=base64.b64encode(image).decode('ascii'))
                finally:
                    raster.close()
            source.verify_one(path,spec)
            with self.app.lock:
                self.check(token)
                return result
        finally:
            self.readers.release()

    def close(self):
        self.reset()
        if self.http:
            self.http.shutdown()
            self.http.server_close()
            self.worker.join(2)
            self.http=self.worker=None
