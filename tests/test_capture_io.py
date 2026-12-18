"""Storage regression with isolated synthetic notes, never the registered vault."""
import codecs
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys, tempfile, os, unittest
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from storage import Storage, StoreError, _CaptureTarget, _CAPTURE_INDEX

NOTE = 'Learning/reading-notes/2026/12/个人想法.md'
class CaptureIO(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        self.root=self.base/'Root'
        self.root.mkdir()
        self.store=Storage(self.root, self.base/'backups')
        self.note=self.root/NOTE
        self.index=self.root/_CAPTURE_INDEX
    def commit(self, rev='', ix='', text='正文', index='{"a":1}'):
        return self.store.capture_commit(NOTE,rev,text,ix,index)

    def test_create_existing_and_legacy_guards(self):
        self.assertEqual(self.store.capture_read_index()['rev'],'')
        self.assertFalse(self.index.parent.exists())
        r=self.commit()
        self.assertEqual(self.store.capture_read_index()['rev'],r['indexRev'])
        self.assertEqual(self.store.read(NOTE)['rev'],r['rev'])
        with self.assertRaises(StoreError): self.store.read(_CAPTURE_INDEX)
        with self.assertRaises(StoreError): self.store.save(_CAPTURE_INDEX,'fake',r['indexRev'])
        with self.assertRaises(StoreError): self.store.save(NOTE+'x.md','fake',r['rev'])
        self.commit(r['rev'], r['indexRev'], '更新','{"a":2}')
        self.assertEqual(self.note.read_text(),'更新')
        self.assertEqual(self.index.read_text(),'{"a":2}')
        self.assertEqual(next(self.store.backup.glob('*/'+NOTE)).read_text(),'正文')
        self.assertEqual(next(self.store.backup.glob('*/'+_CAPTURE_INDEX)).read_text(),'{"a":1}')
    def test_bom_crlf(self):
        self.note.parent.mkdir(parents=True)
        self.note.write_bytes(codecs.BOM_UTF8+b'A\r\nB\n')
        self.index.write_bytes(codecs.BOM_UTF8+b'{}')
        r=self.commit(self.store.read(NOTE)['rev'],self.store.capture_read_index()['rev'],'A\r\nB\n正文')
        self.assertEqual(self.note.read_bytes(),codecs.BOM_UTF8+'A\r\nB\n正文'.encode())
        self.assertTrue(self.index.read_bytes().startswith(codecs.BOM_UTF8))
        self.assertEqual(self.store.capture_read_index()['rev'],r['indexRev'])
    def test_conflicts(self):
        r=self.commit()
        for rev,ix in [('',r['indexRev']), (r['rev'],''), ('mismatch',r['indexRev']), (r['rev'],'mismatch')]:
            with self.assertRaises(StoreError) as exc: self.commit(rev,ix,'BAD','{}')
            self.assertEqual(exc.exception.status,409)
        self.assertEqual(self.note.read_text(),'正文')
        self.assertEqual(self.index.read_text(),'{"a":1}')
    def test_reject_unrelated_paths(self):
        for path in ('other.md','Learning/reading-notes/2026/99/file.md','Learning/reading-notes/2026/01/../../bad.md','Learning/reading-notes/2026/01/.bad.md',_CAPTURE_INDEX,NOTE.replace('.md','.json')):
            with self.assertRaises(StoreError): self.store.capture_commit(path,'','x','','{}')
        self.assertFalse(self.index.exists())
    def test_link_parent(self):
        external=self.base/'external'
        external.mkdir()
        (self.root/'Learning').symlink_to(external, target_is_directory=True)
        with self.assertRaises(StoreError): self.commit()
        self.assertEqual(list(external.iterdir()),[])
    def test_link_targets(self):
        r=self.commit()
        external=self.base/'external'
        external.write_text('external')
        for target in [self.note,self.index]:
            raw=target.read_bytes()
            for link in [os.link,os.symlink]:
                target.unlink()
                link(external,target)
                with self.assertRaises(StoreError): self.commit(r['rev'],r['indexRev'])
                target.unlink()
                target.write_bytes(raw)
        self.assertEqual(external.read_text(),'external')
    def test_rollback_on_failed_index_create(self):
        original=_CaptureTarget.publish
        def fail(t):
            if t.path==_CAPTURE_INDEX: raise OSError('test')
            return original(t)
        with patch.object(_CaptureTarget,'publish',fail):
            with self.assertRaises(StoreError): self.commit()
        self.assertFalse(self.note.exists())
        self.assertFalse(self.index.exists())
        self.assertEqual(list(self.root.rglob('*.tmp')),[])
    def test_rollback_on_changed_index(self):
        r=self.commit()
        original=_CaptureTarget.publish
        def touch(t):
            if t.path==_CAPTURE_INDEX:self.index.write_text('external')
            return original(t)
        with patch.object(_CaptureTarget,'publish',touch):
            with self.assertRaises(StoreError): self.commit(r['rev'],r['indexRev'],'edited','{}')
        self.assertEqual(self.note.read_text(),'正文')
        self.assertEqual(self.index.read_text(),'external')
    def test_preserve_concurrent_after_publish(self):
        r=self.commit()
        original=_CaptureTarget.publish
        def touch(t):
            if t.path==_CAPTURE_INDEX:
                self.note.write_text('external')
                raise StoreError(409,'test')
            return original(t)
        with patch.object(_CaptureTarget,'publish',touch):
            with self.assertRaises(StoreError): self.commit(r['rev'],r['indexRev'],'edited','{}')
        self.assertEqual(self.note.read_text(),'external')
        self.assertEqual(self.index.read_text(),'{"a":1}')
    def test_exclusive_create(self):
        import storage
        original=storage._publish_new
        def write_already(fd,tmp,name):
            self.note.write_text('external')
            original(fd,tmp,name)
        with patch.object(storage,'_publish_new',write_already):
            with self.assertRaises(StoreError) as exc: self.commit()
        self.assertEqual(exc.exception.status,409)
        self.assertEqual(self.note.read_text(),'external')
        self.assertFalse(self.index.exists())
    def test_two_writers(self):
        def writer(i):
            try:self.commit(text=str(i),index='{"n":'+str(i)+'}')
            except StoreError as e:return e.status
            return 200
        with ThreadPoolExecutor(max_workers=2) as executor:
            self.assertEqual(sorted(executor.map(writer,[1,2])),[200,409])
        self.assertEqual(self.index.read_text(),'{"n":'+self.note.read_text()+'}')

if __name__=='__main__':
    unittest.main()
