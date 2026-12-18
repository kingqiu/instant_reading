from concurrent.futures import ThreadPoolExecutor
import codecs
import contextlib
import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from storage import Storage, StoreError, allowed, NOTE_LIMIT, ASSET_LIMIT

class StorageTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)/"vault"
        self.root.mkdir()
        self.back = Path(temp.name)/"backup"
        self.store = Storage(self.root, self.back)
        self.rel = "Learning/reading-notes/2026/测试 # (一).md"
        self.note = self.root/self.rel
        self.note.parent.mkdir(parents=True)
        self.raw = codecs.BOM_UTF8 + "你好\r\n第二行\r\n".encode('utf-8')
        self.note.write_bytes(self.raw)
        self.note.chmod(0o640)

    @contextlib.contextmanager
    def status(self, code):
        with self.assertRaises(StoreError) as caught:
            yield
        self.assertEqual(code, caught.exception.status)

    def test_read_save(self):
        a = self.store.read(self.rel)
        self.assertEqual(a, dict(path=self.rel, text="你好\r\n第二行\r\n",rev=hashlib.sha256(self.raw).hexdigest()))
        self.assertEqual(self.store.save(self.rel,"你好\n第二行\n", a['rev']),a)
        self.assertFalse(self.back.exists())
        new = self.store.save(self.rel, "修改\n第二行\n", a['rev'])
        self.assertEqual(self.note.read_bytes(), codecs.BOM_UTF8 + "修改\r\n第二行\r\n".encode())
        self.assertEqual(self.note.stat().st_mode & 0o777,0o640)
        self.assertEqual(self.store.read(self.rel), new)
        backups = list(self.back.glob('*/'+self.rel))
        self.assertEqual(len(backups),1)
        self.assertEqual(backups[0].read_bytes(),self.raw)
        self.assertEqual(backups[0].stat().st_mode & 0o777,0o600)
        self.assertEqual(self.back.stat().st_mode & 0o777,0o700)
        with self.status(409):
            self.store.save(self.rel,"不同内容",a['rev'])
        self.assertEqual(self.store.read(self.rel),new)
        self.assertEqual(len(list(self.back.glob('*/'+self.rel))),1)

    def test_existing_nl(self):
        for s in ["特殊\r\n换行\n末尾\r", "", "一\r二", "欢迎\n"]:
            self.note.write_bytes(s.encode())
            item = self.store.read(self.rel)
            changed = self.store.save(self.rel,"标题"+item['text'].replace("\r\n","\n").replace("\r","\n"), item['rev'])
            self.assertEqual(changed['text'],"标题"+s)

    def test_paths(self):
        for name in ['a/../b.md','A/.DS_Store','b//c.md','.hidden.md','/root.md','A/.git/config.md',
                     'c\\x.md','a/./q.md','a/.obsidian/a.md','a/SnapSHots/a.md','b/node_modules/name.md',
                     'Learning/reading-notes/topic-miner/runs/example.md','Raw/MacProVault/demo.md','工作台/a.md',
                     'Reading Capture/library-state/xx.md','Reading Capture/diagnostics/01.md',
                     'Reading Capture/creation-projects/a.md','Learning/web/_skills/s.md']:
            self.assertFalse(allowed(name),name)
            with self.status(403): self.store.read(name)
        for name in ['Learning','Learning/reading-notes/topic-miner','Learning/reading-notes/topic-miner/reports/demo.md',
                     'Speech Notes/2026-01-01.md','Work/notes/README.MD','Life/hello.pdf']:
            self.assertTrue(allowed(name),name)
        with self.status(403): self.store.asset(self.rel)
        with self.status(403): self.store.read("forbidden.json")
        with self.status(403): self.store.save("abc.png","new","123")
        with self.status(409): self.store.save("missing.md","new","123")
        self.assertFalse((self.root/"missing.md").exists())
        with self.status(403): Storage(self.root,self.root/"backup")

    def test_no_links(self):
        outside = self.root.parent/"outside"
        outside.mkdir()
        (outside/'outside.md').write_text("untouched")
        (self.root/"s").symlink_to(outside,target_is_directory=True)
        (self.root/"s.md").symlink_to(outside/"outside.md")
        os.link(outside/"outside.md",self.root/"h.md")
        for name in ["s/outside.md","s.md","h.md"]:
            with self.status(403): self.store.read(name)
            with self.status(403): self.store.save(name,"modify",hashlib.sha256(b"untouched").hexdigest())
        self.assertEqual((outside/'outside.md').read_text(),"untouched")

    def test_conflict(self):
        rev = self.store.read(self.rel)['rev']
        write_backup = self.store._backup
        def interfere(*args):
            write_backup(*args)
            self.note.write_bytes(b"external data")
        with patch.object(self.store, "_backup", interfere):
            with self.status(409):
                self.store.save(self.rel,"will fail",rev)
        self.assertEqual(self.note.read_bytes(),b"external data")
        self.assertFalse(list(self.note.parent.glob(".reader-*")))
        self.note.unlink()
        with self.status(409): self.store.save(self.rel,"modify",rev)

    def test_two_writers(self):
        rev = self.store.read(self.rel)['rev']
        def worker(text):
            try:
                self.store.save(self.rel,text,rev)
                return 200
            except StoreError as e:
                return e.status
        with ThreadPoolExecutor(2) as executor:
            self.assertCountEqual(executor.map(worker,["one","two"]),[200,409])
        self.assertIn(self.store.read(self.rel)['text'],["one","two"])

    def test_backup_failure(self):
        a = self.store.read(self.rel)
        self.back.write_text("busy")
        with self.status(507): self.store.save(self.rel,"new",a['rev'])
        self.assertEqual(self.note.read_bytes(), self.raw)

    def test_failure_to_replace(self):
        rev = self.store.read(self.rel)['rev']
        with patch('os.replace',side_effect=OSError()):
            with self.status(500): self.store.save(self.rel,"new",rev)
        self.assertEqual(self.note.read_bytes(),self.raw)
        self.assertFalse(list(self.note.parent.glob(".reader-*")))

    def test_bad_inputs(self):
        rev = self.store.read(self.rel)['rev']
        for txt in [None,1,"bad\x00data","\udfff"]:
            with self.status(400): self.store.save(self.rel,txt,rev)
        with self.status(400): self.store.save(self.rel, "text", None)
        self.note.chmod(0o444)
        with self.status(403): self.store.save(self.rel, "text",rev)
        self.note.chmod(0o640)
        for raw in [b'\x00',b'\xff']:
            self.note.write_bytes(raw)
            with self.status(415):self.store.read(self.rel)
        with self.note.open("wb") as out:
            out.truncate(NOTE_LIMIT+1)
        with self.status(413): self.store.read(self.rel)

    def test_assets(self):
        for ext,expect in [('png','image/png'),('JPG','image/jpeg'),('avif','image/avif'),('bmp','image/bmp'),
                           ('html','text/html'),('svg','image/svg+xml'),('HEIC','image/heic'),('TIFF','image/tiff')]:
            p=self.root/f'a.{ext}'
            p.write_bytes(b"hello")
            self.assertEqual(self.store.asset(p.name),(b"hello",expect))
        path = self.root/'large.pdf'
        with path.open("wb") as out:
            out.write(b'%PDF')
            out.truncate(ASSET_LIMIT+1)
        with self.status(413):self.store.asset(path.name)
        stream,mime = self.store.open_asset(path.name)
        with stream:
            self.assertEqual(stream.read(4),b'%PDF')
            self.assertEqual(mime,"application/pdf")

if __name__=='__main__':
    unittest.main()
