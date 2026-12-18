"""Local-only service contracts. All data generated in an isolated work folder."""
from pathlib import Path
from tempfile import TemporaryDirectory
from http.client import HTTPConnection
from urllib.parse import urlencode
from threading import Thread
import base64, json, unittest, time, sys
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import Local, Storage

PNG=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=')
PDF=b'%PDF-1.4\n1 0 obj\n<</Type/Catalog>>\nendobj\n%%EOF\n'
NOTE='Learning/web/资料/example.md'
HTML='Learning/web/资料/index.html'
PHOTO='Learning/web/画 面.png'
DOC='Learning/资料.pdf'
def write_file(root,path,content):
    target=root/path
    target.parent.mkdir(exist_ok=True,parents=True)
    target.write_bytes(content if isinstance(content,bytes) else content.encode())
    return target

class TestBackend(unittest.TestCase):
    def setUp(self):
        tempdir=TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        self.base=Path(tempdir.name)
        self.root=self.base/'库'; self.backup=self.base/'备份'
        self.note=write_file(self.root,NOTE,'# 标题\n正文包含测试样本一号 ABCD\n')
        write_file(self.root,HTML,'<html><body>站点样本二号<img src="../画%20面.png"><a href="../../资料.pdf">附件</a><script>XXXXX()</script></body></html>')
        write_file(self.root,PHOTO,PNG)
        write_file(self.root,DOC,PDF)
        for forbidden in ['.obsidian/插件.md','snapshots/a.md','Reading Capture/creation-projects/a.md','Learning/reading-notes/topic-miner/candidates.md','Raw/MacProVault/x.md','Learning/web/_skills/a.md']:
            write_file(self.root,forbidden,'未索引')
        self.srv=Local(Storage(self.root,self.backup),0)
        self.t=Thread(target=self.srv.serve_forever,args=(.015,),daemon=True)
        self.t.start()
        self.addCleanup(self.close_service)
        self.assertTrue(self.srv.index.ready.wait(2))
        self.wait_for(lambda: not self.srv.index.busy)
    def close_service(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.t.join(1)
    def wait_for(self,f):
        end=time.monotonic()+3
        while not f():
            if time.monotonic()>end:self.fail('Timed out waiting on index')
            time.sleep(.015)
    def request(self,path,data=None,method='POST',headers=None,expected=200):
        c=HTTPConnection('127.0.0.1',self.srv.server_port,timeout=5)
        hd={'Origin':self.srv.origin,'X-Reader':self.srv.token,'Content-Type':'application/json'} if method=='POST' else {}
        if headers:hd.update(headers)
        try:
            c.request(method,path,json.dumps(data or {}).encode() if method=='POST' else None,hd)
            r=c.getresponse(); body=r.read()
            self.assertEqual(r.status,expected,'Unexpected response code')
            self.assertIn('no-store',r.getheader('Cache-Control',''))
            return dict(r.getheaders()),body
        finally:c.close()
    def post(self,endpoint,**data):
        return json.loads(self.request(endpoint,data)[1])
    def media(self,path,headers=None,expected=200,method='GET',**params):
        return self.request('/media?'+urlencode({'key':self.srv.media,'path':path,**params}),method=method,headers=headers,expected=expected)
    def test_access_rules(self):
        self.assertEqual(self.srv.server_address[0],'127.0.0.1')
        for h in [{'Origin':'https://example.invalid'}, {'X-Reader':''}, {'Host':'localhost'}, {'Content-Type':'text/plain'}]:
            self.request('/search',headers=h,expected=403)
        self.media(PHOTO,key='',expected=403)
        self.media(NOTE,expected=404)
        self.assertEqual(self.post('/status')['total'],4)
        self.assertEqual(self.post('/search',q='未索引')['total'],0)
    def test_body_search(self):
        self.assertEqual(self.post('/search',q='一号 abcD')['items'][0]['path'],NOTE)
        self.assertEqual(self.post('/search',q='二号')['items'][0]['path'],HTML)
        self.assertEqual(self.post('/search',q='XXXXX')['total'],0)
        self.assertEqual(self.post('/search',q='一号',names=True)['total'],0)
        self.assertEqual(self.post('/search',q='面',kind='image')['total'],1)
        self.assertEqual(self.post('/search',q='资料',kind='pdf')['total'],1)
    def test_save_and_conflict(self):
        a=self.post('/read',path=NOTE)
        saved=self.post('/save',path=NOTE,rev=a['rev'],text='# 草稿\n更新测试\n')
        self.assertNotEqual(a['rev'],saved['rev'])
        self.wait_for(lambda:self.post('/search',q='更新测试')['total']==1)
        self.assertEqual(self.note.read_text(),saved['text'])
        self.assertEqual(list(self.backup.rglob('example.md'))[0].read_text(),a['text'])
        self.note.write_text('另一个客户端修改')
        self.request('/save',dict(path=NOTE,rev=saved['rev'],text='内容'),expected=409)
        self.assertEqual(self.note.read_text(),'另一个客户端修改')
        self.request('/save',dict(path=DOC,rev='no',text='foo'),expected=403)
    def test_refresh(self):
        p=write_file(self.root,'Work/新笔记.md','本日记录')
        self.post('/status',refresh=True)
        self.wait_for(lambda:self.post('/search',q='本日记录')['total']==1)
        p.write_text('更新的正文')
        self.post('/status',refresh=True)
        self.wait_for(lambda:self.post('/search',q='更新的正文')['total']==1)
        p.rename(p.with_name('笔记改名.md'))
        self.post('/status',refresh=True)
        self.wait_for(lambda:self.post('/search',q='笔记改名')['total']==1)
        p.with_name('笔记改名.md').unlink()
        self.post('/status',refresh=True)
        self.wait_for(lambda:self.post('/search',q='笔记改名')['total']==0)
    def test_relations(self):
        for target,expect in [('../画%20面.png',PHOTO),('../../资料.pdf#page=1',DOC),('example#标题',NOTE),('example',NOTE)]:
            self.assertEqual(self.post('/resolve',path=HTML,target=target)['items'],[expect])
        self.assertEqual(self.post('/read',path=HTML)['links'][0]['path'],DOC)
        self.assertEqual(self.media(NOTE,target='../画%20面.png')[1],PNG)
        hdr,content=self.media(HTML)
        self.assertIn('sandbox',hdr['Content-Security-Policy'])
        self.assertNotIn(b'XXXXX',content)
        self.assertIn(b'/media?',content)
    def test_pdf(self):
        hdr,content=self.media(DOC,method='HEAD')
        self.assertEqual(int(hdr['Content-Length']),len(PDF))
        self.assertEqual(content,b'')
        self.assertEqual(hdr['Content-Type'],'application/pdf')
        for spec,part in [('0-3',PDF[:4]),('2-',PDF[2:]),('-4',PDF[-4:])]:
            hdr,content=self.media(DOC,headers={'Range':'bytes='+spec},expected=206)
            self.assertEqual(content,part)
            self.assertIn('Content-Range',hdr)
        self.media(DOC,headers={'Range':'bytes=300-400'},expected=416)
    def test_automatic_refresh_and_versions(self):
        root='Learning/web/articles/20261215_Book/'
        for fname in ('article.md','article.zh-CN.md','article.pdf'):
            write_file(self.root,root+fname,PDF if fname.endswith('.pdf') else '词条'+fname)
        self.srv.index.last=time.time()-60
        self.post('/status')
        self.wait_for(lambda:self.post('/search',q='词条')['total']==2)
        browser=self.post('/search',area='网页收藏')
        entries=[d for d in browser['items'] if d['path'].startswith(root)]
        self.assertEqual(len(entries),1)
        self.assertEqual(len(entries[0]['versions']),2)
        self.assertEqual(self.post('/search',q='Book')['total'],3)
        self.assertEqual(self.post('/search',q='Book',kind='md')['total'],2)
    def test_duplicate_titles(self):
        for sibling in ('A','B'):
            write_file(self.root,sibling+'/共享.md','正文')
        self.post('/status',refresh=True)
        self.wait_for(lambda:self.post('/search',q='共享')['total']==2)
        self.assertEqual(set(self.post('/resolve',path=NOTE,target='共享')['items']),{'A/共享.md','B/共享.md'})
        self.assertEqual(self.post('/resolve',path='A/当前.md',target='共享')['items'],['A/共享.md'])
    def test_empty_index(self):
        for name in (NOTE,HTML,PHOTO,DOC):(self.root/name).unlink()
        old=self.srv.index.last
        self.post('/status',refresh=True)
        self.wait_for(lambda:self.srv.index.last>old)
        self.assertEqual(self.post('/search',q='一号')['total'],0)
        self.assertEqual(self.post('/status')['total'],0)

if __name__=='__main__':unittest.main(verbosity=2)
