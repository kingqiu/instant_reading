"""Run with generated files and the macOS thread policy, never a real Drive."""
import ctypes
import errno
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from library import Index
from storage import Storage
import storage
import server

@unittest.skipUnless(sys.platform=='darwin', 'macOS File Provider')
class CloudIndex(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/'vault'
        self.root.mkdir()
        self.store=Storage(self.root,Path(tmp.name)/'safety')
        self.lib=ctypes.CDLL(None)
        self.original=self.lib.getiopolicy_np(3,1)
        self.process=self.lib.getiopolicy_np(3,0)
        self.assertEqual(self.lib.setiopolicy_np(3,1,1),0)
        self.addCleanup(self.lib.setiopolicy_np,3,1,self.original)
        with patch.object(threading.Thread,'start',lambda t:None):
            self.idx=Index(self.store)
        self.episode='Learning/Youtube/new/article.zh-CN.md'
        self.post='Learning/web/articles/current/article.zh-CN.md'
        self.photo='Learning/web/articles/current/images/figure.png'
        self.requests=[]
    def write(self,path,text='# 测试文章\n\n灯塔的影子。'):
        file=self.root/path
        file.parent.mkdir(exist_ok=True,parents=True)
        file.write_text(text)
        return file
    def policy(self):return self.lib.getiopolicy_np(3,1)
    def restored(self):
        self.assertEqual(self.policy(),1)
        self.assertEqual(self.lib.getiopolicy_np(3,0),self.process)
    def block_directory(self,rel,code=errno.EDEADLK,forever=False):
        info=(self.root/rel).stat()
        old=os.scandir
        def blocked(location):
            st=os.fstat(location) if isinstance(location,int) else os.stat(location,follow_symlinks=False)
            if os.path.samestat(info,st):
                self.requests.append(self.policy())
                if self.policy()!=2 or forever:raise OSError(code,'synthetic')
            return old(location)
        return patch.object(os,'scandir',blocked)
    def test_new_archive_both_directories(self):
        self.write('other.md')
        self.idx.scan()
        self.write(self.episode,'# 虚构访谈\n\n山路。')
        self.write(self.post,'# 虚构周刊\n\n海岸。')
        with self.block_directory(Path(self.episode).parent),self.block_directory(Path(self.post).parent):
            self.idx.scan()
        self.assertEqual(set(self.idx.data[0]),{'other.md',self.episode,self.post})
        self.assertEqual(self.requests,[1,2,1,2])
        self.assertEqual(self.idx.search({'phase':1,'q':'虚构'})['total'],2)
        self.assertEqual(self.idx.failures,0)
        self.restored()
    def test_nested_picture_directory_only_metadata(self):
        self.write(self.post)
        self.write(self.photo,'image')
        with self.block_directory(Path(self.photo).parent),patch.object(self.store,'asset',side_effect=AssertionError()):
            self.idx.scan()
        self.assertEqual(self.idx.resolve(self.post,'images/figure.png'),[self.photo])
        self.assertEqual(self.requests,[1,2])
        self.restored()
    def test_never_retries_permission_error(self):
        self.write(self.post)
        self.write('other.md')
        with self.block_directory(Path(self.post).parent,errno.EACCES,True):
            self.idx.scan()
        self.assertEqual(self.requests,[1])
        self.assertEqual(set(self.idx.data[0]),{'other.md'})
        self.assertEqual(self.idx.failures,1)
        self.restored()
    def test_offline_bounded_then_next_scan(self):
        self.write(self.post)
        self.write('other.md')
        with self.block_directory(Path(self.post).parent,forever=True):self.idx.scan()
        self.assertEqual(self.requests,[1,2])
        self.assertEqual(self.idx.failures,1)
        self.assertIn('other.md',self.idx.data[0])
        self.restored()
        self.idx.scan()
        self.assertIn(self.post,self.idx.data[0])
        self.assertEqual(self.idx.failures,0)
    def test_replacement_between_attempts_not_followed(self):
        victim=self.write(self.episode).parent
        external=self.root.parent/'outside'
        external.mkdir()
        (external/'hidden.md').write_text('must not list')
        st=victim.stat()
        orig=os.scandir
        def swap(loc):
            check=os.fstat(loc) if isinstance(loc,int) else os.stat(loc)
            if os.path.samestat(st,check):
                victim.rename(self.root.parent/'moved')
                victim.symlink_to(external,target_is_directory=True)
                raise OSError(errno.EDEADLK,'synthetic')
            if os.path.samestat(check,external.stat()):raise AssertionError('symlink followed')
            return orig(loc)
        with patch.object(os,'scandir',swap):self.idx.scan()
        self.assertFalse(self.idx.data[0])
        self.restored()
    def test_does_not_walk_excluded_directories(self):
        self.write('.hidden/note.md')
        self.write('snapshots/note.md')
        self.write('Reading Capture/diagnostics/example.md')
        self.write('Learning/web/_skills/not-a-post.md')
        self.write('Learning/web/articles/public.md')
        (self.root/'folder-link').symlink_to(self.root/'.hidden')
        (self.root/'link.md').symlink_to(self.root/'.hidden/note.md')
        with self.block_directory('.hidden'):self.idx.scan()
        self.assertFalse(self.requests)
        self.assertEqual(set(self.idx.data[0]),{'Learning/web/articles/public.md'})
        self.restored()
    def test_cloud_titles_scoped_and_bounded(self):
        edited='Learning/web/articles/edited/article.zh-CN.edited.md'
        small=[self.post,self.episode,edited]
        other=['Life/diary.md','Work/recent/article.zh-CN.md', 'Learning/web/articles/a/article.md','Learning/web/articles/current/extra.md']
        for f in small+other:self.write(f)
        old=self.write('Learning/web/articles/old/article.zh-CN.md')
        os.utime(old,(time.time()-3*86400,)*2)
        self.write('Learning/web/articles/big/article.zh-CN.md','x'*(1024*1024+1))
        actual=storage._open
        allowed=[]
        def f(fd,name):
            if self.policy()!=2:raise OSError(errno.EDEADLK,'synthetic')
            allowed.append(name)
            return actual(fd,name)
        with patch.object(storage,'_open',f):
            self.idx.scan()
            self.idx.scan()
        self.assertEqual(set(self.idx.full),set(small))
        self.assertEqual(len(allowed),len(small))
        self.assertEqual(self.idx.search({'phase':1,'q':'灯塔的影子'})['total'],3)
        self.restored()
    def test_new_note_permission_not_promoted(self):
        self.write(self.episode)
        def denied(fd,name):
            self.requests.append(self.policy())
            raise PermissionError(errno.EACCES,'synthetic')
        with patch.object(storage,'_open',denied):self.idx.scan()
        self.assertEqual(self.requests,[1])
        self.assertIn(self.episode,self.idx.data[0])
        self.assertNotIn(self.episode,self.idx.full)
        self.restored()
    def test_partial_listing_does_not_duplicate_rows(self):
        from contextlib import contextmanager
        self.write('first.md')
        self.write('second.md')
        scan=os.scandir
        @contextmanager
        def halfway(fd):
            with scan(fd) as entries:
                self.requests.append(self.policy())
                def iterate():
                    yield next(entries)
                    if self.policy()!=2:raise OSError(errno.EDEADLK,'partial listing')
                    yield from entries
                yield iterate()
        with patch.object(os,'scandir',halfway):self.idx.scan()
        self.assertEqual(self.requests,[1,2])
        self.assertEqual(self.idx.failures,0)
        self.assertEqual(sorted(self.idx.data[3]['']),['first.md','second.md'])
        self.restored()
    def test_one_child_stat_keeps_its_siblings(self):
        from contextlib import contextmanager
        self.write('open.md')
        self.write('blocked.md')
        scan=os.scandir
        requests=self.requests
        policy=self.policy
        class Entry:
            def __init__(self,e):self.e=e;self.name=e.name
            def stat(self,follow_symlinks):
                if self.name=='blocked.md':
                    requests.append(policy())
                    raise OSError(errno.EDEADLK,'unavailable')
                return self.e.stat(follow_symlinks=follow_symlinks)
        @contextmanager
        def partial(fd):
            with scan(fd) as entries:
                yield (Entry(e) for e in entries)
        with patch.object(os,'scandir',partial):self.idx.scan()
        self.assertEqual(requests,[1,2])
        self.assertEqual(self.idx.failures,1)
        self.assertEqual(set(self.idx.data[0]),{'open.md'})
        self.restored()
    def test_title_batch_and_later_scan(self):
        for k in range(7):
            self.write('Learning/Youtube/episode-%d/article.zh-CN.md'%k)
        original=storage._open
        def title(fd,name):
            if self.policy()!=2:raise OSError(errno.EDEADLK,'synthetic')
            return original(fd,name)
        with patch.object(storage,'_open',title):
            self.idx.scan()
            self.assertEqual(len(self.idx.full),4)
            self.assertEqual(len(self.idx.data[0]),7)
            self.idx.scan()
            self.assertEqual(len(self.idx.full),7)
        self.restored()
    def test_unavailable_thread_policy_and_recovery(self):
        self.write(self.episode)
        self.write('local.md')
        with self.block_directory(Path(self.episode).parent),patch.object(storage,'allow_download',side_effect=storage.StoreError(503,'unavailable')):
            self.idx.scan()
        self.assertEqual(self.requests,[1])
        self.assertEqual(set(self.idx.full),{'local.md'})
        self.idx.scan()
        self.assertIn(self.episode,self.idx.full)
        self.restored()
    def test_prior_day_is_not_prefetched(self):
        from datetime import datetime
        prev_midnight=datetime.now().replace(hour=0,minute=0,second=0,microsecond=0).timestamp()
        previous=self.write(self.post)
        os.utime(previous,(prev_midnight-1,)*2)
        self.write(self.episode)
        allowed=[]
        def read(fd,name):
            if self.policy()==2:allowed.append(name)
            raise OSError(errno.EDEADLK,'synthetic')
        with patch.object(storage,'_open',read):self.idx.scan()
        self.assertEqual(allowed,['article.zh-CN.md'])
        self.assertEqual(self.idx.deferred_titles,{self.episode})
        self.assertIn(self.post,self.idx.data[0])
        self.restored()
    def test_offline_title_does_not_starve_other_titles(self):
        for k in range(6):
            f=self.write('Learning/Youtube/episode-%d/article.zh-CN.md'%k)
            os.utime(f,(time.time()-k*.002,)*2)
        original=storage._open
        attempted=[]
        def read(fd,name):
            if self.policy()!=2:raise OSError(errno.EDEADLK,'synthetic')
            attempted.append(name)
            if len(attempted)<=4:raise OSError(errno.EDEADLK,'still blocked')
            return original(fd,name)
        with patch.object(storage,'_open',read):
            self.idx.scan()
            self.assertEqual(len(attempted),4)
            self.assertEqual(len(self.idx.full),0)
            self.idx.scan()
            self.assertEqual(len(self.idx.full),2)
            self.idx.scan()
            self.assertEqual(len(self.idx.full),6)
        self.restored()
if __name__=='__main__':unittest.main(verbosity=2)
