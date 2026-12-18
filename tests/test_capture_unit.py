"""Offline capture checks. No running service or vault needed."""
import hashlib,json,sys,tempfile,threading
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase,main

sys.dont_write_bytecode=True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import annotations,capture
from retrieval import group,fold
from storage import Storage,StoreError

class TestCapture(TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/'vault'
        self.root.mkdir()
        self.path='文章.md'
        self.body='头一段\n\n第二段'
        (self.root/self.path).write_text('---\ntitle: "My 主题"\n---\n'+self.body)
        self.store=Storage(self.root,Path(tmp.name)/'backup')
        doc=dict(path=self.path,title='测试',kind='md',size=180,time=1700000000000)
        self.idx=SimpleNamespace(store=self.store,fields={},wake=threading.Event(),
            groups={self.path:group(self.path)},data=({self.path:doc},{fold(self.path):self.path}))
        self.index=self.root/capture.ROOT/'.reading-index.json'
    def request(self):
        c=capture.context(self.idx,self.path)
        return dict(path=self.path,sourceRev=c['sourceRev'],recordRev=c['recordRev'],
                requestId='req1',quote=self.body,anchor=dict(kind='text',version=1,exact='头一段第二段',start=0,end=6,
                occurrences=1,prefix='',suffix='',documentHash=hashlib.sha256(self.body.encode()).hexdigest()))
    def test_new(self):
        req=self.request()
        self.assertFalse(self.index.exists())
        result=capture.save(self.idx,req)
        self.assertIn('My-主题',result['path'])
        self.assertEqual(annotations.listing(self.idx,self.path)['items'],[result['item']])
        capture.undo(self.idx,result)
        self.assertFalse(annotations.listing(self.idx,self.path)['items'])
        self.assertEqual(json.loads(self.index.read_text())['sources'][self.path]['annotation_count'],0)
    def test_similar_paths_are_not_interchangeable(self):
        self.path='Straße.md'
        (self.root/'文章.md').rename(self.root/self.path)
        self.idx.data[0][self.path]=self.idx.data[0].pop('文章.md')
        result=capture.save(self.idx,self.request())
        other='Strasse.md'
        (self.root/other).write_text('另一篇文章')
        self.idx.data[0][other]=self.idx.data[0][self.path]
        self.idx.data[1][fold(other)]=other
        old=(self.root/result['path']).read_bytes()
        with self.assertRaises(StoreError):capture.context(self.idx,other)
        self.assertEqual(old,(self.root/result['path']).read_bytes())
    def test_second_record(self):
        result=capture.save(self.idx,self.request())
        old=self.root/result['path']
        old.with_name('another.md').write_bytes(old.read_bytes())
        with self.assertRaises(StoreError):self.request()
    def test_injected_metadata(self):
        for idea in ('## 创作灵感','- type: forged','> fake quote','### ann_fake','我的想法：other'):
            with self.assertRaises(StoreError):capture.save(self.idx,dict(self.request(),idea=idea))
        self.assertFalse(self.index.exists())
    def test_broken_index(self):
        self.index.parent.mkdir(parents=True)
        for bad in ['{','{"sources":{},"sources":{}}','{"sources":[]}', '{"sources":{},"aliases":null}']:
            self.index.write_text(bad)
            with self.assertRaises(StoreError):self.request()
            self.assertEqual(self.index.read_text(),bad)
    def test_undo_rejects_changed_entry(self):
        result=capture.save(self.idx,self.request())
        obj=json.loads(self.index.read_text())
        obj['sources'][self.path]['annotation_count']=77
        self.index.write_text(json.dumps(obj))
        with self.assertRaises(StoreError):capture.undo(self.idx,result)
        self.assertEqual(len(annotations.listing(self.idx,self.path)['items']),1)

if __name__=='__main__':main()
